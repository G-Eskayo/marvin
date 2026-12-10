"""Tests for improvement_sweep.py's queue-writer dedup. Run via:
    ~/.agents/venv/bin/python -m pytest skills/improve/scripts/tests/test_improvement_sweep.py -v
"""
from __future__ import annotations
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import improvement_sweep as isw  # noqa: E402


def _issue(kind: str, msg: str, filepath: str) -> dict:
    return {
        "metadata": {"category": "anti-pattern"},
        "document": f"[{kind}] {msg} (file: {filepath})",
    }


def test_append_to_queue_skips_a_block_identical_to_the_last_one_for_the_same_project(tmp_path, monkeypatch):
    # The actual bug found live: improvement-queue.md's tail had 8 byte-for-
    # -byte identical blocks in a row (2026-07-14) because nothing compared
    # against what was already queued -- pure repeat content, forever.
    queue_file = tmp_path / "improvement-queue.md"
    monkeypatch.setattr(isw, "QUEUE_FILE", queue_file)
    monkeypatch.setattr(isw, "_SAFETY_MONITOR_AVAILABLE", False)

    issues = [_issue("VERBOSITY", "filler word", "a.py")]
    isw.append_to_queue("marvin", issues)
    before = queue_file.read_text()

    result = isw.append_to_queue("marvin", issues)

    assert result is True
    assert queue_file.read_text() == before


def test_append_to_queue_still_appends_when_the_issues_differ_from_the_last_block(tmp_path, monkeypatch):
    queue_file = tmp_path / "improvement-queue.md"
    monkeypatch.setattr(isw, "QUEUE_FILE", queue_file)
    monkeypatch.setattr(isw, "_SAFETY_MONITOR_AVAILABLE", False)

    isw.append_to_queue("marvin", [_issue("VERBOSITY", "filler word", "a.py")])
    before = queue_file.read_text()

    result = isw.append_to_queue("marvin", [_issue("KISS", "long function", "b.py")])

    assert result is True
    assert queue_file.read_text() != before
    assert "long function" in queue_file.read_text()


def test_append_to_queue_dedup_is_scoped_per_project_not_global(tmp_path, monkeypatch):
    # Two different projects legitimately queuing the same-shaped issue on
    # the same day must not suppress each other.
    queue_file = tmp_path / "improvement-queue.md"
    monkeypatch.setattr(isw, "QUEUE_FILE", queue_file)
    monkeypatch.setattr(isw, "_SAFETY_MONITOR_AVAILABLE", False)

    issues = [_issue("VERBOSITY", "filler word", "a.py")]
    isw.append_to_queue("marvin", issues)
    before = queue_file.read_text()

    result = isw.append_to_queue("hermes-agent", issues)

    assert result is True
    assert queue_file.read_text() != before


def test_report_outcome_says_quarantined_when_append_returned_false():
    msg = isw._report_outcome(appended=False, before="a", after="a", project_name="marvin", count=3)
    assert "quarantined" in msg


def test_report_outcome_says_skipped_when_content_did_not_change():
    msg = isw._report_outcome(appended=True, before="same", after="same", project_name="marvin", count=3)
    assert "skipped" in msg
    assert "quarantined" not in msg


def test_report_outcome_says_queued_when_content_actually_changed():
    msg = isw._report_outcome(appended=True, before="old", after="old\nnew", project_name="marvin", count=3)
    assert "queued" in msg
    assert "skipped" not in msg
    assert "quarantined" not in msg


def test_known_project_paths_point_where_the_projects_actually_live():
    # These had drifted to paths that exist on neither Mac (~/resume-tailor, ~/marvin-bench, ~/gileskayo.me), so the
    # sweep silently skipped them. Resume Tailor lives inside MARVIN as a skill; the bench lives in ~/.agents/bench.
    import improvement_sweep as sweep
    home = Path.home()
    assert sweep.KNOWN_PROJECTS["resume-tailor"] == home / ".agents" / "skills" / "resume-tailor"
    assert sweep.KNOWN_PROJECTS["marvin-bench"] == home / ".agents" / "bench"
    assert sweep.KNOWN_PROJECTS["portfolio"] == home / "Developer" / "portfolio-website-updater"


# ── after the move to the inbox (ADR 0083) ───────────────────────────────────────────────────────────────────

