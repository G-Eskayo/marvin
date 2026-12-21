#!/usr/bin/env python3
# marvin: pack: core | summary: Open a ready-to-send email in Apple Mail from Gmail or iCloud; never sends
"""Open a ready-to-send email in Apple Mail from the owner's Gmail or iCloud account (#1805). It never sends.

The way an agent hands the owner an email: a visible compose window in Mail.app with the sender, recipients, subject, body
and attachments filled in. The owner reads it and presses Send. No code path here sends: the one AppleScript below
makes a visible outgoing message and activates Mail, and tests check that it holds no `send` (docs/agents/email-drafts.md).

The sender address comes from the private instance, instance/config/mail/<account>.json "address" (the same files
lib/mail_sorter.py reads), never from the engine. The body is read from a UTF-8 file by AppleScript itself, so quotes,
newlines and any script survive untouched. Every value reaches osascript as argv, after a fixed script read from stdin;
nothing the caller gives is spliced into script text.

argv layout: sender, subject, body path ("" = empty body), then pairs (kind, value), kind in to|cc|bcc|attach.

CLI:
  mail_draft.py --account gmail|icloud --to ADDR [--to ADDR ...] [--cc ADDR ...] [--bcc ADDR ...]
                [--subject TEXT] [--body-file FILE] [--attach FILE ...] [--config DIR]
Exit codes: 0 the window opened, 1 osascript or Mail failed, 2 bad input (nothing opened).
MARVIN_OSASCRIPT overrides the osascript binary (tests use a fake that records the call).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

SCRIPT = """on run argv
  set senderAddress to item 1 of argv
  set subjectText to item 2 of argv
  set bodyPath to item 3 of argv
  set bodyText to ""
  if bodyPath is not "" then set bodyText to read POSIX file bodyPath as «class utf8»
  tell application "Mail"
    set m to make new outgoing message with properties {subject:subjectText, content:bodyText, visible:true}
    tell m
      set sender to senderAddress
      repeat with i from 4 to (count of argv) - 1 by 2
        set kind to item i of argv
        set val to item (i + 1) of argv
        if kind is "to" then
          make new to recipient at end of to recipients with properties {address:val}
        else if kind is "cc" then
          make new cc recipient at end of cc recipients with properties {address:val}
        else if kind is "bcc" then
          make new bcc recipient at end of bcc recipients with properties {address:val}
        else if kind is "attach" then
          tell content to make new attachment with properties {file name:(POSIX file val as alias)} at after last paragraph
        end if
      end repeat
    end tell
    activate
  end tell
