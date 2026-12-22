"""The morning brief (marvin#306): one short start-of-day brief, built from what MARVIN already knows, no model run."""
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from unittest.mock import MagicMock

import pytest

import morning_brief as mb

NOW = datetime(2026, 10, 9, 9, 45, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def stub_remote_read(monkeypatch):
    """Stub brief_fallback.read_remote() to prevent tests from reaching real SSH calls."""
    import brief_fallback
    monkeypatch.setattr(brief_fallback, "read_remote", lambda path: None)


@pytest.fixture(autouse=True)
def stub_subprocess_run(monkeypatch):
    """Stub subprocess.run and Popen to prevent code_sync calls, but allow other subprocesses."""
    original_run = subprocess.run
    original_popen = subprocess.Popen

    def safe_run(cmd, *args, **kwargs):
        # Block code_sync calls to prevent real sync state mutations
        if isinstance(cmd, (list, tuple)) and len(cmd) > 1 and "code_sync" in str(cmd[1]):
            # Return a fake CompletedProcess
            return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")
        # Allow all other subprocess calls to run normally
        return original_run(cmd, *args, **kwargs)

    def safe_popen(*args, **kwargs):
        # Block code_sync Popen calls
        if isinstance(args[0], (list, tuple)) and len(args[0]) > 1 and "code_sync" in str(args[0][1]):
            # Return a mock Popen that does nothing
            return MagicMock()
        # Allow all other Popen calls to run normally
        return original_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", safe_run)
    monkeypatch.setattr(subprocess, "Popen", safe_popen)
    return safe_run


def _sources(**over):
    base = {
        "open_prs": lambda: [{"number": 308, "title": "MARVIN launcher", "ticket": "#302"}],
        "red_checks": lambda: [{"label": "Missed purpose", "detail": "#277 Allow read-only tools: missed"}],
        "human_tickets": lambda: [{"number": 14, "title": "Enroll in the Apple developer program"}],
        "launches": lambda: [{"kind": "ticket-planner", "cost_usd": 0.8}, {"kind": "ticket-executor", "cost_usd": 0.2},
                             {"kind": "background-analyst", "cost_usd": 0.1}],
        "merged": lambda: [{"number": 307, "title": "North stars single source"}],
        "deadlines": lambda: [{"project": "clarity-captions", "date": "2026-10-25", "hard": True}],
        "top_tickets": lambda: [{"repo": "clarity-captions", "number": 31, "title": "Live captions view", "priority": "p0"}],
        "digest_idea": lambda: "Wire the outcome check into the brief.",
        "research_idea": lambda: "A paper on cheaper planning with smaller models.",
        "late_night": lambda: "01:40",
    }
    return {**base, **over}


def test_the_brief_leads_with_what_needs_a_decision():
    text = mb.render(mb.gather(NOW, _sources()), NOW)
    assert text.index("Needs you") < text.index("Overnight") < text.index("Today")
    assert "PR #308 MARVIN launcher" in text and "#277 Allow read-only tools" in text
    assert "#14 Enroll in the Apple developer program" in text


def test_numbers_always_come_with_titles():
    text = mb.render(mb.gather(NOW, _sources()), NOW)
    assert "#31 Live captions view" in text and "#307 North stars single source" in text


def test_overnight_counts_runs_by_kind_and_cost():
    text = mb.render(mb.gather(NOW, _sources()), NOW)
    assert "3 model runs" in text and "$1.10" in text


def test_deadlines_count_down_and_hard_ones_say_so():
    text = mb.render(mb.gather(NOW, _sources()), NOW)
    assert "clarity-captions: 16 days (2026-10-25, hard deadline)" in text


def test_a_late_night_gets_a_factual_nudge_never_a_guilt_trip():
    text = mb.render(mb.gather(NOW, _sources()), NOW)
    assert "01:40" in text and "should" not in text.lower()
    quiet = mb.render(mb.gather(NOW, _sources(late_night=lambda: None)), NOW)
    assert "Balance" not in quiet


def test_a_failing_source_is_named_not_hidden():
    text = mb.render(mb.gather(NOW, _sources(open_prs=lambda: (_ for _ in ()).throw(OSError("rate limited")))), NOW)
    assert "couldn't read open PRs" in text and "Overnight" in text


def test_writing_and_reading_mark_consumption(tmp_path, monkeypatch):
    monkeypatch.setattr(mb, "BRIEFS", tmp_path)
    path = mb.write(NOW, _sources())
    assert path.name == "2026-10-09.md" and path.read_text().startswith("# Morning brief")
    assert mb.read_dates() == []
    shown = mb.show_today(NOW)
    assert "Needs you" in shown
    assert [d.date().isoformat() for d in mb.read_dates()] == ["2026-10-09"]
    assert [d.date().isoformat() for d in mb.brief_dates()] == ["2026-10-09"]


def test_the_session_report_shows_todays_brief_first_and_that_marks_it_read(tmp_path, monkeypatch, capsys):
    import session_start_report as ssr
    monkeypatch.setattr(mb, "BRIEFS", tmp_path)
    today = datetime.now(timezone.utc)
    (tmp_path / f"{today.astimezone():%Y-%m-%d}.md").write_text("# Morning brief, today\n\n## Needs you\n\n- Review PR #1 X\n")
    for name in dir(ssr):
        if name.startswith("check_") and name not in ("check_identity", "check_morning_brief"):
            monkeypatch.setattr(ssr, name, lambda *a, **k: None)
    monkeypatch.setattr(ssr, "check_identity", lambda: "MARVIN active — test")
    monkeypatch.setattr(ssr, "load_lexicon", lambda: None)
    monkeypatch.setattr(ssr, "check_handoff", lambda: None)
    monkeypatch.setattr(ssr, "process_and_check_quarantine", lambda: None)
    ssr.main()
    out = capsys.readouterr().out
    assert out.index("MARVIN active") < out.index("## Morning brief") < out.index("Session-start checklist")
    assert mb.read_dates()


def test_the_auto_merge_shadow_report_heads_needs_you_when_ready():
    from datetime import datetime, timezone
    now = datetime(2026, 10, 12, 8, tzinfo=timezone.utc)
    text = mb.render({"auto_merge": "Auto-merge shadow report ready: would have merged 4 of 6 PRs, 0 you'd have denied. Say 'switch on auto-merge' to turn it on."}, now)
    needs = text.split("## Needs you")[1].split("##")[0]
    assert needs.strip().startswith("- Auto-merge shadow report ready")
    assert "Auto-merge" not in mb.render({}, now)


def test_a_pr_whose_decisions_are_in_waits_on_marvin_not_on_gil():
    """marvin#607: #577's decisions were in, yet the wrap-up still listed it as waiting on Gil."""
    prs = lambda: [{"number": 577, "title": "Vitals design v3", "waiting_on_marvin": True, "question": True},
                   {"number": 590, "title": "Real PR titles", "waiting_on_marvin": False}]
    text = mb.render(mb.gather(NOW, _sources(open_prs=prs)), NOW)
    needs = text.split("## Needs you", 1)[1].split("##", 1)[0]
    assert "PR #590 Real PR titles" in needs and "#577" not in needs
    marvin = text.split("## Waiting on MARVIN", 1)[1].split("##", 1)[0]
    assert "PR #577 Vitals design v3" in marvin and "asked a question" in marvin


def test_open_prs_marks_waiting_from_one_graphql_read(monkeypatch):
    import owner_decisions as od
    from datetime import timedelta
    at = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    dec = {"databaseId": 1, "url": "u", "createdAt": at, "author": {"login": "G-Eskayo"},
           "body": od.HEADING + '\n\n```marvin-decisions\n{"answers": {"n": {"text": "why?"}}}\n```'}
    data = {"prs": [{"repo": "G-Eskayo/marvin", "number": 577, "title": "V", "url": "", "last_commit_at": None,
                     "comments": [dec]},
                    {"repo": "G-Eskayo/marvin", "number": 590, "title": "T", "url": "", "last_commit_at": None,
                     "comments": []}], "followups": [], "complete": True}
    monkeypatch.setattr(od, "fetch", lambda repos, run=None: data)
    got = {p["number"]: p for p in mb._open_prs()}
    assert got[577]["waiting_on_marvin"] and got[577]["question"] and not got[590]["waiting_on_marvin"]
    monkeypatch.setattr(od, "fetch", lambda repos, run=None: None)
    brief = mb.gather(NOW, {"open_prs": mb._open_prs})
    assert brief["open_prs"] is None and "open PRs" in brief["missing"][0]


def test_write_is_idempotent_against_an_existing_file(tmp_path, monkeypatch):
    """write() called twice for the same day must not overwrite a pre-existing file."""
    import machine_profile
    now = datetime(2026, 10, 22, 9, 45, tzinfo=timezone.utc)
    briefs_dir = tmp_path / "briefs"
    monkeypatch.setattr("morning_brief.BRIEFS", briefs_dir)
    monkeypatch.setattr(machine_profile, "machine_label", lambda: "mac-mini")

    # First write
    brief_path = mb.write(now, _sources())
    original_content = brief_path.read_text()

    # Second write with different sources — should not overwrite
    different_sources = _sources(open_prs=lambda: [])
    result_path = mb.write(now, different_sources)

    # Content should be unchanged
    assert brief_path.read_text() == original_content
    assert result_path == brief_path


def test_write_records_who_built_it(tmp_path, monkeypatch):
    """After write(), a .built-by sidecar exists with machine label and reason."""
    import machine_profile
    now = datetime(2026, 10, 22, 9, 45, tzinfo=timezone.utc)
    briefs_dir = tmp_path / "briefs"
    monkeypatch.setattr("morning_brief.BRIEFS", briefs_dir)
    monkeypatch.setattr(machine_profile, "machine_label", lambda: "mac-mini-1")

    # Write with a reason
    brief_path = mb.write(now, _sources(), builder_reason="fallback: covering for the laptop")

    # Check sidecar
    sidecar_path = briefs_dir / f"2026-10-22.built-by"
    assert sidecar_path.exists()
    assert sidecar_path.read_text() == "mac-mini-1: fallback: covering for the laptop\n"


def test_builder_of_reads_the_sidecar(tmp_path, monkeypatch):
    """builder_of() reads the .built-by sidecar."""
    briefs_dir = tmp_path / "briefs"
    briefs_dir.mkdir()
    monkeypatch.setattr("morning_brief.BRIEFS", briefs_dir)

    # Create a sidecar
    sidecar_path = briefs_dir / "2026-10-22.built-by"
    sidecar_path.write_text("macbook-pro-1: primary\n")

    # Read it back
    result = mb.builder_of("2026-10-22")
    assert result == "macbook-pro-1: primary"

    # Non-existent day
    assert mb.builder_of("2026-10-20") is None


def test_build_checks_fallback_gate(tmp_path, monkeypatch):
    """build() checks the fallback gate before building."""
    import brief_fallback
    import machine_profile

    briefs_dir = tmp_path / "briefs"
    monkeypatch.setattr("morning_brief.BRIEFS", briefs_dir)
    monkeypatch.setattr(machine_profile, "machine_label", lambda: "mac-mini-1")

    # Mock should_run to return False
    def mock_should_run(*args, **kwargs):
        return brief_fallback.Decision(False, "standby: primary already produced")
    monkeypatch.setattr("brief_fallback.should_run", mock_should_run)

    # Call build
    result = mb.build(NOW, _sources())

    # Brief should not have been created
    assert not (briefs_dir / "2026-10-09.md").exists()

def test_build_called_with_explicit_parameters(tmp_path, monkeypatch):
    """build() calls should_run() with usual_hour=9, usual_minute=15."""
    import brief_fallback
    import machine_profile

    briefs_dir = tmp_path / "briefs"
    monkeypatch.setattr("morning_brief.BRIEFS", briefs_dir)
    monkeypatch.setattr(machine_profile, "machine_label", lambda: "mac-mini-1")

    # Track calls to should_run
    calls = []

    def mock_should_run(*args, **kwargs):
        calls.append(kwargs)
        return brief_fallback.Decision(False, "test: skipping")
    monkeypatch.setattr("brief_fallback.should_run", mock_should_run)

    # Call build
    mb.build(NOW, _sources())

    # Verify should_run was called with the right parameters
    assert len(calls) == 1
    assert calls[0].get("usual_hour") == 9
    assert calls[0].get("usual_minute") == 15


# ── tests for split deadlines (1-13) ────────────────────────────────────────

def test_1_override_deadlines_handles_legacy_due(tmp_path, monkeypatch):
    """_override_deadlines() catalogs legacy due/dueHard entries."""
    overrides_file = tmp_path / "overrides.json"
    overrides_file.write_text(json.dumps({"marvin": {"due": "2026-10-25", "dueHard": True}, "clarity": {"due": "2026-10-15"}}))
    monkeypatch.setattr(mb, "OVERRIDES", overrides_file)

    result = mb._override_deadlines()
    assert len(result) == 2
    assert result[0]["project"] == "marvin" and result[0]["hard"] is True
    assert result[1]["project"] == "clarity" and result[1]["hard"] is False
    assert all(d.get("source") == "override" for d in result)


def test_2_override_deadlines_handles_milestones_list(tmp_path, monkeypatch):
    """_override_deadlines() catalogs new milestones list with name, date, hard."""
    overrides_file = tmp_path / "overrides.json"
    overrides_file.write_text(json.dumps({"marvin": {"milestones": [{"name": "Beta launch", "date": "2026-10-20", "hard": True}]}}))
    monkeypatch.setattr(mb, "OVERRIDES", overrides_file)

    result = mb._override_deadlines()
    assert len(result) == 1
    assert result[0]["project"] == "marvin"
    assert result[0]["milestone"] == "Beta launch"
    assert result[0]["hard"] is True
    assert result[0]["source"] == "override"


def test_3_override_deadlines_skips_malformed_entries_individually(tmp_path, monkeypatch):
    """_override_deadlines() skips structural errors (missing date keys) but includes all due entries."""
    overrides_file = tmp_path / "overrides.json"
    overrides_file.write_text(json.dumps({
        "good": {"due": "2026-10-25"},
        "also_valid": {"due": "2026-10-20", "dueHard": True},
        "good_milestone": {"milestones": [{"name": "X", "date": "2026-10-15"}]},
        "bad_milestone": {"milestones": [{"name": "Y"}]},  # missing date
        "not_dict": "string",
    }))
    monkeypatch.setattr(mb, "OVERRIDES", overrides_file)

    result = mb._override_deadlines()
    assert len(result) == 3  # good, also_valid, and good_milestone (bad_milestone skipped)
    projects = {r["project"] for r in result}
    assert projects == {"good", "also_valid", "good_milestone"}


def test_4_override_deadlines_marks_source(tmp_path, monkeypatch):
    """_override_deadlines() marks all entries with source: 'override'."""
    overrides_file = tmp_path / "overrides.json"
    overrides_file.write_text(json.dumps({"marvin": {"due": "2026-10-25"}, "clarity": {"milestones": [{"name": "M", "date": "2026-10-20"}]}}))
    monkeypatch.setattr(mb, "OVERRIDES", overrides_file)

    result = mb._override_deadlines()
    assert len(result) == 2
    assert all(d.get("source") == "override" for d in result)


def test_5_sbir_topic_deadlines_reads_the_monitor_state_it_is_given(monkeypatch):
    """_sbir_topic_deadlines() reads sbir_monitor's state (a stand-in here, never the real one on disk)."""
    import sys
    calls = []

    class MockSBIR:
        @staticmethod
        def load_state():
            calls.append(1)
            return {"t": {"matched": True, "listed": True, "record": {"code": "N481", "dates": {"opens": "2026-10-15"}}}}

    monkeypatch.setitem(sys.modules, "sbir_monitor", MockSBIR())
    assert [r["project"] for r in mb._sbir_topic_deadlines()] == ["N481"]
    assert calls == [1]


def test_5b_sbir_topic_deadlines_is_empty_when_the_monitor_cannot_be_read(monkeypatch):
    """A monitor whose state can't be read adds no rows and doesn't break the brief."""
    import sys

    class BrokenSBIR:
        @staticmethod
        def load_state():
            raise OSError("state file unreadable")

    monkeypatch.setitem(sys.modules, "sbir_monitor", BrokenSBIR())
    assert mb._sbir_topic_deadlines() == []


def test_6_sbir_topic_deadlines_filters_by_matched_and_listed(monkeypatch):
    """_sbir_topic_deadlines() filters by matched=True and listed=True."""
    state = {
        "topic1": {"matched": True, "listed": True, "record": {"code": "N481", "dates": {"opens": "2026-10-15"}}},
        # dated, so only the filter keeps them out
        "topic2": {"matched": False, "listed": True, "record": {"code": "X1", "dates": {"opens": "2026-10-16"}}},
        "topic3": {"matched": True, "listed": False, "record": {"code": "X2", "dates": {"opens": "2026-10-17"}}},
        "topic4": {"matched": True, "listed": True, "record": {"code": "N482", "dates": {"closes": "2026-10-25"}}},
    }

    class MockSBIR:
        @staticmethod
        def load_state():
            return state

    import sys
    monkeypatch.setitem(sys.modules, "sbir_monitor", MockSBIR())

    result = mb._sbir_topic_deadlines()
    assert len(result) == 2
    projects = sorted([r["project"] for r in result])
    assert projects == ["N481", "N482"]


def test_7_sbir_topic_deadlines_one_row_per_present_date(monkeypatch):
    """_sbir_topic_deadlines() generates one row per present date in the topic."""
    state = {
        "topic1": {"matched": True, "listed": True, "record": {
            "code": "N481", "dates": {"pre_release": "2026-10-10", "opens": "2026-10-15",
                                     "qa_ends": "2026-10-20", "closes": "2026-10-25"}
        }},
    }

    class MockSBIR:
        @staticmethod
        def load_state():
            return state

    import sys
    monkeypatch.setitem(sys.modules, "sbir_monitor", MockSBIR())

    result = mb._sbir_topic_deadlines()
    assert len(result) == 4
    milestones = {r["milestone"] for r in result}
    assert milestones == {"pre-release", "opens", "Q&A ends", "closes"}


def test_8_sbir_topic_deadlines_uses_milestone_label(monkeypatch):
    """_sbir_topic_deadlines() says each date as the brief does (Q&A ends, not qa_ends); an unknown key shows as is."""
    state = {
        "topic1": {"matched": True, "listed": True, "record": {
            "code": "N481", "dates": {"qa_ends": "2026-10-20", "awards": "2026-12-01"}
        }},
    }

    class MockSBIR:
        @staticmethod
        def load_state():
            return state

    import sys
    monkeypatch.setitem(sys.modules, "sbir_monitor", MockSBIR())

    result = mb._sbir_topic_deadlines()
    assert len(result) == 2
    milestones = {r["milestone"] for r in result}
    assert milestones == {"Q&A ends", "awards"}


def test_9_sbir_topic_deadlines_marks_closes_as_hard(monkeypatch):
    """_sbir_topic_deadlines() marks 'closes' label as hard deadline."""
    state = {
        "topic1": {"matched": True, "listed": True, "record": {
            "code": "N481", "dates": {"opens": "2026-10-15", "closes": "2026-10-25"}
        }},
    }

    class MockSBIR:
        @staticmethod
        def load_state():
            return state

    import sys
    monkeypatch.setitem(sys.modules, "sbir_monitor", MockSBIR())

    result = mb._sbir_topic_deadlines()
    closes_entry = next(e for e in result if e["milestone"] == "closes")
    opens_entry = next(e for e in result if e["milestone"] == "opens")
    assert closes_entry["hard"] is True and opens_entry["hard"] is False


def test_10_sbir_topic_deadlines_marks_source(monkeypatch):
    """_sbir_topic_deadlines() marks all entries with source: 'sbir'."""
    state = {
        "topic1": {"matched": True, "listed": True, "record": {
            "code": "N481", "dates": {"opens": "2026-10-15"}
        }},
    }

    class MockSBIR:
        @staticmethod
        def load_state():
            return state

    import sys
    monkeypatch.setitem(sys.modules, "sbir_monitor", MockSBIR())

    result = mb._sbir_topic_deadlines()
    assert len(result) >= 1
    assert all(d.get("source") == "sbir" for d in result)


def test_11_deadlines_merges_both_sources(monkeypatch):
    """_deadlines() merges override and SBIR sources."""
    def mock_override():
        return [{"project": "marvin", "date": "2026-10-25", "hard": False, "source": "override"}]
    def mock_sbir():
        return [{"project": "N481", "date": "2026-10-20", "hard": False, "milestone": "opens", "source": "sbir"}]

    monkeypatch.setattr(mb, "_override_deadlines", mock_override)
    monkeypatch.setattr(mb, "_sbir_topic_deadlines", mock_sbir)

    result = mb._deadlines(NOW)
    assert len(result) == 2
    sources = {r.get("source") for r in result}
    assert sources == {"override", "sbir"}


def test_12_deadlines_applies_horizon_filter(monkeypatch):
    """_deadlines() filters by DEADLINE_HORIZON_DAYS (0-45 days from now)."""
    def mock_override():
        return [
            {"project": "today", "date": "2026-10-09", "hard": False, "source": "override"},  # 0 days, in range
            {"project": "close", "date": "2026-10-10", "hard": False, "source": "override"},  # 1 day, in range
            {"project": "far", "date": "2026-11-25", "hard": False, "source": "override"},  # 47 days, too far
            {"project": "past", "date": "2026-10-08", "hard": False, "source": "override"},  # 1 day ago, not in range
        ]
    def mock_sbir():
        return []

    monkeypatch.setattr(mb, "_override_deadlines", mock_override)
    monkeypatch.setattr(mb, "_sbir_topic_deadlines", mock_sbir)

    result = mb._deadlines(NOW)
    assert len(result) == 2  # today and close, not far or past


def test_13_render_shows_milestone_names():
    """render() shows f'{project} — {milestone}' when milestone is present."""
    text = mb.render(mb.gather(NOW, _sources(deadlines=lambda: [
        {"project": "marvin", "date": "2026-10-25", "hard": False},
        {"project": "N481", "date": "2026-10-20", "hard": False, "milestone": "opens"},
    ])), NOW)
    assert "marvin: 16 days" in text  # no milestone for first
    assert "N481 — opens: 11 days" in text  # milestone for second


# ── regression tests for code-review must-fix defects ──────────────────────────

def test_23_override_deadlines_handles_corrupt_file(tmp_path, monkeypatch):
    """_override_deadlines() degrades to [] when OVERRIDES file is unreadable or malformed JSON."""
    overrides_file = tmp_path / "overrides.json"
    overrides_file.write_text("{ invalid json")
    monkeypatch.setattr(mb, "OVERRIDES", overrides_file)

    result = mb._override_deadlines()
    assert result == []


def test_24_override_deadlines_skips_malformed_due_date(tmp_path, monkeypatch):
    """_override_deadlines() skips entries with unparseable due dates."""
    overrides_file = tmp_path / "overrides.json"
    overrides_file.write_text(json.dumps({
        "good": {"due": "2026-10-25"},
        "bad_date": {"due": "not-a-date"},
        "also_good": {"due": "2026-10-20"},
    }))
    monkeypatch.setattr(mb, "OVERRIDES", overrides_file)

    result = mb._override_deadlines()
    assert len(result) == 2
    projects = {r["project"] for r in result}
    assert projects == {"good", "also_good"}


def test_25_override_deadlines_skips_malformed_milestone_date(tmp_path, monkeypatch):
    """_override_deadlines() skips milestone entries with unparseable dates."""
    overrides_file = tmp_path / "overrides.json"
    overrides_file.write_text(json.dumps({
        "marvin": {
            "milestones": [
                {"name": "Good", "date": "2026-10-20"},
                {"name": "Bad", "date": "invalid"},
                {"name": "Also good", "date": "2026-10-25"},
            ]
        }
    }))
    monkeypatch.setattr(mb, "OVERRIDES", overrides_file)

    result = mb._override_deadlines()
    assert len(result) == 2
    names = {r.get("milestone") for r in result}
    assert names == {"Good", "Also good"}


def test_26_sbir_topic_deadlines_handles_none_record(monkeypatch):
    """_sbir_topic_deadlines() handles None record gracefully."""
    state = {
        "topic1": {"matched": True, "listed": True, "record": None},  # record is null
    }

    class MockSBIR:
        @staticmethod
        def load_state():
            return state

    import sys
    monkeypatch.setitem(sys.modules, "sbir_monitor", MockSBIR())

    result = mb._sbir_topic_deadlines()
    assert result == []


def test_27_sbir_topic_deadlines_handles_none_dates(monkeypatch):
    """_sbir_topic_deadlines() handles None dates gracefully."""
    state = {
        "topic1": {"matched": True, "listed": True, "record": {"code": "N481", "dates": None}},
    }

    class MockSBIR:
        @staticmethod
        def load_state():
            return state

    import sys
    monkeypatch.setitem(sys.modules, "sbir_monitor", MockSBIR())

    result = mb._sbir_topic_deadlines()
    assert result == []


def test_28_sbir_topic_deadlines_skips_malformed_dates(monkeypatch):
    """_sbir_topic_deadlines() skips entries with unparseable dates."""
    state = {
        "topic1": {"matched": True, "listed": True, "record": {
            "code": "N481", "dates": {
                "opens": "2026-10-15",
                "closes": "not-a-date",
            }
        }},
    }

    class MockSBIR:
        @staticmethod
        def load_state():
            return state

    import sys
    monkeypatch.setitem(sys.modules, "sbir_monitor", MockSBIR())

    result = mb._sbir_topic_deadlines()
    assert len(result) == 1
    assert result[0]["milestone"] == "opens"


def test_29_sbir_topic_deadlines_handles_non_dict_record(monkeypatch):
    """_sbir_topic_deadlines() skips entries where record is not a dict."""
    state = {
        "topic1": {"matched": True, "listed": True, "record": "not-a-dict"},
        "topic2": {"matched": True, "listed": True, "record": {"code": "N482", "dates": {"opens": "2026-10-15"}}},
    }

    class MockSBIR:
        @staticmethod
        def load_state():
            return state

    import sys
    monkeypatch.setitem(sys.modules, "sbir_monitor", MockSBIR())

    result = mb._sbir_topic_deadlines()
    assert len(result) == 1
    assert result[0]["project"] == "N482"


def test_30_sbir_topic_deadlines_handles_non_dict_dates(monkeypatch):
    """_sbir_topic_deadlines() skips entries where dates is not a dict."""
    state = {
        "topic1": {"matched": True, "listed": True, "record": {"code": "N481", "dates": "not-a-dict"}},
        "topic2": {"matched": True, "listed": True, "record": {"code": "N482", "dates": {"opens": "2026-10-15"}}},
    }

    class MockSBIR:
        @staticmethod
        def load_state():
            return state

    import sys
    monkeypatch.setitem(sys.modules, "sbir_monitor", MockSBIR())

    result = mb._sbir_topic_deadlines()
    assert len(result) == 1
    assert result[0]["project"] == "N482"


def test_31_sources_fail_independently(monkeypatch):
    """_deadlines() merges both sources and each can fail independently."""
    def mock_override_fails():
        raise OSError("File not found")

    def mock_sbir():
        return [{"project": "N481", "date": "2026-10-20", "hard": False, "milestone": "opens", "source": "sbir"}]

    monkeypatch.setattr(mb, "_override_deadlines", mock_override_fails)
    monkeypatch.setattr(mb, "_sbir_topic_deadlines", mock_sbir)

    result = mb._deadlines(NOW)
    assert len(result) == 1
    assert result[0]["source"] == "sbir"


def test_calendar_events_returns_list_of_dicts(monkeypatch):
    """_calendar_events returns a list, capped at 10."""
    def mock_run(*args, **kwargs):
        import subprocess
        return subprocess.CompletedProcess(args, 0, "Team meeting, Lunch", "")
    monkeypatch.setattr("subprocess.run", mock_run)
    result = mb._calendar_events(NOW)
    assert isinstance(result, list)
    assert all(isinstance(e, dict) for e in result)
    assert len(result) <= 10


def test_reminders_returns_list_of_dicts(monkeypatch):
    """_reminders returns a list, capped at 10."""
    def mock_run(*args, **kwargs):
        import subprocess
        return subprocess.CompletedProcess(args, 0, "Call mom, Groceries", "")
    monkeypatch.setattr("subprocess.run", mock_run)
    result = mb._reminders(NOW)
    assert isinstance(result, list)
    assert all(isinstance(r, dict) for r in result)
    assert len(result) <= 10


def test_weather_returns_dict_with_summary(monkeypatch):
    """_weather returns a dict with a summary."""
    def mock_get(url, *args, **kwargs):
        class MockResponse:
            status_code = 200
            def json(self):
                if "points" in url:
                    return {"properties": {"forecast": "https://api.weather.gov/forecast/test"}}
                return {"properties": {"periods": [{"shortForecast": "Sunny", "temperature": 72}]}}
        return MockResponse()
    monkeypatch.setattr("requests.get", mock_get)
    result = mb._weather(NOW)
    assert isinstance(result, dict)
    assert "summary" in result


def test_your_day_section_in_render():
    """The rendered brief includes a 'Your day' section with calendar/reminders/weather."""
    events = [{"title": "Team meeting at 10am"}, {"title": "Lunch at 12pm"}]
    reminders = [{"title": "Call mom"}]
    text = mb.render(mb.gather(NOW, _sources(calendar_events=lambda: events, reminders=lambda: reminders,
                                               weather=lambda: {"summary": "Sunny, 72°"})), NOW)
    assert "## Your day" in text
    assert "Team meeting at 10am" in text
    assert "Call mom" in text
    assert "Sunny, 72°" in text


def test_your_day_caps_events_and_reminders():
    """'Your day' caps displayed events/reminders and shows a '+N more' line."""
    events = [{"title": f"Event {i}"} for i in range(10)]
    reminders = [{"title": f"Reminder {i}"} for i in range(10)]
    text = mb.render(mb.gather(NOW, _sources(calendar_events=lambda: events, reminders=lambda: reminders)), NOW)
    assert "+5 more events" in text
    assert "+5 more reminders" in text
    shown = [f"Event {i}" for i in range(10) if f"- Event {i}\n" in text]
    assert shown == [f"Event {i}" for i in range(5)]
    assert [i for i in range(10) if f"Reminder: Reminder {i}\n" in text] == list(range(5))


def test_your_day_quiet_fallback():
    """'Your day' shows a quiet fallback when nothing is present."""
    text = mb.render(mb.gather(NOW, _sources(calendar_events=lambda: [], reminders=lambda: [],
                                               weather=lambda: None)), NOW)
    assert "No events, reminders, or weather alerts." in text


def test_render_spoken_strips_markdown():
    """render_spoken produces plain text, no markdown."""
    brief = {
        "open_prs": [{"title": "**PR** #1 _Title_ with [link](http://example.com)"}],
    }
    text = mb.render_spoken(brief, NOW)
    # Should have stripped markdown and URL
    assert "**" not in text
    assert "[link]" not in text
    assert "http" not in text
    # But should retain the core text
    assert "PR" in text and "Title" in text


def test_render_spoken_caps_at_5_lines():
    """render_spoken output is at most 5 lines."""
    brief = {
        "open_prs": [{"title": f"PR {i}"} for i in range(10)],
        "launches": [{"title": f"Launch {i}"} for i in range(10)],
        "merged": [{"title": f"Merged {i}"} for i in range(10)],
        "reminders": [{"title": f"Reminder {i}"} for i in range(10)],
        "deadlines": [{"title": f"Deadline {i}"} for i in range(10)],
        "top_tickets": [{"title": f"Ticket {i}"} for i in range(10)]
    }
    text = mb.render_spoken(brief, NOW)
    lines = text.split("\n")
    assert len(lines) <= 5, f"Expected at most 5 lines, got {len(lines)}: {lines}"


def test_write_persists_json_sidecar(tmp_path, monkeypatch):
    """write() creates a .json sidecar with the brief data."""
    import machine_profile
    now = datetime(2026, 10, 22, 9, 45, tzinfo=timezone.utc)
    briefs_dir = tmp_path / "briefs"
    monkeypatch.setattr("morning_brief.BRIEFS", briefs_dir)
    monkeypatch.setattr(machine_profile, "machine_label", lambda: "mac-mini-1")

    mb.write(now, _sources())

    json_sidecar = briefs_dir / "2026-10-22.json"
    assert json_sidecar.exists()
    data = json.loads(json_sidecar.read_text())
    assert "open_prs" in data
    assert "deadlines" in data


def test_speak_today_reads_json_sidecar(tmp_path, monkeypatch):
    """speak_today() reads the .json sidecar and renders it as spoken text."""
    import machine_profile
    now = datetime(2026, 10, 22, 9, 45, tzinfo=timezone.utc)
    briefs_dir = tmp_path / "briefs"
    monkeypatch.setattr("morning_brief.BRIEFS", briefs_dir)
    monkeypatch.setattr(machine_profile, "machine_label", lambda: "mac-mini-1")

    # Create a brief first
    mb.write(now, _sources())

    # Now read it back via speak_today
    result = mb.speak_today(now)
    assert result is not None
    assert isinstance(result, str)
    assert len(result) > 0


def test_speak_today_returns_none_when_missing(tmp_path, monkeypatch):
    """speak_today() returns None if the JSON sidecar doesn't exist."""
    briefs_dir = tmp_path / "briefs"
    briefs_dir.mkdir()
    monkeypatch.setattr("morning_brief.BRIEFS", briefs_dir)

    result = mb.speak_today(datetime(2026, 10, 22, 9, 45, tzinfo=timezone.utc))
    assert result is None


def test_speak_cli_reads_todays_brief_from_the_sandbox(tmp_path, monkeypatch, capsys):
    """`morning_brief.py speak` prints today's spoken brief from BRIEFS (never the real ~/.claude/briefs)."""
    import machine_profile
    now = datetime(2026, 10, 22, 9, 45, tzinfo=timezone.utc)
    monkeypatch.setattr(mb, "BRIEFS", tmp_path / "briefs")
    monkeypatch.setattr(machine_profile, "machine_label", lambda: "mac-mini-1")
    mb.write(now, _sources(weather=lambda: {"summary": "Snow showers, 18°"}))
    assert mb.main(["speak"], now=now) == 0
    out = capsys.readouterr().out
    assert "Snow showers" in out
    assert "No brief" not in out


def test_speak_cli_says_no_brief_when_today_has_none(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mb, "BRIEFS", tmp_path / "briefs")
    assert mb.main(["speak"], now=datetime(2026, 10, 22, 9, 45, tzinfo=timezone.utc)) == 0
    assert capsys.readouterr().out.strip() == "No brief for today yet."


def test_cli_refuses_an_unknown_command(capsys):
    assert mb.main(["speek"]) == 2
    assert "usage" in capsys.readouterr().err


def test_calendar_events_with_commas_in_title(monkeypatch):
    """Calendar events with commas in titles are not split incorrectly."""
    # Mock osascript to return ASCII 30 separated list with commas in titles
    def mock_run(*args, **kwargs):
        import subprocess
        # Event "Lunch, Sam" followed by "Coffee"
        output = "Lunch, Sam\x1eCoffee"
        return subprocess.CompletedProcess(args, 0, output, "")
    monkeypatch.setattr("subprocess.run", mock_run)
    result = mb._calendar_events(NOW)
    assert len(result) == 2
    assert result[0]["title"] == "Lunch, Sam"
    assert result[1]["title"] == "Coffee"


def test_reminders_with_commas_in_title(monkeypatch):
    """Reminders with commas in titles are not split incorrectly."""
    # Mock osascript to return ASCII 30 separated list with commas in titles
    def mock_run(*args, **kwargs):
        import subprocess
        # Reminder "Call, then email" followed by "Groceries"
        output = "Call, then email\x1eGroceries"
        return subprocess.CompletedProcess(args, 0, output, "")
    monkeypatch.setattr("subprocess.run", mock_run)
    result = mb._reminders(NOW)
    assert len(result) == 2
    assert result[0]["title"] == "Call, then email"
    assert result[1]["title"] == "Groceries"


def test_render_spoken_includes_weather():
    """render_spoken includes weather as the first item if available."""
    brief = {
        "weather": {"summary": "Sunny, 72°"},
        "open_prs": [{"title": "PR #1"}],
    }
    text = mb.render_spoken(brief, NOW)
    lines = text.split("\n")
    assert lines[0] == "Sunny, 72°"


def test_render_spoken_handles_items_without_title():
    """render_spoken skips items that have no title/summary field."""
    brief = {
        "deadlines": [{"project": "X", "date": "2026-10-25"}],  # no title
        "open_prs": [{"title": "PR #1"}],
    }
    text = mb.render_spoken(brief, NOW)
    # Should not have dict repr, should have PR (# is stripped by markdown removal)
    assert "{'project'" not in text
    assert "PR" in text and "1" in text


def test_render_spoken_does_not_duplicate_weather(monkeypatch):
    """render_spoken includes weather once, at the start."""
    def mock_weather(*args, **kwargs):
        return {"summary": "Rainy, 45°"}
    brief = {
        "weather": {"summary": "Rainy, 45°"},
        "open_prs": [{"title": "PR work"}],
        "launches": [{"title": "Launch"}],
        "merged": [{"title": "Merged PR"}],
        "reminders": [{"title": "Reminder"}],
        "deadlines": [{"project": "Project"}],
    }
    text = mb.render_spoken(brief, NOW)
    lines = text.split("\n")
    # Weather should appear exactly once
    weather_count = sum(1 for line in lines if "Rainy" in line)
    assert weather_count == 1
    assert lines[0] == "Rainy, 45°"


def test_cleanup_old_json_sidecars(tmp_path, monkeypatch):
    """cleanup_old_json_sidecars removes JSON files older than the threshold."""
    briefs_dir = tmp_path / "briefs"
    briefs_dir.mkdir()
    monkeypatch.setattr("morning_brief.BRIEFS", briefs_dir)

    # Use a fixed "now" to avoid test failures over time
    cutoff_now = datetime(2026, 12, 3, tzinfo=timezone.utc)

    # Create JSON files with different dates
    old_date = "2026-09-01"  # 60+ days before 2026-12-03
    recent_date = "2026-11-30"  # ~3 days before 2026-12-03
    (briefs_dir / f"{old_date}.json").write_text('{"data": "old"}')
    (briefs_dir / f"{recent_date}.json").write_text('{"data": "recent"}')

    # Run cleanup with 30 day threshold, passing fixed now
    mb.cleanup_old_json_sidecars(days_to_keep=30, now=cutoff_now)

    # Old file should be gone, recent should remain
    assert not (briefs_dir / f"{old_date}.json").exists()
    assert (briefs_dir / f"{recent_date}.json").exists()


def test_cleanup_called_from_write(tmp_path, monkeypatch):
    """write() calls cleanup_old_json_sidecars to prevent unbounded growth."""
    import machine_profile
    briefs_dir = tmp_path / "briefs"
    monkeypatch.setattr("morning_brief.BRIEFS", briefs_dir)
    monkeypatch.setattr(machine_profile, "machine_label", lambda: "mac-mini-1")

    cleanup_called = []
    original_cleanup = mb.cleanup_old_json_sidecars
    def mock_cleanup(*args, **kwargs):
        cleanup_called.append((args, kwargs))
        return original_cleanup(*args, **kwargs)
    monkeypatch.setattr("morning_brief.cleanup_old_json_sidecars", mock_cleanup)

    now = datetime(2026, 10, 22, 9, 45, tzinfo=timezone.utc)
    mb.write(now, _sources())

    # Verify cleanup was called
    assert len(cleanup_called) > 0
    # Verify it was called with days_to_keep=30 and the now parameter
    assert cleanup_called[0][1].get("days_to_keep") == 30
    assert cleanup_called[0][1].get("now") == now


def _capture_osascript(monkeypatch, stdout="", returncode=0, stderr=""):
    calls = []
    def fake_run(cmd, *args, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)
    monkeypatch.setattr("subprocess.run", fake_run)
    return calls


def test_calendar_asks_eventkit_for_the_day_so_recurring_events_count(monkeypatch):
    """Calendar's AppleScript `whose start date` only sees a series' first date, so today's standup was missed.
    EventKit's date-range predicate expands recurrences; the brief must use it."""
    calls = _capture_osascript(monkeypatch, stdout="Standup")
    assert mb._calendar_events(NOW) == [{"title": "Standup"}]
    cmd = calls[0]
    assert cmd[:3] == ["osascript", "-l", "JavaScript"]
    script = cmd[-1]
    assert "predicateForEventsWithStartDateEndDateCalendars" in script
    assert "eventsMatchingPredicate" in script
    assert "whose" not in script


def test_calendar_never_prompts_for_access_and_reports_a_missing_grant(monkeypatch):
    """A headless Mac can't answer a permission prompt: check the status and fail with a named reason."""
    calls = _capture_osascript(monkeypatch)
    mb._calendar_events(NOW)
    script = calls[0][-1]
    assert "authorizationStatusForEntityType" in script
    assert "requestAccess" not in script and "requestFullAccess" not in script


@pytest.fixture
def denver(monkeypatch):
    import time
    monkeypatch.setenv("TZ", "America/Denver")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _window(script):
    import re
    return [int(x) for x in re.findall(r"dateWithTimeIntervalSince1970\((\d+)\)", script)]


def test_calendar_window_is_local_midnight_to_midnight(monkeypatch, denver):
    calls = _capture_osascript(monkeypatch)
    # 05:30 UTC on Oct 10 is still Oct 9 in Denver (UTC-6)
    mb._calendar_events(datetime(2026, 10, 10, 5, 30, tzinfo=timezone.utc))
    start, end = _window(calls[0][-1])
    assert datetime.fromtimestamp(start, timezone.utc) == datetime(2026, 10, 9, 6, 0, tzinfo=timezone.utc)
    assert end - start == 24 * 3600


def test_calendar_window_follows_a_dst_day(monkeypatch, denver):
    """2026-03-08 in Denver is 23 hours long; a fixed +24h window would take in 1am of the next day."""
    calls = _capture_osascript(monkeypatch)
    mb._calendar_events(datetime(2026, 3, 8, 18, 0, tzinfo=timezone.utc))
    start, end = _window(calls[0][-1])
    assert end - start == 23 * 3600


@pytest.mark.parametrize("fn", ["_calendar_events", "_reminders"])
def test_osascript_failure_names_the_reason(monkeypatch, fn):
    _capture_osascript(monkeypatch, returncode=1, stderr="  Calendar access not granted  ")
    with pytest.raises(OSError, match="^Calendar access not granted$"):
        getattr(mb, fn)(NOW)


@pytest.mark.parametrize("fn", ["_calendar_events", "_reminders"])
def test_osascript_failure_without_stderr_still_says_so(monkeypatch, fn):
    _capture_osascript(monkeypatch, returncode=1, stderr="")
    with pytest.raises(OSError, match="^osascript failed$"):
        getattr(mb, fn)(NOW)


@pytest.mark.parametrize("fn", ["_calendar_events", "_reminders"])
def test_osascript_failure_reason_is_cut_to_200_chars(monkeypatch, fn):
    _capture_osascript(monkeypatch, returncode=1, stderr="x" * 500)
    with pytest.raises(OSError) as err:
        getattr(mb, fn)(NOW)
    assert str(err.value) == "x" * 200


def test_reminders_filters_by_due_date_inside_reminders_not_per_item(monkeypatch):
    """One `whose` call per list with the due-date range in it; no per-reminder Apple Events (the 10s timeout)."""
    calls = _capture_osascript(monkeypatch)
    mb._reminders(NOW)
    script = calls[0][-1]
    assert "set time of today_date to 0" in script
    assert "whose completed is false and due date ≥ today_date and due date < tomorrow_date" in script
    assert "name of every reminder of l whose" in script
    assert "repeat with rem" not in script
    assert "due date of rem" not in script


# Tests 1-20: new helper functions for research digest parsing
def test_is_mini_returns_false_on_exception(monkeypatch):
    """_is_mini() catches exceptions and returns False."""
    import machine_profile
    monkeypatch.setattr(machine_profile, "registry_id", lambda: (_ for _ in ()).throw(RuntimeError("test")))
    result = mb._is_mini()
    assert result is False


def test_read_text_returns_content_on_success(tmp_path):
    """_read_text() returns file content when file exists and is readable."""
    test_file = tmp_path / "test.md"
    test_file.write_text("test content")
    assert mb._read_text(test_file) == "test content"


def test_read_text_returns_none_on_missing(tmp_path):
    """_read_text() returns None when file is missing."""
    missing_file = tmp_path / "missing.md"
    assert mb._read_text(missing_file) is None


def test_read_text_returns_none_on_oserror(tmp_path, monkeypatch):
    """_read_text() returns None on OSError."""
    test_file = tmp_path / "test.md"
    test_file.write_text("content")
    monkeypatch.setattr("pathlib.Path.read_text", lambda self, *a, **k: (_ for _ in ()).throw(OSError("mock")))
    assert mb._read_text(test_file) is None


def test_read_text_returns_none_on_unicode_error(tmp_path, monkeypatch):
    """_read_text() returns None on UnicodeDecodeError."""
    test_file = tmp_path / "test.md"
    test_file.write_bytes(b"\xff\xfe invalid")
    monkeypatch.setattr("pathlib.Path.read_text", lambda self, *a, **k: (_ for _ in ()).throw(UnicodeDecodeError("utf-8", b"", 0, 1, "invalid")))
    assert mb._read_text(test_file) is None


def test_digest_texts_returns_local_merged_file(tmp_path, monkeypatch):
    """_digest_texts() appends local {day}-merged.md if it exists."""
    monkeypatch.setattr(mb, "_is_mini", lambda: True)
    merged_file = tmp_path / "2026-10-09-merged.md"
    merged_file.write_text("merged content")
    result = mb._digest_texts(tmp_path, "2026-10-09")
    assert result == ["merged content"]


def test_digest_texts_returns_local_file(tmp_path, monkeypatch):
    """_digest_texts() appends local {day}.md if it exists."""
    monkeypatch.setattr(mb, "_is_mini", lambda: True)
    local_file = tmp_path / "2026-10-09.md"
    local_file.write_text("local content")
    result = mb._digest_texts(tmp_path, "2026-10-09")
    assert result == ["local content"]


def test_digest_texts_skips_empty_files(tmp_path, monkeypatch):
    """_digest_texts() skips files that are empty or whitespace-only."""
    monkeypatch.setattr(mb, "_is_mini", lambda: True)
    merged_file = tmp_path / "2026-10-09-merged.md"
    merged_file.write_text("   \n  ")
    local_file = tmp_path / "2026-10-09.md"
    local_file.write_text("content")
    result = mb._digest_texts(tmp_path, "2026-10-09")
    assert result == ["content"]


def test_first_item_extracts_bullet_item():
    """_first_item() extracts text from a bullet-prefixed item."""
    para = "- This is a bullet item."
    assert mb._first_item(para) == "This is a bullet item."


def test_first_item_extracts_numbered_item():
    """_first_item() extracts text from a numbered item."""
    para = "1. First item in a list."
    assert mb._first_item(para) == "First item in a list."


def test_first_item_handles_bold_title():
    """_first_item() removes bold wrapper from titles."""
    para = "- **Bold Title**: the rest of the text."
    assert mb._first_item(para) == "Bold Title: the rest of the text."


def test_first_item_rejects_non_items():
    """_first_item() returns None for paragraphs that don't look like items."""
    assert mb._first_item("Just plain text.") is None
    assert mb._first_item("   ") is None
    assert mb._first_item("") is None


def test_research_item_finds_item_in_directly_relevant_section():
    """_research_item() finds items in the Directly Relevant section."""
    text = """## Directly Relevant

- First relevant item is here.
- Second one too.

## Lateral Finds

- Some lateral find."""
    result = mb._research_item(text)
    assert result == "First relevant item is here."


def test_research_item_prioritizes_sections_in_order():
    """_research_item() checks sections in order: Directly Relevant, Lateral Finds, Tools & Repos."""
    text = """## Lateral Finds

- Lateral item

## Directly Relevant

- Relevant item"""
    result = mb._research_item(text)
    assert result == "Relevant item"


def test_research_item_skips_non_item_paragraphs():
    """_research_item() skips paragraphs that don't look like items."""
    text = """## Directly Relevant

Just some prose that is not an item.

- **This is**: an actual item in the section."""
    result = mb._research_item(text)
    assert result == "This is: an actual item in the section."


def test_research_item_returns_none_when_no_items_found():
    """_research_item() returns None when no sections or items are found."""
    text = """## Some Other Section

- An item that doesn't match."""
    assert mb._research_item(text) is None


def test_research_idea_uses_digest_texts(tmp_path, monkeypatch):
    """_research_idea() calls _digest_texts() and finds the first research item."""
    monkeypatch.setattr(mb, "_digest_texts", lambda dirpath, day: [
        "## Directly Relevant\n\n- First research item.",
        "## Directly Relevant\n\n- Second research item."
    ])
    result = mb._research_idea(NOW)
    assert result == "First research item."


def test_digest_texts_skips_quarantined_content(tmp_path, monkeypatch):
    """_digest_texts() skips any text containing the _QUARANTINE_MARKER."""
    monkeypatch.setattr(mb, "_is_mini", lambda: True)
    merged_file = tmp_path / "2026-10-09-merged.md"
    merged_file.write_text(f"## Content\n\n{mb._QUARANTINE_MARKER}\n\nQuarantined material.")
    local_file = tmp_path / "2026-10-09.md"
    local_file.write_text("## Usable\n\nLocal content.")
    result = mb._digest_texts(tmp_path, "2026-10-09")
    assert result == ["## Usable\n\nLocal content."]
    assert mb._QUARANTINE_MARKER not in "\n".join(result)


def test_research_idea_returns_none_when_all_content_quarantined(tmp_path, monkeypatch):
    """_research_idea() returns None when all available digest texts contain the quarantine marker."""
    monkeypatch.setattr(mb, "_is_mini", lambda: True)
    monkeypatch.setattr(mb, "CLAUDE", tmp_path)

    # Create a research digest with only quarantined content
    research_digest_dir = tmp_path / "research-digest"
    research_digest_dir.mkdir()
    quarantined_file = research_digest_dir / "2026-10-09.md"
    quarantined_file.write_text(f"## Directly Relevant\n\n{mb._QUARANTINE_MARKER}\n\n- Quarantined item.")

    result = mb._research_idea(NOW)
    assert result is None


# Tests for _push_claude() and sync integration
def test_push_claude_calls_code_sync_with_correct_args(monkeypatch):
    """_push_claude() calls code_sync.py push with ~/.claude path."""
    calls = []

    def mock_run(cmd, **kwargs):
        calls.append(cmd)

    mb._push_claude(run=mock_run)
    assert len(calls) == 1
    assert "code_sync.py" in calls[0][1]
    assert "push" == calls[0][2]
    assert str(mb.CLAUDE) == calls[0][3]


def test_push_claude_swallows_timeout_exception(monkeypatch):
    """_push_claude() catches and swallows subprocess.TimeoutExpired exceptions."""
    def mock_run_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=["python", "code_sync.py"], timeout=60)

    # Should not raise
    mb._push_claude(run=mock_run_timeout)


