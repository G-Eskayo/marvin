#!/usr/bin/env python3
"""Label ~10 of the owner's real job emails for the extraction study (ticket 1406). The owner runs it; Claude never reads the mail.

Reads the Gmail "Job search" label read-only (EXAMINE + BODY.PEEK, so nothing is marked read or moved), with the
sorter's own Keychain login. Serves a one-page form at http://127.0.0.1:<port> showing one screened email at a time
(codes and sign-in links already hidden). Each answer is saved with the screened email to STORE: on this Mac only,
outside every synced or committed folder (~/.claude and ~/.agents both sync), owner-only. The study then scores
models on it with `mail_extract_eval.py --real STORE` and prints aggregates only.

  ~/.agents/venv/bin/python bench/mail_label_real.py [--count 10] [--scan 40] [--port 8765]
  then: marvin-show http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import email
import email.policy
import html
import json
import os
import re
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "lib"))

import mail_extract as mx  # noqa: E402
import mail_screen  # noqa: E402

STORE = Path.home() / "Library" / "Application Support" / "marvin" / "mail-eval" / "real.jsonl"
SKIPS = STORE.with_name("skips.jsonl")     # emails skipped, with why (not_job / old_job): the job-or-not answer key
NOTES = STORE.with_name("notes.jsonl")     # the owner's own words about what was missing; the only part Claude reads
FOLDERS = ("Job search", "Job search/Recruiters (cold)")
SINCE_DEFAULT = "2026-09-01"     # the job search started; older mail in these folders is archive (high-school jobs)
TEXT_FIELDS = ("company", "role", "location", "pay", "posting_url")


def save(record: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(STORE.parent, 0o700)
    fd = os.open(STORE, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write(json.dumps(record) + "\n")
    os.chmod(STORE, 0o600)


_TAG = re.compile(r"<[^>]+>")
_DROP = re.compile(r"<(script|style)\b.*?</\1>", re.I | re.S)
_HREF = re.compile(r"<a\b[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.I | re.S)


def _html_to_text(s: str) -> str:
    s = _DROP.sub(" ", s)
    s = _HREF.sub(lambda m: f"{m.group(2)} ({m.group(1)})", s)
    s = re.sub(r"<(br|/p|/div|/li|/tr)\b[^>]*>", "\n", s, flags=re.I)
    s = html.unescape(_TAG.sub(" ", s))
    return "\n".join(" ".join(line.split()) for line in s.splitlines() if line.strip())


def _part_text(part) -> str:
    try:
        text = part.get_content()
    except (LookupError, ValueError):
        return ""
    return _html_to_text(text) if part.get_content_type() == "text/html" else str(text).strip()


def body_text(msg) -> str:
    """The readable text: the main body, any forwarded emails inside it, and the names of attachments."""
    main = msg.get_body(preferencelist=("plain", "html")) if hasattr(msg, "get_body") else None
    chunks = [_part_text(main)] if main is not None else []
    names = []
    for part in msg.iter_attachments() if hasattr(msg, "iter_attachments") else []:
        if part.get_content_type() == "message/rfc822":
            inner = part.get_content()
            chunks.append(f"--- forwarded: {inner.get('From', '')} | {inner.get('Subject', '')} ---\n{body_text(inner)}")
        elif part.get_filename():
            names.append(part.get_filename())
    if names:
        chunks.append("Attachments: " + ", ".join(names))
    return "\n\n".join(c for c in chunks if c)


def html_part(msg) -> str | None:
    part = msg.get_body(preferencelist=("html",)) if hasattr(msg, "get_body") else None
    try:
        return part.get_content() if part is not None else None
    except (LookupError, ValueError):
        return None


_GM = re.compile(rb"X-GM-(MSGID|THRID) (\d+)")


def gm_ids(meta: bytes) -> tuple[str | None, str | None]:
    found = {k.decode(): v.decode() for k, v in _GM.findall(meta or b"")}
    return found.get("MSGID"), found.get("THRID")


def gmail_link(msgid) -> str | None:
    try:
        return f"https://mail.google.com/mail/u/0/#all/{int(msgid):x}"
    except (TypeError, ValueError):
        return None


def form_to_expect(form: dict) -> dict:
    get = lambda k: (form.get(k) or [""])[0].strip()  # noqa: E731
    exp = {k: (get(k) or None) for k in TEXT_FIELDS}
    exp["level"] = get("level") if get("level") in mx.LEVELS else "unknown"
    exp["remote"] = get("remote") if get("remote") in mx.REMOTE else "unknown"
    exp["ask"] = get("ask") if get("ask") in mx.ASKS else "other"
    exp["deadline"] = mx._deadline(get("deadline"))
    exp["suspicious"] = get("suspicious") == "on"
    return exp


def _select(name, options, chosen=None):
    blank = "<option value=''>— not stated —</option>"
    return f"<select name='{name}'>" + blank + "".join(
        f"<option{' selected' if o == chosen else ''}>{o}</option>" for o in options) + "</select>"


def page(rec: dict, n: int, total: int, answered: int = 0, prefill: dict | None = None) -> str:
    e = html.escape
    pre = prefill or {}
    fields = "".join(f"<label>{k}<input name='{k}' size='60' value='{e(pre.get(k) or '', quote=True)}'></label>"
                     for k in TEXT_FIELDS)
    link = ""
    meta = "".join(f"<br><b>{k}:</b> {e(rec[k])}" for k in ("date", "to") if rec.get(k))
    thread = "".join(f"<details><summary>{e(t.get('date', ''))} · {e(t.get('sender', ''))}</summary><pre>"
                     f"{e(t.get('body', ''))}</pre></details>" for t in rec.get("thread") or [])
    thread = f"<h3>Earlier in this thread ({len(rec['thread'])})</h3>{thread}" if thread else ""
    return f"""<!doctype html><meta charset=utf-8><title>Label job mail {n}/{total}</title>
