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
