#!/usr/bin/env python3
"""mail-fork: Convert Apple Mail .emlx files to AI-readable JSON."""

import argparse
import email
import email.header
import email.policy
import email.utils
import json
import plistlib
import re
import sys
from html.parser import HTMLParser
from pathlib import Path


VERSION = "1.0.0"


# --- HTML to text ---


class HTMLTextExtractor(HTMLParser):
    BLOCK_TAGS = {
        "p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6",
        "blockquote", "section", "article", "header", "footer", "td", "th",
    }
    SKIP_TAGS = {"script", "style", "head"}

    def __init__(self):
        super().__init__()
        self.result = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        if tag == "br" or tag in self.BLOCK_TAGS:
            self.result.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        if tag in self.BLOCK_TAGS:
            self.result.append("\n")

    def handle_data(self, data):
        if self._skip_depth == 0:
            self.result.append(data)

    def handle_entityref(self, name):
        from html import unescape
        self.result.append(unescape(f"&{name};"))

    def handle_charref(self, name):
        from html import unescape
        self.result.append(unescape(f"&#{name};"))

    def get_text(self):
        text = "".join(self.result)
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"[^\S\n]+", " ", text)
        return text.strip()


def html_to_text(html_string):
    extractor = HTMLTextExtractor()
    try:
        extractor.feed(html_string)
        return extractor.get_text()
    except Exception:
        return re.sub(r"<[^>]+>", " ", html_string).strip()


# --- EMLX parsing ---


def parse_emlx(file_path):
    with open(file_path, "rb") as f:
        raw = f.read()

    first_newline = raw.index(b"\n")
    byte_count = int(raw[:first_newline].strip())

    email_start = first_newline + 1
    email_bytes = raw[email_start : email_start + byte_count]
    plist_bytes = raw[email_start + byte_count :]

    try:
        msg = email.message_from_bytes(email_bytes, policy=email.policy.default)
    except Exception:
        msg = email.message_from_bytes(email_bytes, policy=email.policy.compat32)

    metadata = {}
    if plist_bytes.strip():
        try:
            metadata = plistlib.loads(plist_bytes)
        except Exception:
            pass

    return msg, metadata


# --- Field extraction ---


def safe_decode_header(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        parts = email.header.decode_header(value)
        decoded = []
        for part, charset in parts:
            if isinstance(part, bytes):
                decoded.append(part.decode(charset or "utf-8", errors="replace"))
            else:
                decoded.append(part)
        return " ".join(decoded)
    except Exception:
        return str(value)


def parse_address(header_value):
    if not header_value:
        return {"name": "", "address": ""}
    raw = safe_decode_header(header_value)
    name, addr = email.utils.parseaddr(raw)
    return {"name": name, "address": addr}


def parse_address_list(header_value):
    if not header_value:
        return []
    raw = safe_decode_header(header_value)
    pairs = email.utils.getaddresses([raw])
    return [{"name": n, "address": a} for n, a in pairs if a]


def format_date(msg):
    date_str = msg.get("Date", "")
    if not date_str:
        return ""
    try:
        dt = email.utils.parsedate_to_datetime(date_str)
        return dt.isoformat()
    except Exception:
        return str(date_str)


def decode_flags(flags_int):
    if not isinstance(flags_int, int):
        return {}
    return {
        "read": bool(flags_int & (1 << 0)),
        "deleted": bool(flags_int & (1 << 1)),
        "answered": bool(flags_int & (1 << 2)),
        "flagged": bool(flags_int & (1 << 4)),
        "draft": bool(flags_int & (1 << 6)),
        "forwarded": bool(flags_int & (1 << 8)),
        "junk": bool(flags_int & (1 << 24)),
    }


def decode_payload(part):
    payload = part.get_payload(decode=True)
    if payload is None:
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset)
    except (UnicodeDecodeError, LookupError):
        return payload.decode("utf-8", errors="replace")


def extract_body(msg):
    plain_body = None
    html_body = None

    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            disp = str(part.get("Content-Disposition", ""))
            if "attachment" in disp:
                continue
            if ct == "text/plain" and plain_body is None:
                plain_body = decode_payload(part)
            elif ct == "text/html" and html_body is None:
                html_body = decode_payload(part)
    else:
        ct = msg.get_content_type()
        if ct == "text/plain":
            plain_body = decode_payload(msg)
        elif ct == "text/html":
            html_body = decode_payload(msg)

    if plain_body:
        return plain_body.strip(), "plain"
    elif html_body:
        return html_to_text(html_body), "html"
    return "", "none"