<style>body{{font:15px system-ui;max-width:860px;margin:2em auto;padding:0 1em}}pre{{white-space:pre-wrap;
background:#f4f4f4;padding:1em;max-height:45vh;overflow:auto}}label{{display:block;margin:.4em 0}}
input,select{{font:inherit;margin-left:.5em}}button{{font:inherit;margin:.3em .3em 0 0}}</style>
<h2>Email {n} · {answered} of {total} labelled</h2><p>Fill in what the email says; leave blank if it doesn't say. Nothing here leaves this
Mac. Codes and sign-in links show as [hidden].</p>
<p><b>From:</b> {e(rec['sender'])}<br><b>Subject:</b> {e(rec['subject'])}{meta}</p>
<details open><summary>Formatted view (as designed; images and scripts blocked)</summary>
<iframe src='/formatted/{n - 1}' sandbox style='width:100%;height:55vh;border:1px solid #ccc'></iframe></details>
<details><summary>Plain text</summary><pre>{e(rec['body'])}</pre></details>
{thread}
<form method=post>
<button name=action value=gmail>Open the thread in Gmail (your browser)</button>
<button name=action value=back>&larr; Back</button>
{fields}<label>level{_select('level', mx.LEVELS, pre.get('level'))}</label>
<label>remote{_select('remote', mx.REMOTE, pre.get('remote'))}</label><label>ask{_select('ask', mx.ASKS, pre.get('ask'))}</label>
<label>deadline (YYYY-MM-DD)<input name=deadline value='{e(pre.get('deadline') or '', quote=True)}'></label>
<label><input type=checkbox name=suspicious{' checked' if pre.get('suspicious') else ''}> suspicious (asks for secrets/money, or a mismatched address)</label>
<button name=action value=save>Save and next</button>
<button name=action value=oldjob>Skip: about my current/old job (offboarding, pay, benefits)</button>
<button name=action value=skip>Skip: not job mail</button>
<p><label>Can't tell? Say what's missing (not the email's text):<br><textarea name=note rows=2 cols=70></textarea></label>
<button name=action value=canttell>Can't tell what this is</button></p>
</form>"""


THREAD_MAX, THREAD_CHARS = 5, 3000


def _parse(raw: bytes):
    return email.message_from_bytes(raw, policy=email.policy.default)


def _fetch_one(srt, conn, uid, items="(X-GM-MSGID X-GM-THRID BODY.PEEK[])"):
    data = srt._ok(*conn.M.uid("FETCH", uid, items), what="fetch")
    part = next(p for p in data if isinstance(p, tuple))
    return part[0], _parse(part[1])


_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def imap_date(d) -> str:
    return f"{d.day:02d}-{_MONTHS[d.month - 1]}-{d.year}"


def newest_first(records: list[dict], count: int) -> list[dict]:
    from email.utils import parsedate_to_datetime

    def when(r):
        try:
            return parsedate_to_datetime(r.get("date") or "").timestamp()
        except (TypeError, ValueError):
            return float("-inf")
    return sorted(records, key=when, reverse=True)[:count]


def fetch(count: int, since: str = SINCE_DEFAULT) -> list[dict]:
    import mail_sorter as srt
    acct = json.loads((srt._default_config_dir() / "gmail.json").read_text())
    s = srt.account_settings("gmail", acct)
    conn = srt.ImapConnection(s["host"], s["address"], srt.keychain_password(s["keychain_service"], s["address"]),
                              s["provider"])
    try:
        from datetime import date
        out = []
        for folder in FOLDERS:
            srt._ok(*conn.M.select(srt.imap_quote(srt.imap_utf7(folder)), readonly=True), what="examine")
            uids = srt._ok(*conn.M.uid("SEARCH", "SINCE", imap_date(date.fromisoformat(since))), what="search")[0].split()
            out.extend(_fetch_folder(srt, conn, uids[-count:]))
        out = newest_first(out, count)
        _add_threads(srt, conn, out)
        return out
    finally:
        conn.close()


def _fetch_folder(srt, conn, uids) -> list[dict]:
    out = []
    if True:
        for uid in uids:
            meta, m = _fetch_one(srt, conn, uid)
            msgid, thrid = gm_ids(meta)
            out.append({"sender": mail_screen.screen(str(m.get("From", ""))),
                        "subject": mail_screen.screen(str(m.get("Subject", ""))),
                        "body": mail_screen.screen(body_text(m))[:mx.BODY_BUDGET],
                        "date": str(m.get("Date", "")), "to": mail_screen.screen(", ".join(
                            str(m.get(h, "")) for h in ("To", "Cc") if m.get(h))),
                        "link": gmail_link(msgid), "_msgid": msgid, "_thrid": thrid,
                        "html": mail_screen.screen(html_part(m)) if html_part(m) else None})
    return out


def _add_threads(srt, conn, out) -> None:
    """The rest of each thread, from All Mail (earlier messages may sit in other folders). Shown, never saved."""
    if True:
        srt._ok(*conn.M.select(srt.imap_quote("[Gmail]/All Mail"), readonly=True), what="examine all mail")
        for rec in out:
            rec["thread"] = []
            if not rec["_thrid"]:
                continue
            others = srt._ok(*conn.M.uid("SEARCH", "X-GM-THRID", rec["_thrid"]), what="thread")[0].split()
            for tuid in others[-(THREAD_MAX + 1):]:
                meta, t = _fetch_one(srt, conn, tuid)
                if gm_ids(meta)[0] == rec["_msgid"]:
                    continue
                rec["thread"].append({"sender": mail_screen.screen(str(t.get("From", ""))), "date": str(t.get("Date", "")),
                                      "body": mail_screen.screen(body_text(t))[:THREAD_CHARS]})


SAVED_KEYS = ("sender", "subject", "body")     # the test case is the one email; thread, link and ids are for viewing


CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src 'none'; font-src 'none'; frame-ancestors 'self'"


class Session:
    """The labelling state: which email is shown, and one answer per email (relabelling replaces it). Every answer
    is rewritten to STORE at once, so a crash loses nothing. `opener` opens a URL in the owner's own browser."""

    def __init__(self, records: list[dict], want: int, opener=None, answers: dict | None = None, review: bool = False,
                 guesses: dict | None = None, guessed_by: str | None = None):
        self.records, self.want, self.i, self.answers, self.review = records, want, 0, dict(answers or {}), review
        self.guesses, self.guessed_by = dict(guesses or {}), guessed_by
        self.skips: dict[int, str] = {}
        self.opener = opener or (lambda url: subprocess.run(["/usr/bin/open", url], check=False))

    @property
    def done(self) -> bool:
        if self.review:                      # walk every email being reviewed, answered or not
            return self.i >= len(self.records)
        return len(self.answers) >= self.want or self.i >= len(self.records)

    def _write(self):
        STORE.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(STORE.parent, 0o700)
        tmp = STORE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            for n, (idx, exp) in enumerate(sorted(self.answers.items()), 1):
                rec = self.records[idx]
                row = {**{k: rec[k] for k in SAVED_KEYS}, "id": f"real-{n}", "kind": "job", "expect": exp}
                if idx in self.guesses:             # the anchoring record: who pre-filled, what the owner changed
                    g = self.guesses[idx]
                    row["prefilled_by"] = self.guessed_by
                    row["corrected"] = sorted(k for k in exp if k in g and exp[k] != g[k])
                f.write(json.dumps(row) + "\n")
        os.replace(tmp, STORE)
        tmp = SKIPS.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            for idx, kind in sorted(self.skips.items()):
                f.write(json.dumps({**{k: self.records[idx][k] for k in SAVED_KEYS}, "kind": kind}) + "\n")
        os.replace(tmp, SKIPS)

    def post(self, form: dict) -> None:
        action = (form.get("action") or [""])[0]
        if action == "back":
            self.i = max(0, self.i - 1)
            return
        if action == "gmail":
            link = self.records[self.i].get("link") or ""
            if link.startswith("https://mail.google.com/"):
                self.opener(link)
            return
        if action == "save":
            self.answers[self.i] = form_to_expect(form)
        else:
            self.answers.pop(self.i, None)
        kind = {"skip": "not_job", "oldjob": "old_job"}.get(action)
        if kind:
            self.skips[self.i] = kind
        else:
            self.skips.pop(self.i, None)
        if action == "canttell":
            note = (form.get("note") or [""])[0].strip()[:500]
            NOTES.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(NOTES, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a") as f:
                f.write(json.dumps({"email": self.i + 1, "note": note}) + "\n")
        self._write()
        self.i += 1

    def page(self) -> str:
        if self.done:
            return f"<p>Done: {len(self.answers)} labelled. You can close this window.</p>"
        guess = self.i in self.guesses and self.i not in self.answers
        html_ = page(self.records[self.i], self.i + 1, self.want, len(self.answers),
                     self.answers.get(self.i) or self.guesses.get(self.i))
        if guess:
            html_ = html_.replace("<form method=post>", f"<p style='background:#fff4c2;padding:.5em'>Pre-filled by "
                                  f"{html.escape(self.guessed_by or 'the model')}: fix anything wrong. Answer from the email "
                                  f"only, don't open its links; if the email doesn't say, pick or leave "
                                  f"'not stated'.</p><form method=post>", 1)
        return html_

    def formatted(self, idx: int) -> tuple[str, dict]:
        rec = self.records[idx] if 0 <= idx < len(self.records) else {}
        body = rec.get("html") or "<p>This email has no formatted version; the text above is all of it.</p>"
        return body, {"Content-Security-Policy": CSP, "Content-Type": "text/html; charset=utf-8"}


def guess_all(records: list[dict], extractor) -> dict:
    """The model's answer for each email, by index; an email it fails on just has no pre-fill."""
    out = {}
    for i, rec in enumerate(records):
        try:
            out[i] = extractor.extract(mx.MailInput(rec["sender"], rec["subject"], rec["body"])).fields
        except Exception as exc:  # noqa: BLE001 - one failed guess must not stop the form
            print(f"  no pre-fill for email {i + 1}: {type(exc).__name__}", flush=True)
    return out


def match_saved(records: list[dict], saved: list[dict]) -> tuple[list[dict], dict, int]:
    """The fetched emails that have a saved answer (by sender + subject), in fetch order, with their answers by new
    index, and how many saved answers matched nothing (the email has left the folder)."""
    by_key: dict[tuple, list] = {}
    for r in saved:                                   # a list per key: two emails can share sender and subject
        by_key.setdefault((r["sender"], r["subject"]), []).append(r["expect"])
    kept, answers = [], {}
    for rec in records:
        queue = by_key.get((rec["sender"], rec["subject"]))
        if queue:
            answers[len(kept)] = queue.pop(0)
            kept.append(rec)
    return kept, answers, sum(len(q) for q in by_key.values())


def serve(records: list[dict], want: int, port: int, answers: dict | None = None, review: bool = False,
          guesses: dict | None = None, guessed_by: str | None = None) -> None:
    sess = Session(records, want, answers=answers, review=review, guesses=guesses, guessed_by=guessed_by)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):          # never echo request contents
            pass

        def _send(self, body: str, headers: dict | None = None):
            b = body.encode()
            self.send_response(200)
            for k, v in (headers or {"Content-Type": "text/html; charset=utf-8"}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.path.startswith("/formatted/"):
                try:
                    self._send(*sess.formatted(int(self.path.rsplit("/", 1)[1])))
                except ValueError:
                    self._send("<p>No such email.</p>")
                return
            self._send(sess.page())

        def do_POST(self):
            sess.post(parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()))
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()

    srv = HTTPServer(("127.0.0.1", port), H)
    print(f"labelling form: http://127.0.0.1:{port}  ({len(records)} emails fetched, want {want})", flush=True)
    while not sess.done:
        srv.handle_request()
    print(f"saved {len(sess.answers)} to {STORE}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=10)
    ap.add_argument("--scan", type=int, default=40, help="newest N in the label to offer (skip the non-job ones)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--review", action="store_true", help="re-open the saved answers to correct them")
    ap.add_argument("--since", default=SINCE_DEFAULT, help="only mail on or after this date (YYYY-MM-DD)")
    ap.add_argument("--prefill", default="qwen3.5:4b", help="local model whose guesses fill the form ('' for none)")
    ap.add_argument("--host", default=mx.DEFAULT_HOST, help="the Ollama that runs --prefill")
    ap.add_argument("--fresh", action="store_true", help="set the saved answers aside (kept as .old) and start over")
    a = ap.parse_args(argv)
    if a.fresh and STORE.exists():
        STORE.rename(STORE.with_suffix(f".old-{int(__import__('time').time())}"))
    records = fetch(a.scan, a.since)
    if a.review:
        text = STORE.read_text()
        STORE.with_suffix(".jsonl.bak").write_text(text)     # review rewrites STORE; keep what was there
        os.chmod(STORE.with_suffix(".jsonl.bak"), 0o600)
        saved = [json.loads(line) for line in text.splitlines() if line.strip()]
        kept, answers, missing = match_saved(records, saved)
        print(f"review: {len(kept)} saved answers found ({missing} no longer in the newest {a.scan})", flush=True)
        serve(kept, len(kept), a.port, answers, review=True)
    else:
        guesses, by = {}, None
        if a.prefill:
            by = f"ollama:{a.prefill}"
            print(f"pre-filling {len(records)} emails with {by} ...", flush=True)
            guesses = guess_all(records, mx.OllamaExtractor(a.prefill, host=a.host))
        serve(records, a.count, a.port, guesses=guesses, guessed_by=by)
    return 0


if __name__ == "__main__":
    sys.exit(main())