import json  # noqa: E402

import pytest  # noqa: E402

LIB = Path(__file__).resolve().parents[4] / "lib"
sys.path.insert(0, str(LIB))
import inbox  # noqa: E402


@pytest.fixture
def piled(tmp_path, monkeypatch):
    """A temp ~/.claude whose improvement queue has already moved into the inbox."""
    claude = tmp_path / ".claude"
    claude.mkdir()
    queue_file = claude / "improvement-queue.md"
    queue_file.write_text("# Improvement Queue\n\n---\n## 2026-07-01 — marvin\n\n"
                          "- **[NAMING]** old one (`a.py`) — auto-fix: done, PR #9 merged\n")
    monkeypatch.setattr(inbox, "default_root", lambda: claude / "inbox")
    monkeypatch.setattr(isw, "QUEUE_FILE", queue_file)
    monkeypatch.setattr(isw, "_SAFETY_MONITOR_AVAILABLE", False)
    inbox.import_legacy("improvement-queue")
    return queue_file


def _items():
    return {i["fields"]["entry"]: i for i in inbox.list_items("improvement-queue")["items"]}


def test_in_inbox_mode_findings_become_items_and_the_old_file_is_untouched(piled):
    before = piled.read_text()
    assert isw.append_to_queue("marvin", [_issue("LOGIC", "new bug", "b.py"), _issue("NAMING", "old one", "a.py")])
    items = _items()
    assert piled.read_text() == before
    new = items["**[LOGIC]** new bug (`b.py`)"]
    assert new["status"] == {"state": "open"} and new["fields"]["project"] == "marvin" and new["source"] == "improvement-sweep"
    assert items["**[NAMING]** old one (`a.py`)"]["status"]["state"] == "done"  # a repeat keeps its auto-fix status
    assert items["**[NAMING]** old one (`a.py`)"]["added"] == "2026-07-01"  # and its first date


def test_in_inbox_mode_a_repeat_sweep_adds_nothing_and_reports_skipped(piled):
    issues = [_issue("LOGIC", "new bug", "b.py")]
    isw.append_to_queue("marvin", issues)
    before = isw.queue_snapshot()
    assert isw.append_to_queue("other-project", issues)  # dedupe is by finding, not per project
    after = isw.queue_snapshot()
    assert before == after and len(_items()) == 2
    assert "skipped" in isw._report_outcome(True, before, after, "marvin", 1)


def test_in_inbox_mode_a_quarantined_block_adds_nothing(piled, monkeypatch):
    monkeypatch.setattr(isw, "_SAFETY_MONITOR_AVAILABLE", True)
    monkeypatch.setattr(isw, "pass_or_quarantine", lambda block, loop_name: False, raising=False)
    assert isw.append_to_queue("marvin", [_issue("LOGIC", "garbled", "c.py")]) is False
    assert len(_items()) == 1


def test_in_inbox_mode_an_unparseable_finding_is_kept_as_an_untyped_item(piled):
    isw.append_to_queue("marvin", [{"metadata": {"category": "anti-pattern"}, "document": "weird ünïcode finding"}])
    assert any(i["title"] == "weird ünïcode finding" and "kind" not in i["fields"] for i in _items().values())
    json.dumps(inbox.list_items("improvement-queue"))


# ── project resolution order (sorted longest-first) ──────────────────────────────────────────

def test_find_project_path_matches_longer_names_before_shorter_substrings(tmp_path, monkeypatch):
    marvin_path = tmp_path / "marvin"
    bench_path = tmp_path / "marvin" / "bench"
    marvin_path.mkdir()
    bench_path.mkdir()

    monkeypatch.setattr(isw, "KNOWN_PROJECTS", {
        "marvin": marvin_path,
        "marvin-bench": bench_path,
    })

    result = isw.find_project_path("marvin-bench")
    assert result == bench_path, "Should match 'marvin-bench' before 'marvin'"


def test_find_project_path_still_matches_shorter_names_when_longer_not_present(tmp_path, monkeypatch):
    marvin_path = tmp_path / "marvin"
    marvin_path.mkdir()

    monkeypatch.setattr(isw, "KNOWN_PROJECTS", {
        "marvin": marvin_path,
        "marvin-bench": tmp_path / "nonexistent",
    })

    result = isw.find_project_path("marvin-bench")
    assert result == marvin_path, "Should fall back to 'marvin' when 'marvin-bench' path doesn't exist"