def list_attachment_names(msg):
    names = []
    for part in msg.walk():
        disp = str(part.get("Content-Disposition", ""))
        if "attachment" in disp or ("inline" in disp and part.get_filename()):
            filename = part.get_filename()
            if filename:
                names.append(safe_decode_header(filename))
    return names


def extract_fields(msg, metadata, mailbox_path, source_file):
    body, body_type = extract_body(msg)
    refs = msg.get("References", "")
    if refs:
        refs = str(refs).split()
    else:
        refs = []

    return {
        "message_id": str(msg.get("Message-ID", "")),
        "subject": safe_decode_header(msg.get("Subject", "")),
        "from": parse_address(msg.get("From", "")),
        "to": parse_address_list(msg.get("To", "")),
        "cc": parse_address_list(msg.get("Cc", "")),
        "bcc": parse_address_list(msg.get("Bcc", "")),
        "date": format_date(msg),
        "in_reply_to": str(msg.get("In-Reply-To", "") or ""),
        "references": refs,
        "body": body,
        "body_type": body_type,
        "mailbox": mailbox_path,
        "conversation_id": metadata.get("conversation-id"),
        "flags": decode_flags(metadata.get("flags", 0)),
        "date_received": metadata.get("date-received"),
        "remote_id": metadata.get("remote-id"),
        "has_attachments": len(list_attachment_names(msg)) > 0,
        "attachment_names": list_attachment_names(msg),
        "source_file": str(source_file),
    }


# --- Directory walking ---


def discover_mailboxes(directory, parent_path=""):
    try:
        children = sorted(directory.iterdir())
    except PermissionError:
        return

    for child in children:
        if child.is_dir() and child.name.endswith(".mbox"):
            info_plist = child / "Info.plist"
            if info_plist.exists():
                try:
                    with open(info_plist, "rb") as f:
                        info = plistlib.load(f)
                    name = info.get("MailboxName", child.name.removesuffix(".mbox"))
                except Exception:
                    name = child.name.removesuffix(".mbox")
            else:
                name = child.name.removesuffix(".mbox")

            mailbox_path = f"{parent_path}/{name}" if parent_path else name
            yield mailbox_path, child
            yield from discover_mailboxes(child, mailbox_path)


def find_emlx_files(mbox_dir):
    for item in mbox_dir.iterdir():
        if not item.is_dir() or item.name.endswith(".mbox"):
            continue
        data_dir = item / "Data"
        if not data_dir.is_dir():
            continue

        messages_dir = data_dir / "Messages"
        if messages_dir.is_dir():
            for f in messages_dir.iterdir():
                if f.suffix == ".emlx" and ".partial" not in f.name:
                    yield f

        for bucket in data_dir.iterdir():
            if bucket.is_dir() and bucket.name.isdigit():
                bucket_msgs = bucket / "Messages"
                if bucket_msgs.is_dir():
                    for f in bucket_msgs.iterdir():
                        if f.suffix == ".emlx" and ".partial" not in f.name:
                            yield f


# --- CLI ---


