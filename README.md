# mail-fork

Fork your Apple Mail inbox into AI-readable JSON. One command, zero dependencies.

## Install

```bash
# Clone the repo
git clone https://github.com/mikaelweiss/mail-fork.git
cd mail-fork

# That's it — pure Python stdlib, no pip install needed
```

Requires Python 3.9+ (ships with macOS).

## Usage

```bash
# Fork all your emails to a directory
python3 mail_fork.py ./my-fork

# Dry run — just count emails without writing
python3 mail_fork.py --dry-run ./my-fork

# Explicit source path
python3 mail_fork.py ~/Library/Mail/ ./my-fork
```

## What it does

1. Reads Apple Mail's `.emlx` files from `~/Library/Mail/`
2. Converts each email to a structured JSON file
3. Preserves your mailbox folder structure
4. Generates three bonus files for fast search:

| File | Purpose |
|------|---------|
| `all_emails.jsonl` | Every email on one line — grep the whole archive instantly |
| `index.md` | Markdown table of all emails sorted by date |
| `CLAUDE.md` | Instructions for Claude Code to search the archive |

## Output format

Each email becomes a JSON file like:

```json
{
  "message_id": "<abc123@mail.example.com>",
  "subject": "Project update",
  "from": {"name": "Alice", "address": "alice@example.com"},
  "to": [{"name": "Bob", "address": "bob@example.com"}],
  "cc": [],
  "bcc": [],
  "date": "2026-01-15T23:09:32+00:00",
  "body": "Hey Bob, here's the latest...",
  "body_type": "plain",
  "mailbox": "INBOX",
  "conversation_id": 42,
  "flags": {"read": true, "flagged": false, "answered": true, ...},
  "date_received": 1768518579,
  "has_attachments": false,
  "attachment_names": []
}
```

## Using with Claude Code

Point Claude Code at the output directory and it will automatically pick up the `CLAUDE.md` with instructions on how to search your emails. Or just add the output directory to your project.

## Limitations

- macOS only (reads Apple Mail's local storage)
- Does not copy attachment file contents (lists attachment names only)
- Skips partially-downloaded emails (`.partial.emlx` files)
