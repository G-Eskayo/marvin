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


# ── context for the labeller (2026-12-04: "seeing the message content would make things a lot more clear") ─────

def test_a_forwarded_email_and_attachment_names_are_in_the_body():
    inner = EmailMessage()
    inner["From"], inner["Subject"] = "hr@acme.com", "Role details"
    inner.set_content("Senior ML Engineer, Boulder")
    outer = EmailMessage()
    outer.set_content("FYI, see below")
    outer.add_attachment(inner)
    outer.add_attachment(b"%PDF-1.4", maintype="application", subtype="pdf", filename="JD.pdf")
    out = lr.body_text(outer)
    assert "FYI, see below" in out and "Senior ML Engineer, Boulder" in out and "JD.pdf" in out


def test_gmail_link_is_built_from_the_message_id_in_hex():
    assert lr.gmail_link("1786012345678901234") == "https://mail.google.com/mail/u/0/#all/" + format(1786012345678901234, "x")
    assert lr.gmail_link(None) is None and lr.gmail_link("not-a-number") is None


def test_gm_ids_are_parsed_from_the_fetch_response_line():
    meta = b'12 (X-GM-THRID 1786000000000000001 X-GM-MSGID 1786012345678901234 UID 5521 BODY[] {3456}'
    assert lr.gm_ids(meta) == ("1786012345678901234", "1786000000000000001")
    assert lr.gm_ids(b"12 (UID 5 BODY[] {3})") == (None, None)


def test_page_shows_date_recipients_link_and_the_thread_escaped():
    rec = {"sender": "a@b.com", "subject": "s", "body": "b", "date": "Thu, 4 Dec 2026", "to": "me@x.com",
           "link": "https://mail.google.com/mail/u/0/#all/abc",
           "thread": [{"sender": "<b>x</b>", "date": "Dec 1", "body": "earlier <script>"}]}
    html = lr.page(rec, 1, 10)
    assert "Thu, 4 Dec 2026" in html and "me@x.com" in html and "#all/abc" in html
    assert "earlier &lt;script&gt;" in html and "<b>x</b>" not in html


def test_the_old_job_option_is_a_skip_that_is_counted_separately():
    assert "oldjob" in lr.page({"sender": "a", "subject": "b", "body": "c"}, 1, 10)


def test_only_the_email_itself_is_saved_never_the_thread_or_link():
    assert set(lr.SAVED_KEYS) == {"sender", "subject", "body"}
