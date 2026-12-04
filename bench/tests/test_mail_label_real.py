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
    assert "Thu, 4 Dec 2026" in html and "me@x.com" in html and "value=gmail" in html   # opens in the real browser
    assert "earlier &lt;script&gt;" in html and "<b>x</b>" not in html


def test_the_old_job_option_is_a_skip_that_is_counted_separately():
    assert "oldjob" in lr.page({"sender": "a", "subject": "b", "body": "c"}, 1, 10)


def test_only_the_email_itself_is_saved_never_the_thread_or_link():
    assert set(lr.SAVED_KEYS) == {"sender", "subject", "body"}


# ── the form as a session: back/next, relabel, open in the real browser, formatted view, notes (2026-12-04) ─────

import json  # noqa: E402

import pytest  # noqa: E402


def _recs(n=3):
    return [{"sender": f"s{i}", "subject": f"subj{i}", "body": f"body{i}", "link": f"https://mail.google.com/mail/u/0/#all/{i:x}",
             "html": f"<p>hello {i}</p><img src='https://track.example/p.gif'><script>x()</script>"} for i in range(n)]


@pytest.fixture
def sess(tmp_path, monkeypatch):
    monkeypatch.setattr(lr, "STORE", tmp_path / "real.jsonl")
    monkeypatch.setattr(lr, "NOTES", tmp_path / "notes.jsonl")
    opened = []
    s = lr.Session(_recs(), want=2, opener=opened.append)
    s.opened = opened
    return s


def _form(action, **kw):
    return {"action": [action], **{k: [v] for k, v in kw.items()}}


def test_back_returns_to_the_previous_email_and_next_moves_on(sess):
    sess.post(_form("skip"))
    assert sess.i == 1
    sess.post(_form("back"))
    assert sess.i == 0
    sess.post(_form("back"))
    assert sess.i == 0                      # never below the first