def test_push_claude_swallows_all_exceptions(monkeypatch):
    """_push_claude() catches and swallows all exceptions."""
    def mock_run_error(*args, **kwargs):
        raise ValueError("mock error")

    # Should not raise
    mb._push_claude(run=mock_run_error)


def test_show_today_only_writes_read_sidecar_on_first_call(tmp_path, monkeypatch):
    """show_today() only writes .read sidecar if it doesn't already exist."""
    monkeypatch.setattr(mb, "BRIEFS", tmp_path)
    mock_calls = []

    def mock_run(cmd, **kwargs):
        mock_calls.append(cmd)

    # Create a brief
    brief_path = tmp_path / "2026-10-09.md"
    brief_path.write_text("# Morning brief\n")

    # First call: should write .read and call _push_claude
    result1 = mb.show_today(NOW, run=mock_run)
    assert result1 is not None
    assert (tmp_path / "2026-10-09.read").exists()
    assert len(mock_calls) == 1

    # Second call: .read already exists, should not write or push again
    mock_calls.clear()
    result2 = mb.show_today(NOW, run=mock_run)
    assert result2 is not None
    assert len(mock_calls) == 0  # _push_claude not called


def test_show_today_read_sidecar_contains_iso_timestamp(tmp_path, monkeypatch):
    """show_today() writes .read sidecar with ISO format timestamp."""
    monkeypatch.setattr(mb, "BRIEFS", tmp_path)

    # Create a brief
    brief_path = tmp_path / "2026-10-09.md"
    brief_path.write_text("# Morning brief\n")

    # Call show_today with specific time
    mb.show_today(NOW)

    # Check sidecar content
    read_sidecar = tmp_path / "2026-10-09.read"
    assert read_sidecar.exists()
    assert read_sidecar.read_text() == NOW.isoformat()