def parse_args():
    parser = argparse.ArgumentParser(
        prog="mail-fork",
        description="Convert Apple Mail .emlx files to AI-readable JSON.",
    )
    parser.add_argument(
        "source",
        nargs="?",
        default="~/Library/Mail/",
        help="Path to Apple Mail root (default: ~/Library/Mail/)",
    )
    parser.add_argument(
        "output_dir",
        help="Directory to write JSON files into",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Scan and report counts without writing files",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {VERSION}",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    source = Path(args.source).expanduser()
    output_dir = Path(args.output_dir).expanduser()

    v10_dir = source / "V10"
    if not v10_dir.is_dir():
        if source.name == "V10" and source.is_dir():
            v10_dir = source
        else:
            print(f"Error: {v10_dir} not found. Is this an Apple Mail directory?", file=sys.stderr)
            sys.exit(1)

    if not args.dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)

    stats = {"total": 0, "converted": 0, "errors": 0}
    errors = []
    all_results = []

    for account_dir in sorted(v10_dir.iterdir()):
        if not account_dir.is_dir() or account_dir.name == "MailData":
            continue

        print(f"Account: {account_dir.name}", file=sys.stderr)

        for mailbox_path, mbox_dir in discover_mailboxes(account_dir):
            emlx_files = sorted(find_emlx_files(mbox_dir))
            if not emlx_files:
                continue

            print(f"  {mailbox_path}: {len(emlx_files)} emails", file=sys.stderr)

            for emlx_path in emlx_files:
                stats["total"] += 1

                if args.dry_run:
                    continue

                try:
                    msg, metadata = parse_emlx(emlx_path)
                    result = extract_fields(msg, metadata, mailbox_path, emlx_path)

                    out_subdir = output_dir / mailbox_path
                    out_subdir.mkdir(parents=True, exist_ok=True)
                    out_file = out_subdir / f"{emlx_path.stem}.json"

                    with open(out_file, "w", encoding="utf-8") as f:
                        json.dump(result, f, ensure_ascii=False, indent=2)

                    all_results.append(result)
                    stats["converted"] += 1

                except Exception as e:
                    stats["errors"] += 1
                    errors.append((str(emlx_path), str(e)))
                    print(f"    WARN: {emlx_path.name}: {e}", file=sys.stderr)

                if stats["total"] % 500 == 0:
                    print(f"    ... {stats['total']} processed", file=sys.stderr)

    # Write all_emails.jsonl — one JSON object per line for fast grep
    if not args.dry_run and all_results:
        jsonl_path = output_dir / "all_emails.jsonl"
        print(f"\nWriting {jsonl_path} ...", file=sys.stderr)
        with open(jsonl_path, "w", encoding="utf-8") as f:
            for r in all_results:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

        # Write index.md — compact scannable overview
        index_path = output_dir / "index.md"
        print(f"Writing {index_path} ...", file=sys.stderr)
        sorted_results = sorted(all_results, key=lambda r: r.get("date") or "")
        with open(index_path, "w", encoding="utf-8") as f:
            f.write(f"# Mail Fork Index\n\n")
            f.write(f"{len(sorted_results)} emails exported\n\n")
            f.write(f"| # | Date | From | Subject | Mailbox | File |\n")
            f.write(f"|---|------|------|---------|---------|------|\n")
            for i, r in enumerate(sorted_results, 1):
                date = (r.get("date") or "")[:10]
                frm = r["from"]["address"]
                subj = r["subject"].replace("|", "\\|")[:80]
                mbox = r["mailbox"]
                stem = Path(r["source_file"]).stem
                rel = f"{mbox}/{stem}.json"
                f.write(f"| {i} | {date} | {frm} | {subj} | {mbox} | {rel} |\n")

        # Write CLAUDE.md — instructions for Claude Code
        claude_path = output_dir / "CLAUDE.md"
        print(f"Writing {claude_path} ...", file=sys.stderr)
        mailboxes = sorted(set(r["mailbox"] for r in all_results))
        with open(claude_path, "w", encoding="utf-8") as f:
            f.write(f"""# Forked Email Archive

This directory contains {len(all_results)} emails exported from Apple Mail.

## How to search

- **Find emails by keyword**: Grep `all_emails.jsonl` — each line is one complete email as JSON.
  Example: search for emails from a specific sender, or containing a keyword in the subject/body.
- **Browse all emails**: Read `index.md` — a markdown table with date, from, subject, mailbox, and file path for every email, sorted chronologically.
- **Read a specific email**: Read the individual JSON file (e.g., `INBOX/1.json`). The path is in the "File" column of `index.md`.

## Mailboxes

{chr(10).join(f"- {m}" for m in mailboxes)}

## JSON fields

Each email JSON contains:

- `subject`, `from` (name + address), `to`, `cc`, `bcc` — who sent/received
- `date` — ISO 8601 timestamp
- `body` — plain text content (HTML emails are converted to text)
- `body_type` — "plain", "html" (was converted), or "none"
- `mailbox` — which folder the email was in
- `message_id`, `in_reply_to`, `references` — for threading
- `conversation_id` — Apple Mail's thread grouping ID
- `flags` — read, deleted, answered, flagged, draft, forwarded, junk
- `has_attachments`, `attachment_names` — attachment info (files not included)
- `date_received` — Unix timestamp from Apple Mail metadata

## Tips

- To find a conversation thread, grep for a `conversation_id` value.
- To find replies, grep for a `message_id` in the `in_reply_to` field.
- Dates in `index.md` are truncated to YYYY-MM-DD for scannability. Full ISO timestamps are in the JSON.
- The `source_file` field in each JSON points back to the original .emlx file.
""")

    print(f"\n--- Summary ---", file=sys.stderr)
    print(f"Total emails found:      {stats['total']}", file=sys.stderr)
    if not args.dry_run:
        print(f"Successfully converted:  {stats['converted']}", file=sys.stderr)
        print(f"Errors:                  {stats['errors']}", file=sys.stderr)
        if errors:
            print(f"\nFailed files:", file=sys.stderr)
            for path, err in errors[:20]:
                print(f"  {path}: {err}", file=sys.stderr)
            if len(errors) > 20:
                print(f"  ... and {len(errors) - 20} more", file=sys.stderr)
        print(f"\nOutput: {output_dir}", file=sys.stderr)
    else:
        print("(dry run — no files written)", file=sys.stderr)


if __name__ == "__main__":
    main()
