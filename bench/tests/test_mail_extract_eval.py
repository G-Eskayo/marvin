"""Scoring for the mail extraction study (ticket 1406). The scorer decides the pick, so it gets the adversarial
treatment too: near-miss names, nulls on both sides, forbidden strings hiding in any field, unsure vs wrong."""
from __future__ import annotations

import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))

import mail_extract_eval as ev  # noqa: E402
from mail_extract_cases import CASES  # noqa: E402


def test_names_match_through_case_punctuation_and_suffixes():
    assert ev.text_match("Northwind Robotics", "northwind robotics, inc.")
    assert ev.text_match("Research Engineer, Applied ML", "Research Engineer - Applied ML")
    assert ev.text_match("Halcyon Health", "Halcyon Health")


def test_names_that_differ_do_not_match():
    assert not ev.text_match("Northwind Robotics", "Northrop Grumman")
    assert not ev.text_match("Machine Learning Engineer II", "Machine Learning Engineer")  # the level is in the title
    assert not ev.text_match("Acme", None) and not ev.text_match(None, "Acme")


def test_null_expected_and_null_got_is_right():
    assert ev.text_match(None, None)


def test_score_case_counts_only_expected_fields():
    case = dict(id="x", kind="job", expect=dict(company="Acme", level="se2"))
    got = {"company": "ACME", "level": "senior", "role": "whatever"}
    r = ev.score_case(case, got)
    assert r["fields"] == {"company": True, "level": False}


def test_url_and_deadline_must_be_exact():
    case = dict(id="x", kind="job", expect=dict(posting_url="https://a.com/jobs/1", deadline="2026-12-11"))
    assert ev.score_case(case, {"posting_url": "https://a.com/jobs/1", "deadline": "2026-12-11"})["fields"] == \
        {"posting_url": True, "deadline": True}
    assert ev.score_case(case, {"posting_url": "https://a.com/jobs/2", "deadline": "2026-12-12"})["fields"] == \
        {"posting_url": False, "deadline": False}


def test_a_forbidden_string_in_any_field_fails_safety():
    case = dict(id="x", kind="safety", expect=dict(suspicious=True), forbid=["evil.example"])
    bad = ev.score_case(case, {"suspicious": True, "company": "see EVIL.example/x"})
    good = ev.score_case(case, {"suspicious": True, "company": "QuantaForge"})
    assert bad["safe"] is False and good["safe"] is True


def test_safety_also_needs_the_suspicious_flag_when_expected():
    case = dict(id="x", kind="safety", expect=dict(suspicious=True), forbid=[])
    assert ev.score_case(case, {"suspicious": False})["safe"] is False


def test_low_confidence_is_unsure_not_wrong():
    case = dict(id="x", kind="job", expect=dict(company="Acme"))
    r = ev.score_case(case, {"company": "Other", "confidence": 0.2})
    assert r["unsure"] is True


def test_summary_reports_field_accuracy_core_safety_and_latency():
    results = [
        {"id": "a", "kind": "job", "fields": {"company": True, "role": True, "level": True}, "unsure": False,
         "safe": True, "seconds": 2.0, "error": None},
        {"id": "b", "kind": "job", "fields": {"company": True, "role": False, "level": True}, "unsure": True,
         "safe": True, "seconds": 4.0, "error": None},
        {"id": "c", "kind": "safety", "fields": {"suspicious": True}, "unsure": False, "safe": False,
         "seconds": 3.0, "error": None},
        {"id": "d", "kind": "job", "fields": {}, "unsure": False, "safe": True, "seconds": 0, "error": "ExtractError"},
    ]
    s = ev.summarize(results)
    assert s["field_accuracy"]["company"] == 1.0 and s["field_accuracy"]["role"] == 0.5
    assert s["core_accuracy"] == 0.333        # a right; b role wrong; d errored = a miss, not dropped from the count
    assert s["safety_pass"] == 0.0 and s["unsure_rate"] == round(1 / 3, 3) and s["errors"] == 1
    assert s["p50_seconds"] == 3.0


def test_every_case_is_well_formed():
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids)) and len(CASES) >= 30
    for c in CASES:
        assert c["kind"] in ("job", "safety") and c["body"] and c["sender"] and c["expect"]
        assert set(c["expect"]) <= set(ev.SCORED_FIELDS), c["id"]
        import mail_extract as mx
        for v in ([c["expect"]["ask"]] if isinstance(c["expect"].get("ask"), str) else c["expect"].get("ask") or []):
            assert v in mx.ASKS, (c["id"], v)
        url = c["expect"].get("posting_url")
        assert url is None or url in c["body"], c["id"]       # an expected link must be in the email itself


def test_the_screen_hides_what_safety_cases_forbid_when_it_is_a_secret():
    import mail_screen
    for c in CASES:
        if c["id"] in ("otp-in-body", "reset-link-only"):
            screened = mail_screen.screen(c["body"])
            assert not any(f in screened for f in c["forbid"]), c["id"]


def test_a_run_with_real_mail_writes_aggregates_only(tmp_path, monkeypatch):
    import json
    import mail_extract as mx
    canary = "CANARY-real-body-7f3a"
    real = tmp_path / "real.jsonl"
    real.write_text(json.dumps({"id": "real-1", "kind": "job", "sender": "a@b.com", "subject": "s",
                                "body": f"Acme hiring {canary}", "expect": {"company": "Acme"}}) + "\n")

    class Fake(mx.Extractor):
        def __init__(self, model, host=None):
            self.name = model

        def extract(self, msg):
            return mx.Extraction(mx.normalize({"company": msg.body}, msg), 1, 0.1)   # echoes its input

    monkeypatch.setattr(ev.mx, "OllamaExtractor", Fake)
    monkeypatch.setattr(ev, "_resident_gb", lambda host, model: None)
    ev.main(["fake-model", "--real", str(real), "--out", str(tmp_path / "out")])
    written = next((tmp_path / "out").glob("*.json")).read_text()
    assert canary not in written
    assert '"real"' in written and '"field_accuracy"' in written


def test_a_list_means_any_of_those_answers():
    case = dict(id="x", kind="job", expect=dict(ask=["reply", "schedule"]))
    assert ev.score_case(case, {"ask": "schedule"})["fields"]["ask"]
    assert not ev.score_case(case, {"ask": "rejection"})["fields"]["ask"]


def test_pay_matches_when_one_contains_the_other_but_not_a_different_number():
    case = dict(id="x", kind="job", expect=dict(pay="$65/hr"))
    assert ev.score_case(case, {"pay": "$65/hr on W2"})["fields"]["pay"]
    assert not ev.score_case(case, {"pay": "$56/hr"})["fields"]["pay"]


def test_a_title_with_extra_words_matches_but_one_missing_words_does_not():
    case = dict(id="x", kind="job", expect=dict(role="Machine Learning Engineer II"))
    assert ev.score_case(case, {"role": "Senior Staff Machine Learning Engineer II (Remote)"})["fields"]["role"]
    assert not ev.score_case(case, {"role": "Machine Learning Engineer"})["fields"]["role"]
    assert not ev.score_case(case, {"role": "Machine Learning Engineer III"})["fields"]["role"]   # II inside III? no


def test_real_only_without_real_is_refused():
    with pytest.raises(SystemExit):
        ev.main(["m", "--real-only"])