def test_build_calls_push_claude_only_on_new_brief_creation(tmp_path, monkeypatch):
    """build() calls _push_claude() only when creating a new brief."""
    import brief_fallback

    briefs_dir = tmp_path / "briefs"
    monkeypatch.setattr(mb, "BRIEFS", briefs_dir)
    mock_calls = []

    def mock_run(cmd, **kwargs):
        mock_calls.append(cmd)

    def mock_should_run(*args, **kwargs):
        return brief_fallback.Decision(True, "test: running")

    monkeypatch.setattr("brief_fallback.should_run", mock_should_run)

    # First build: creates brief, should call _push_claude
    mb.build(NOW, _sources(), run=mock_run)
    assert (briefs_dir / "2026-10-09.md").exists()
    assert len(mock_calls) == 1

    # Second build: brief already exists, should not call _push_claude
    mock_calls.clear()
    mb.build(NOW, _sources(), run=mock_run)
    assert len(mock_calls) == 0


def test_render_spoken_reads_a_summary_section_and_skips_odd_shapes():
    """A section that is one dict speaks its summary; a stray string or number never crashes the spoken brief."""
    brief = {"open_prs": "not-a-list", "red_checks": 3, "human_tickets": {"summary": "**Renew** the domain"}}
    assert mb.render_spoken(brief, NOW) == "Renew the domain"