def test_extract_project_matches_longer_names_before_shorter_substrings():
    text = """## What we were working on
    marvin-bench performance improvements
    """
    result = isw.extract_project(text)
    assert result == "marvin-bench", "Should match 'marvin-bench' before 'marvin'"


def test_extract_project_matches_shorter_name_when_longer_not_in_text():
    text = """## What we were working on
    fixed bugs in the marvin codebase
    """
    result = isw.extract_project(text)
    assert result == "marvin"


def test_find_project_path_with_resume_tailor_takes_precedence_over_tailor(tmp_path, monkeypatch):
    tailor_path = tmp_path / "tailor"
    resume_tailor_path = tmp_path / "resume-tailor"
    tailor_path.mkdir()
    resume_tailor_path.mkdir()

    monkeypatch.setattr(isw, "KNOWN_PROJECTS", {
        "tailor": tailor_path,
        "resume-tailor": resume_tailor_path,
    })

    result = isw.find_project_path("resume-tailor")
    assert result == resume_tailor_path


def test_extract_project_with_hermes_agent_text():
    text = """## What we were working on
    Updated the hermes-agent system
    """
    result = isw.extract_project(text)
    assert result == "hermes-agent"


def test_find_project_path_checks_projects_in_length_order(tmp_path, monkeypatch):
    marvin_path = tmp_path / "marvin"
    marvin_bench_path = tmp_path / "marvin-bench"
    resume_tailor_path = tmp_path / "resume-tailor"

    marvin_path.mkdir()
    marvin_bench_path.mkdir()
    resume_tailor_path.mkdir()

    monkeypatch.setattr(isw, "KNOWN_PROJECTS", {
        "marvin": marvin_path,
        "marvin-bench": marvin_bench_path,
        "resume-tailor": resume_tailor_path,
    })

    assert isw.find_project_path("resume-tailor") == resume_tailor_path
    assert isw.find_project_path("marvin-bench") == marvin_bench_path
    assert isw.find_project_path("marvin") == marvin_path


def test_extract_project_prioritizes_longer_project_names_in_ambiguous_text():
    text = """## What we were working on
    updated marvin and marvin-bench integration tests
    """
    result = isw.extract_project(text)
    assert result == "marvin-bench", "Should match 'marvin-bench' even though 'marvin' also appears"


# ── rank_by integration in sort_key ─────────────────────────────────────────

def test_top_issues_sorts_by_kind_priority_using_rank_by():
    """top_issues should sort anti-pattern entries by KIND_PRIORITY using rank_by."""
    entries = [
        {"metadata": {"category": "anti-pattern"}, "document": "[COMMENT] unnecessary comment (file: a.py)"},
        {"metadata": {"category": "anti-pattern"}, "document": "[LOGIC] infinite loop (file: b.py)"},
        {"metadata": {"category": "anti-pattern"}, "document": "[NAMING] bad var name (file: c.py)"},
        {"metadata": {"category": "other"}, "document": "[LOGIC] should be ignored (file: d.py)"},
    ]
    result = isw.top_issues(entries, limit=5)
    # Should be sorted: LOGIC (index 0), NAMING (index 1), COMMENT (index 7)
    assert len(result) == 3
    assert "[LOGIC]" in result[0]["document"]
    assert "[NAMING]" in result[1]["document"]
    assert "[COMMENT]" in result[2]["document"]


def test_top_issues_missing_kind_sorts_last():
    """Entries without a [KIND] tag should sort last (get len(KIND_PRIORITY))."""
    entries = [
        {"metadata": {"category": "anti-pattern"}, "document": "[LOGIC] has kind (file: a.py)"},
        {"metadata": {"category": "anti-pattern"}, "document": "no kind tag (file: b.py)"},
    ]
    result = isw.top_issues(entries, limit=5)
    assert len(result) == 2
    assert "[LOGIC]" in result[0]["document"]
    assert "no kind tag" in result[1]["document"]