end run
"""

# One address, no display name: a dot in the domain, no spaces or control characters, can't start with "-".
_ADDRESS = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~][A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]*@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
_ACCOUNT = re.compile(r"^[a-z0-9_-]+$")
_NOT_ACCOUNTS = {"rules", "watch"}   # other files in instance/config/mail/


class DraftError(Exception):
    """Bad input or a failed hand-off to Mail; the message says which."""


def accounts(config_dir: Path) -> list[str]:
    try:
        return sorted(p.stem for p in Path(config_dir).glob("*.json") if p.stem not in _NOT_ACCOUNTS)
    except OSError:
        return []


def _address(value: str, what: str) -> str:
    if not isinstance(value, str) or not _ADDRESS.match(value):
        raise DraftError(f"{what}: not an email address: {value!r}")
    return value


def _sender(account: str, config_dir: Path) -> str:
    name = (account or "").strip().lower()
    known = accounts(config_dir)
    if not _ACCOUNT.match(name) or name in _NOT_ACCOUNTS or name not in known:
        raise DraftError(f"unknown account {account!r}; known: {', '.join(known) or 'none'} (in {config_dir})")
    path = Path(config_dir) / f"{name}.json"
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise DraftError(f"can't read the {name} account file {path}: {exc}") from exc
    if not isinstance(data, dict) or not data.get("address"):
        raise DraftError(f"the {name} account file {path} has no \"address\"")
    return _address(str(data["address"]), f"{name} account address")


@dataclass
class Draft:
    sender: str
    to: list[str]
    subject: str = ""
    body_file: str | None = None
    cc: list[str] = field(default_factory=list)
    bcc: list[str] = field(default_factory=list)
    attach: list[str] = field(default_factory=list)

    @classmethod
    def build(cls, *, account: str, to: list[str], subject: str = "", body_file: Path | str | None = None,
              cc: list[str] | None = None, bcc: list[str] | None = None, attach: list[Path | str] | None = None,
              config_dir: Path) -> "Draft":
        """Check everything before Mail is touched. O(recipients + attachments + body size)."""
        sender = _sender(account, config_dir)
        if not to:
            raise DraftError("at least one --to is needed")
        to = [_address(a, "--to") for a in to]
        cc = [_address(a, "--cc") for a in cc or []]
        bcc = [_address(a, "--bcc") for a in bcc or []]
        if "\n" in subject or "\r" in subject:
            raise DraftError("the subject can't contain a line break")
        body = None
        if body_file is not None:
            p = Path(body_file).expanduser()
            if not p.is_file():
                raise DraftError(f"body file not found: {p}")
            try:
                p.read_bytes().decode("utf-8")
            except UnicodeDecodeError as exc:
                raise DraftError(f"body file {p} is not UTF-8: {exc}") from exc
            body = str(p.resolve())
        files = []
        for a in attach or []:
            p = Path(a).expanduser()
            if not p.is_file():
                raise DraftError(f"attachment not found: {p}")
            files.append(str(p.resolve()))
        return cls(sender=sender, to=to, subject=subject, body_file=body, cc=cc, bcc=bcc, attach=files)

    def argv(self) -> list[str]:
        out = [self.sender, self.subject, self.body_file or ""]
        for kind, values in (("to", self.to), ("cc", self.cc), ("bcc", self.bcc), ("attach", self.attach)):
            for v in values:
                out += [kind, v]
        return out


def open_draft(draft: Draft, osascript: str | None = None) -> None:
    """Open the compose window. Raises DraftError if osascript or Mail fails. Never sends."""
    exe = osascript or os.environ.get("MARVIN_OSASCRIPT") or "osascript"
    try:
        r = subprocess.run([exe, "-", *draft.argv()], input=SCRIPT, capture_output=True, text=True, timeout=120)
    except FileNotFoundError as exc:
        raise DraftError(f"osascript not found: {exe}") from exc
    except subprocess.TimeoutExpired as exc:
        raise DraftError("Mail didn't answer within 120 s") from exc
    if r.returncode != 0:
        raise DraftError(f"Mail refused the draft: {(r.stderr or r.stdout).strip()}")


def _default_config_dir() -> Path:
    import instance
    return instance.path("config", "mail")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="marvin-mail-draft",
        description="Open a ready-to-send email in Apple Mail. It never sends: you read it and press Send.")
    p.add_argument("--account", required=True, help="the sending account: gmail or icloud (instance/config/mail/)")
    p.add_argument("--to", action="append", default=[], help="recipient (repeatable)")
    p.add_argument("--cc", action="append", default=[], help="cc recipient (repeatable)")
    p.add_argument("--bcc", action="append", default=[], help="bcc recipient (repeatable)")
    p.add_argument("--subject", default="")
    p.add_argument("--body-file", help="the body, a UTF-8 text file")
    p.add_argument("--attach", action="append", default=[], help="a file to attach (repeatable; must exist)")
    p.add_argument("--config", help="account folder (default: instance/config/mail)")
    a = p.parse_args(argv)
    config_dir = Path(a.config) if a.config else _default_config_dir()
    try:
        d = Draft.build(account=a.account, to=a.to, cc=a.cc, bcc=a.bcc, subject=a.subject, body_file=a.body_file,
                        attach=a.attach, config_dir=config_dir)
    except DraftError as exc:
        print(f"marvin-mail-draft: {exc}", file=sys.stderr)
        return 2
    try:
        open_draft(d)
    except DraftError as exc:
        print(f"marvin-mail-draft: {exc}", file=sys.stderr)
        return 1
    print(f"Draft open in Mail from {a.account.lower()} to {', '.join(d.to)}. Not sent: press Send in Mail when ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