def test_running_the_module_passes_its_own_arguments_to_main(tmp_path):
    """`python morning_brief.py speak` reaches main(["speak"]). HOME is a sandbox, so it reads no real brief."""
    import os
    import sys
    from pathlib import Path
    lib = Path(mb.__file__).parent
    env = {k: v for k, v in os.environ.items() if not k.startswith("MARVIN")} | {"HOME": str(tmp_path)}
    out = subprocess.run([sys.executable, str(lib / "morning_brief.py"), "speak"], cwd=tmp_path, env=env,
                         capture_output=True, text=True, timeout=60)
    assert (out.returncode, out.stdout.strip()) == (0, "No brief for today yet.")


def test_sbir_rows_come_from_the_engines_own_monitor_reading_its_state_under_home(tmp_path, monkeypatch):
    """The real import path, sandboxed: the brief loads skills/research-colony/scripts/sbir_monitor.py beside this
    engine (never a stray module of the same name earlier on sys.path), and that monitor reads its state under
    $HOME, here a temp dir with one matched topic."""
    import sys
    home = tmp_path / "home"
    state = home / ".agents" / "var" / "sbir"
    state.mkdir(parents=True)
    (state / "topics.json").write_text(json.dumps(
        {"t1": {"matched": True, "listed": True, "record": {"code": "AF261", "dates": {"closes": "2026-12-20"}}}}))
    stray = tmp_path / "stray"
    stray.mkdir()
    (stray / "sbir_monitor.py").write_text("def load_state():\n    return {}\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delitem(sys.modules, "sbir_monitor", raising=False)
    monkeypatch.setattr(sys, "path", [str(stray)] + [p for p in sys.path if "research-colony" not in p])
    rows = mb._sbir_topic_deadlines()
    assert [(r["project"], r["milestone"], r["hard"]) for r in rows] == [("AF261", "closes", True)]
    engine = Path(mb.__file__).resolve().parents[1]
    assert Path(sys.modules["sbir_monitor"].__file__).resolve() == engine / "skills" / "research-colony" / "scripts" / "sbir_monitor.py"
