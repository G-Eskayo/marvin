"""The real-mail labelling form for the extraction study (ticket 1406). Real mail never leaves the Mini: it's
stored outside every synced or committed folder, owner-only, screened. Tests cover the parts that can leak or
mislabel: where it's stored, body extraction, and how the form becomes an answer key."""
from __future__ import annotations

import stat
import sys
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))

import mail_label_real as lr  # noqa: E402


def test_the_store_is_outside_every_synced_or_committed_folder():
    p = lr.STORE.resolve()
    home = Path.home().resolve()
    for synced in (home / ".claude", home / ".agents", home / "Documents", home / "Desktop",
                   home / "Library" / "Mobile Documents"):
        assert synced not in p.parents, synced


def test_saving_creates_an_owner_only_file(tmp_path, monkeypatch):
    monkeypatch.setattr(lr, "STORE", tmp_path / "x" / "real.jsonl")
    lr.save({"sender": "a", "subject": "b", "body": "c", "expect": {}})
    mode = stat.S_IMODE(lr.STORE.stat().st_mode)
    assert mode == 0o600 and stat.S_IMODE(lr.STORE.parent.stat().st_mode) == 0o700


def test_body_prefers_plain_text():
    m = EmailMessage()
    m.set_content("plain body")
    m.add_alternative("<p>html body</p>", subtype="html")
    assert lr.body_text(m) == "plain body"


def test_html_only_body_is_stripped_to_text_with_links_kept():
    m = EmailMessage()
    m.set_content("<html><style>p{}</style><p>Hello <a href='https://jobs.example.com/1'>apply</a></p>"
                  "<script>x()</script></html>", subtype="html")
    out = lr.body_text(m)
    assert "Hello" in out and "https://jobs.example.com/1" in out and "x()" not in out and "<p>" not in out


def test_form_becomes_an_answer_key_with_blanks_as_null():
    form = {"company": ["  Acme "], "role": [""], "level": ["se2"], "remote": ["unknown"], "ask": ["reply"],
            "posting_url": [""], "deadline": ["2026-12-11"], "location": [""], "pay": [""]}
    exp = lr.form_to_expect(form)
    assert exp == {"company": "Acme", "role": None, "level": "se2", "remote": "unknown", "ask": "reply",
                   "posting_url": None, "deadline": "2026-12-11", "location": None, "pay": None,
                   "suspicious": False}


def test_form_rejects_values_outside_the_schema():
    exp = lr.form_to_expect({"level": ["godlike"], "ask": ["x"], "remote": ["mars"], "deadline": ["soon"],
                             "suspicious": ["on"]})
    assert exp["level"] == "unknown" and exp["ask"] == "other" and exp["remote"] == "unknown"
    assert exp["deadline"] is None and exp["suspicious"] is True


def test_page_escapes_mail_content():
    html = lr.page({"sender": "<script>alert(1)</script>", "subject": "s & t", "body": "<img src=x>"}, 1, 10)
    assert "<script>alert" not in html and "<img src=x>" not in html and "&amp;" in html
