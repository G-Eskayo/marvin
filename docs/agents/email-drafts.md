# Handing Gil an email: `marvin-mail-draft`

When an agent writes an email for Gil to send, it opens it in Apple Mail with `marvin-mail-draft`: a visible compose
window from his Gmail or iCloud account, with the recipients, subject, body and attachments filled in. Gil reads it,
changes what he wants, and presses Send. **Drafts are never sent by MARVIN.** There is no flag for it and no code path
that sends; tests check the AppleScript holds no `send` (marvin#1805).

Not a Gmail web draft opened in the dashboard, and not text pasted in a reply for Gil to copy (2026-12-19: "as an
email from my Gmail, ready to be sent from the Mail application").

```
marvin-mail-draft --account gmail|icloud --to ADDR [--to ADDR ...] [--cc ADDR ...] [--bcc ADDR ...]
                  [--subject TEXT] [--body-file FILE] [--attach FILE ...]
```

1. Write the body to a UTF-8 text file (the outbox is a good home: `~/.claude/outbox/<project>-<date>-<topic>/`).
   Quotes, newlines, Hebrew and emoji go through untouched, because the file is read by Mail's script, not quoted.
2. Run the command. `--to`, `--cc`, `--bcc` and `--attach` repeat. An attachment must exist.
3. Tell Gil it's open in Mail, which account it's from, and put the command in the reply so he can run it again.

- The sender address comes from the private instance (`instance/config/mail/<account>.json`, `"address"`), the same
  files the mail sorter reads. The engine names no address. A new account is a new file there.
- Everything is checked before Mail is touched. Exit codes: 0 open, 1 Mail or osascript failed (the message says why,
  e.g. Automation permission for Mail), 2 bad input (unknown account, missing body file or attachment, a malformed
  address); nothing opens on 1 or 2.
- Every value reaches `osascript` as an argument after a fixed script read from stdin. Never build AppleScript from
  the values yourself.
- Mail must have the account set up; otherwise Mail falls back to its default sender. Check the From line before
  telling Gil it's ready.
- Run it on the Mac Gil is at: the window opens on that Mac's screen.
