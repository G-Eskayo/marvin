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
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "lib"))

import mail_extract as mx  # noqa: E402
import mail_screen  # noqa: E402

STORE = Path.home() / "Library" / "Application Support" / "marvin" / "mail-eval" / "real.jsonl"
FOLDER = "Job search"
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


def body_text(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html")) if hasattr(msg, "get_body") else None
    if part is None:
        return ""
    text = part.get_content()
    return _html_to_text(text) if part.get_content_type() == "text/html" else text.strip()


def form_to_expect(form: dict) -> dict:
    get = lambda k: (form.get(k) or [""])[0].strip()  # noqa: E731
    exp = {k: (get(k) or None) for k in TEXT_FIELDS}
    exp["level"] = get("level") if get("level") in mx.LEVELS else "unknown"
    exp["remote"] = get("remote") if get("remote") in mx.REMOTE else "unknown"
    exp["ask"] = get("ask") if get("ask") in mx.ASKS else "other"
    exp["deadline"] = mx._deadline(get("deadline"))
    exp["suspicious"] = get("suspicious") == "on"
    return exp


def _select(name, options):
    return f"<select name='{name}'>" + "".join(f"<option>{o}</option>" for o in options) + "</select>"


def page(rec: dict, n: int, total: int) -> str:
    e = html.escape
    fields = "".join(f"<label>{k}<input name='{k}' size='60'></label>" for k in TEXT_FIELDS)
    return f"""<!doctype html><meta charset=utf-8><title>Label job mail {n}/{total}</title>
<style>body{{font:15px system-ui;max-width:860px;margin:2em auto;padding:0 1em}}pre{{white-space:pre-wrap;
background:#f4f4f4;padding:1em;max-height:45vh;overflow:auto}}label{{display:block;margin:.4em 0}}
input,select{{font:inherit;margin-left:.5em}}</style>
<h2>Email {n} of {total}</h2><p>Fill in what the email says; leave blank if it doesn't say. Nothing here leaves this
Mac.</p><p><b>From:</b> {e(rec['sender'])}<br><b>Subject:</b> {e(rec['subject'])}</p><pre>{e(rec['body'])}</pre>
<form method=post>{fields}<label>level{_select('level', mx.LEVELS)}</label><label>remote{_select('remote', mx.REMOTE)}
</label><label>ask{_select('ask', mx.ASKS)}</label><label>deadline (YYYY-MM-DD)<input name=deadline></label>
<label><input type=checkbox name=suspicious> suspicious (asks for secrets/money, or a mismatched address)</label>
<button name=action value=save>Save and next</button> <button name=action value=skip>Skip (not a job email)</button>
</form>"""


def fetch(count: int) -> list[dict]:
    import mail_sorter as srt
    acct = json.loads((srt._default_config_dir() / "gmail.json").read_text())
    s = srt.account_settings("gmail", acct)
    conn = srt.ImapConnection(s["host"], s["address"], srt.keychain_password(s["keychain_service"], s["address"]),
                              s["provider"])
    try:
        srt._ok(*conn.M.select(srt.imap_quote(srt.imap_utf7(FOLDER)), readonly=True), what="examine")
        uids = srt._ok(*conn.M.uid("SEARCH", "ALL"), what="search")[0].split()[-count:][::-1]
        out = []
        for uid in uids:
            data = srt._ok(*conn.M.uid("FETCH", uid, "(BODY.PEEK[])"), what="fetch")
            raw = next(p[1] for p in data if isinstance(p, tuple))
            m = email.message_from_bytes(raw, policy=email.policy.default)
            out.append({"sender": mail_screen.screen(str(m.get("From", ""))),
                        "subject": mail_screen.screen(str(m.get("Subject", ""))),
                        "body": mail_screen.screen(body_text(m))[:mx.BODY_BUDGET]})
        return out
    finally:
        conn.close()


def serve(records: list[dict], want: int, port: int) -> None:
    state = {"i": 0, "saved": 0}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):          # never echo request contents
            pass

        def _send(self, body: str):
            b = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if state["saved"] >= want or state["i"] >= len(records):
                self._send(f"<p>Done: {state['saved']} labelled. You can close this window.</p>")
                return
            self._send(page(records[state["i"]], state["saved"] + 1, want))

        def do_POST(self):
            form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode())
            if form.get("action", [""])[0] == "save" and state["i"] < len(records):
                save({**records[state["i"]], "id": f"real-{state['saved'] + 1}", "kind": "job",
                      "expect": form_to_expect(form)})
                state["saved"] += 1
            state["i"] += 1
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()

    srv = HTTPServer(("127.0.0.1", port), H)
    print(f"labelling form: http://127.0.0.1:{port}  ({len(records)} emails fetched, want {want})", flush=True)
    while state["saved"] < want and state["i"] < len(records):
        srv.handle_request()
    print(f"saved {state['saved']} to {STORE}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=10)
    ap.add_argument("--scan", type=int, default=40, help="newest N in the label to offer (skip the non-job ones)")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args(argv)
    serve(fetch(a.scan), a.count, a.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