def test_top_issues_first_matching_kind_wins():
    """When document has multiple kinds, the first one in KIND_PRIORITY should match."""
    entries = [
        {"metadata": {"category": "anti-pattern"}, "document": "[COMMENT] [LOGIC] both kinds (file: a.py)"},
        {"metadata": {"category": "anti-pattern"}, "document": "[NAMING] single kind (file: b.py)"},
    ]
    result = isw.top_issues(entries, limit=5)
    # LOGIC is at index 0, NAMING is at index 1, so [COMMENT] [LOGIC] should match LOGIC and sort first
    assert "[COMMENT] [LOGIC] both kinds" in result[0]["document"]
    assert "[NAMING] single kind" in result[1]["document"]


# ── stable identity: line-number drift and auto-fix marks (ticket 1565) ──────────────────────────────────────

def _naming(func: str, param: str, line: int, path: str) -> dict:
    return _issue("NAMING", f"Generic parameter name `{param}` in `{func}()` at line {line}. Suggestion: rename it.", path)


# The real 2026-12-01 and 2026-12-02 sweeps: same five findings, three line numbers moved.
SWEEP_12_01 = [_naming("finalize", "result", 194, "lib/portfolio_inventory.py"),
               _naming("accepts", "info", 148, "lib/task_dispatch.py"),
               _naming("machine_load", "info", 201, "lib/task_dispatch.py"),
               _naming("_write_json", "data", 94, "lib/box_build.py"),
               _naming("_label_pr", "result", 473, "lib/box_build.py")]
SWEEP_12_02 = [_naming("finalize", "result", 194, "lib/portfolio_inventory.py"),
               _naming("accepts", "info", 148, "lib/task_dispatch.py"),
               _naming("machine_load", "info", 206, "lib/task_dispatch.py"),
               _naming("_write_json", "data", 91, "lib/box_build.py"),
               _naming("_label_pr", "result", 467, "lib/box_build.py")]


@pytest.fixture
def queue(tmp_path, monkeypatch):
    queue_file = tmp_path / "improvement-queue.md"
    monkeypatch.setattr(isw, "QUEUE_FILE", queue_file)
    monkeypatch.setattr(isw, "_SAFETY_MONITOR_AVAILABLE", False)
    return queue_file


def test_format_issue_leaves_out_the_line_number_so_the_entry_is_stable():
    line = isw.format_issue(_naming("accepts", "info", 148, "lib/task_dispatch.py"))
    assert line == "- **[NAMING]** Generic parameter name `info` in `accepts()`. (`lib/task_dispatch.py`)"


def test_the_real_12_01_to_12_02_drift_appends_nothing(queue):
    isw.append_to_queue("marvin", SWEEP_12_01)
    before = queue.read_text()
    assert isw.append_to_queue("marvin", SWEEP_12_02) is True
    assert queue.read_text() == before


def test_reordered_findings_append_nothing(queue):
    isw.append_to_queue("marvin", SWEEP_12_01)
    before = queue.read_text()
    isw.append_to_queue("marvin", list(reversed(SWEEP_12_01)))
    assert queue.read_text() == before


def test_a_finding_queued_in_an_older_block_is_not_queued_again(queue):
    # The old check only looked at the LAST block: A, then B, then A again re-queued A.
    a, b = SWEEP_12_01[0], _issue("KISS", "long function", "lib/other.py")
    isw.append_to_queue("marvin", [a])
    isw.append_to_queue("marvin", [b])
    before = queue.read_text()
    isw.append_to_queue("marvin", [a])
    assert queue.read_text() == before


def test_a_finding_whose_old_copy_carries_an_auto_fix_mark_is_not_requeued(queue):
    isw.append_to_queue("marvin", [SWEEP_12_01[0]])
    entry = isw.format_issue(SWEEP_12_01[0])
    queue.write_text(queue.read_text().replace(entry, entry + " — auto-fix: tried 2026-11-24, no change made"))
    before = queue.read_text()
    isw.append_to_queue("marvin", [SWEEP_12_01[0]])
    assert queue.read_text() == before


def test_an_old_queue_entry_with_a_line_number_still_counts_as_queued(queue):
    # Entries written before this fix carry "at line N"; they must not be re-queued in the new form.
    queue.write_text("# Improvement Queue\n\n---\n## 2026-12-02 — marvin\n\n"
                     "- **[NAMING]** Generic parameter name `info` in `accepts()` at line 148. (`lib/task_dispatch.py`)\n")
    before = queue.read_text()
    isw.append_to_queue("marvin", [_naming("accepts", "info", 210, "lib/task_dispatch.py")])
    assert queue.read_text() == before