def test_relabelling_an_email_replaces_its_answer_not_adds_one(sess):
    sess.post(_form("save", company="Acme"))
    sess.post(_form("back"))
    sess.post(_form("save", company="Acme Robotics"))
    rows = [json.loads(l) for l in lr.STORE.read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["expect"]["company"] == "Acme Robotics"


def test_skipping_an_email_you_labelled_earlier_removes_its_answer(sess):
    sess.post(_form("save", company="Acme"))
    sess.post(_form("back"))
    sess.post(_form("skip"))
    assert lr.STORE.read_text().strip() == ""


def test_open_in_gmail_uses_the_real_browser_and_stays_on_the_email(sess):
    sess.post(_form("gmail"))
    assert sess.opened == ["https://mail.google.com/mail/u/0/#all/0"] and sess.i == 0


def test_open_refuses_anything_that_is_not_a_gmail_link(sess):
    sess.records[0]["link"] = "https://evil.example/x"
    sess.post(_form("gmail"))
    assert sess.opened == []


def test_formatted_view_blocks_images_scripts_and_network(sess):
    body, headers = sess.formatted(0)
    csp = headers["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "img-src" not in csp.replace("img-src 'none'", "")
    assert "hello 0" in body


def test_formatted_view_of_a_text_only_email_says_so(sess):
    sess.records[1]["html"] = None
    body, _ = sess.formatted(1)
    assert "no formatted version" in body.lower()


def test_cant_tell_saves_only_the_note_and_moves_on(sess):
    sess.post(_form("canttell", note="only says 'see message on LinkedIn'"))
    rows = [json.loads(l) for l in lr.NOTES.read_text().splitlines()]
    assert rows == [{"email": 1, "note": "only says 'see message on LinkedIn'"}]
    assert "body0" not in lr.NOTES.read_text() and sess.i == 1


def test_done_after_enough_answers(sess):
    sess.post(_form("save", company="A"))
    sess.post(_form("save", company="B"))
    assert sess.done


def test_html_part_is_extracted_when_present():
    m = EmailMessage()
    m.set_content("plain")
    m.add_alternative("<p>rich</p>", subtype="html")
    assert "rich" in lr.html_part(m)
    p = EmailMessage()
    p.set_content("plain only")
    assert lr.html_part(p) is None


def test_formatted_view_is_inline_in_a_sandboxed_frame():
    html = lr.page({"sender": "a", "subject": "b", "body": "c"}, 3, 10)
    assert "<iframe src='/formatted/2' sandbox" in html and "allow-scripts" not in html


# ── 2026-12-04: untouched dropdowns saved their first option ("intern" x7). Blank default + review mode. ──────────

def test_dropdowns_start_on_not_stated_so_nothing_is_picked_for_you():
    html = lr.page({"sender": "a", "subject": "b", "body": "c"}, 1, 10)
    for name in ("level", "remote", "ask"):
        start = html.index(f"<select name='{name}'>")
        first = html[start:html.index("</option>", start)]
        assert "<option value=''" in first, name


def test_a_blank_dropdown_saves_unknown_or_other():
    exp = lr.form_to_expect({"level": [""], "remote": [""], "ask": [""]})
    assert exp["level"] == "unknown" and exp["remote"] == "unknown" and exp["ask"] == "other"


def test_prefilled_answers_are_shown_selected_and_escaped():
    pre = {"company": "Acme <x>", "role": None, "level": "se2", "remote": "hybrid", "ask": "offer", "deadline": "2026-12-11",
           "suspicious": True, "location": None, "pay": None, "posting_url": None}
    html = lr.page({"sender": "a", "subject": "b", "body": "c"}, 1, 10, prefill=pre)
    assert "value='Acme &lt;x&gt;'" in html and "<option selected>se2</option>" in html
    assert "<option selected>hybrid</option>" in html and "<option selected>offer</option>" in html
    assert "value='2026-12-11'" in html and "name=suspicious checked" in html


def test_review_mode_keeps_earlier_answers_and_ends_after_the_last_email(tmp_path, monkeypatch):
    monkeypatch.setattr(lr, "STORE", tmp_path / "real.jsonl")
    recs = _recs(3)
    old = {0: {"company": "A", "level": "intern"}, 1: {"company": "B", "level": "intern"}, 2: {"company": "C"}}
    s = lr.Session(recs, want=3, opener=lambda u: None, answers=old, review=True)
    s.post(_form("save", company="A", level="se2"))
    assert not s.done
    s.post(_form("back"))
    s.post(_form("save", company="A", level="senior"))
    s.post(_form("save", company="B", level="se2"))
    assert not s.done                       # review walks all of them, even though 3 answers already exist
    s.post(_form("save", company="C", level="unknown"))
    assert s.done
    rows = [json.loads(l) for l in lr.STORE.read_text().splitlines()]
    assert [r["expect"]["level"] for r in rows] == ["senior", "se2", "unknown"]


def test_review_matches_saved_answers_to_fetched_emails_by_sender_and_subject():
    recs = _recs(3)
    saved = [{"sender": "s2", "subject": "subj2", "expect": {"company": "Two"}},
             {"sender": "s0", "subject": "subj0", "expect": {"company": "Zero"}},
             {"sender": "gone", "subject": "nope", "expect": {"company": "X"}}]
    kept, answers, missing = lr.match_saved(recs, saved)
    assert [r["sender"] for r in kept] == ["s0", "s2"] and answers == {0: {"company": "Zero"}, 1: {"company": "Two"}}
    assert missing == 1


def test_review_keeps_two_saved_answers_for_emails_with_the_same_sender_and_subject():
    recs = [{"sender": "a", "subject": "Your application"}, {"sender": "a", "subject": "Your application"},
            {"sender": "b", "subject": "x"}]
    saved = [{"sender": "a", "subject": "Your application", "expect": {"company": "First"}},
             {"sender": "a", "subject": "Your application", "expect": {"company": "Second"}}]
    kept, answers, missing = lr.match_saved(recs, saved)
    assert len(kept) == 2 and answers == {0: {"company": "First"}, 1: {"company": "Second"}} and missing == 0


# ── 2026-12-04: the newest 40 in "Job search" were high-school barista mail. Recent mail, both job folders. ──────

def test_imap_since_date_format():
    from datetime import date
    assert lr.imap_date(date(2026, 9, 1)) == "01-Sep-2026"


def test_newest_first_across_folders():
    from email.utils import format_datetime
    from datetime import datetime, timezone
    d = lambda day: format_datetime(datetime(2026, 11, day, tzinfo=timezone.utc))  # noqa: E731
    recs = [{"date": d(3), "subject": "a"}, {"date": d(20), "subject": "b"}, {"date": "garbage", "subject": "c"},
            {"date": d(10), "subject": "d"}]
    assert [r["subject"] for r in lr.newest_first(recs, 3)] == ["b", "d", "a"]


# ── 2026-12-04: the model fills in its guess, the owner corrects it (the role often isn't in the email at all) ──

GUESS = {"company": "Guessco", "role": "ML Engineer II", "level": "se2", "location": None, "remote": "hybrid",
         "pay": None, "posting_url": None, "ask": "apply", "deadline": None, "suspicious": False, "confidence": 0.8}


def test_the_models_guess_fills_the_form_until_the_owner_answers(tmp_path, monkeypatch):
    monkeypatch.setattr(lr, "STORE", tmp_path / "real.jsonl")
    s = lr.Session(_recs(2), want=2, opener=lambda u: None, guesses={0: GUESS}, guessed_by="m:4b")
    html = s.page()
    assert "value='Guessco'" in html and "<option selected>se2</option>" in html and "m:4b" in html
    s.post(_form("save", company="Realco", level="se2", ask="apply", remote="hybrid", role="ML Engineer II"))
    s.post(_form("back"))
    assert "value='Realco'" in s.page()        # the owner's answer wins over the guess


def test_saved_row_records_the_guesser_and_which_fields_were_corrected(tmp_path, monkeypatch):
    monkeypatch.setattr(lr, "STORE", tmp_path / "real.jsonl")
    s = lr.Session(_recs(2), want=1, opener=lambda u: None, guesses={0: GUESS}, guessed_by="m:4b")
    s.post(_form("save", company="Realco", role="ML Engineer II", level="", remote="hybrid", ask="apply"))
    row = json.loads(lr.STORE.read_text().splitlines()[0])
    assert row["prefilled_by"] == "m:4b" and sorted(row["corrected"]) == ["company", "level"]
    assert "Guessco" not in lr.STORE.read_text()   # the guess itself isn't the answer key


def test_guess_all_skips_emails_the_model_fails_on():
    class Flaky:
        def extract(self, msg):
            if msg.subject == "subj1":
                raise RuntimeError("boom")
            return type("E", (), {"fields": GUESS})()
    out = lr.guess_all(_recs(3), Flaky())
    assert set(out) == {0, 2} and out[0]["company"] == "Guessco"


# ── 2026-12-04: skips are labels too ("is it taking not job mail as feedback?"). Kept, with the reason. ──────────

def test_skips_are_saved_with_their_reason_and_relabel_replaces_them(tmp_path, monkeypatch):
    monkeypatch.setattr(lr, "STORE", tmp_path / "real.jsonl")
    monkeypatch.setattr(lr, "SKIPS", tmp_path / "skips.jsonl")
    s = lr.Session(_recs(3), want=3, opener=lambda u: None)
    s.post(_form("skip"))
    s.post(_form("oldjob"))
    rows = [json.loads(l) for l in lr.SKIPS.read_text().splitlines()]
    assert [(r["subject"], r["kind"]) for r in rows] == [("subj0", "not_job"), ("subj1", "old_job")]
    s.post(_form("back"))
    s.post(_form("save", company="X"))      # changed my mind: it was job mail
    rows = [json.loads(l) for l in lr.SKIPS.read_text().splitlines()]
    assert [r["kind"] for r in rows] == ["not_job"]
    assert len(lr.STORE.read_text().splitlines()) == 1


def test_skips_do_not_count_toward_the_ten(tmp_path, monkeypatch):
    monkeypatch.setattr(lr, "STORE", tmp_path / "real.jsonl")
    monkeypatch.setattr(lr, "SKIPS", tmp_path / "skips.jsonl")
    s = lr.Session(_recs(3), want=1, opener=lambda u: None)
    s.post(_form("skip"))
    assert not s.done