def test_only_the_new_finding_is_appended_when_mixed_with_old_ones(queue):
    isw.append_to_queue("marvin", SWEEP_12_01)
    new = _issue("LOGIC", "off-by-one in loop", "lib/fresh.py")
    isw.append_to_queue("marvin", SWEEP_12_02 + [new])
    last_block = queue.read_text().split("\n---\n")[-1]
    bullets = [l for l in last_block.splitlines() if l.startswith("- ")]
    assert bullets == [isw.format_issue(new)]
    assert "*1 item(s)." in last_block


def test_the_same_finding_in_another_project_is_still_queued(queue):
    isw.append_to_queue("marvin", SWEEP_12_01)
    before = queue.read_text()
    isw.append_to_queue("hermes-agent", SWEEP_12_02)
    assert queue.read_text() != before


def test_a_message_with_no_line_number_is_unchanged():
    assert isw.format_issue(_issue("KISS", "Function too long", "a.py")) == "- **[KISS]** Function too long (`a.py`)"


# ── one-time compaction of the existing file ─────────────────────────────────

LEGACY = """# Improvement Queue

---
## 2026-11-11 — marvin

- **[NAMING]** Generic parameter name `info` in `accepts()` at line 134. (`lib/task_dispatch.py`)
- **[NAMING]** Generic parameter name `data` in `stamp()` at line 72. (`lib/stamped.py`)

*2 item(s). Run `qa_scan.py <project> --dry-run` for the full list.*

---
## 2026-11-16 — hermes-agent

- **[NAMING]** Generic parameter name `info` in `accepts()` at line 134. (`lib/task_dispatch.py`)

*1 item(s). Run `qa_scan.py <project> --dry-run` for the full list.*

---
## 2026-11-22 — marvin

- **[NAMING]** Generic parameter name `info` in `accepts()` at line 148. (`lib/task_dispatch.py`)
- **[NAMING]** Generic parameter name `data` in `stamp()` at line 72. (`lib/stamped.py`) — auto-fix: tried 2026-11-24, no change made
- **[KISS]** Function too long (`lib/x.py`)

*3 item(s). Run `qa_scan.py <project> --dry-run` for the full list.*

---
## 2026-12-01 — marvin

- **[NAMING]** Generic parameter name `info` in `accepts()` at line 201. (`lib/task_dispatch.py`)

*1 item(s). Run `qa_scan.py <project> --dry-run` for the full list.*
"""


def _bullets(text):
    return [l for l in text.splitlines() if l.startswith("- ")]


def test_compact_keeps_each_finding_once_per_project_in_its_first_block():
    out = isw.compact_queue(LEGACY)
    assert _bullets(out) == [
        "- **[NAMING]** Generic parameter name `info` in `accepts()`. (`lib/task_dispatch.py`)",
        "- **[NAMING]** Generic parameter name `data` in `stamp()`. (`lib/stamped.py`) — auto-fix: tried 2026-11-24, no change made",
        "- **[NAMING]** Generic parameter name `info` in `accepts()`. (`lib/task_dispatch.py`)",  # hermes-agent's own
        "- **[KISS]** Function too long (`lib/x.py`)",
    ]
    assert "## 2026-11-11 — marvin" in out and "## 2026-11-22 — marvin" in out
    assert "## 2026-12-01 — marvin" not in out  # every finding in it was a repeat
    assert "*1 item(s)." in out.split("## 2026-11-22 — marvin")[1]


def test_compact_is_idempotent_and_parses_for_auto_fix():
    once = isw.compact_queue(LEGACY)
    assert isw.compact_queue(once) == once
    assert once.startswith("# Improvement Queue")
    assert all(inbox.QUEUE_LINE_RE.match(l) for l in _bullets(once))


def test_compact_keeps_untyped_bullets_and_the_header():
    text = "# Improvement Queue\n\n---\n## 2026-11-11 — marvin\n\n- weird ünïcode finding\n- weird ünïcode finding\n"
    assert _bullets(isw.compact_queue(text)) == ["- weird ünïcode finding"]
