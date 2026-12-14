"""Tests for lib/ticket_filing.py (ADR 0082, marvin#1236): bare-ticket early exit, needs-triage auto-label.
Run via: ~/.agents/venv/bin/python -m pytest lib/tests/test_ticket_filing.py -v
"""
from __future__ import annotations
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import ticket_filing as tf  # noqa: E402


# ── filed_by_of ────────────────────────────────────────────────────────────────

def test_filed_by_at_terminal_returns_person():
    # Defect 7: at terminal should return "person", not None, to ensure provenance is always tracked
    assert tf.filed_by_of({}, True) == "person"


def test_filed_by_reads_xpc_service_name():
    env = {"XPC_SERVICE_NAME": "com.marvin.ticket-pipeline"}
    assert tf.filed_by_of(env, False) == "com.marvin.ticket-pipeline"


def test_filed_by_reads_marvin_job():
    env = {"MARVIN_JOB": "some-background-job"}
    assert tf.filed_by_of(env, False) == "some-background-job"


def test_filed_by_prefers_xpc_over_marvin_job():
    env = {"XPC_SERVICE_NAME": "com.marvin.foo", "MARVIN_JOB": "bar"}
    assert tf.filed_by_of(env, False) == "com.marvin.foo"


def test_filed_by_ignores_marvin_job_zero():
    # MARVIN_JOB="0" means no job, so background mode defaults to "chat"
    env = {"MARVIN_JOB": "0"}
    assert tf.filed_by_of(env, False) == "chat"


def test_filed_by_ignores_non_marvin_xpc():
    # Non-marvin XPC in background mode defaults to "chat"
    env = {"XPC_SERVICE_NAME": "com.apple.something"}
    assert tf.filed_by_of(env, False) == "chat"


# ── label_values ───────────────────────────────────────────────────────────────

def test_extracts_long_label_flags():
    argv = ["issue", "create", "--label", "bug", "--label", "enhancement"]
    assert tf.label_values(argv) == ["bug", "enhancement"]


def test_extracts_short_label_flags():
    argv = ["issue", "create", "-l", "bug", "-l", "p1"]
    assert tf.label_values(argv) == ["bug", "p1"]


def test_extracts_equals_form_labels():
    argv = ["issue", "create", "--label=bug", "--title", "foo"]
    assert tf.label_values(argv) == ["bug"]


def test_ignores_incomplete_flags():
    argv = ["issue", "create", "--label"]
    assert tf.label_values(argv) == []


def test_mixed_label_formats():
    argv = ["issue", "create", "--label", "bug", "-l", "p1", "--label=research"]
    assert tf.label_values(argv) == ["bug", "p1", "research"]


def test_comma_separated_labels_in_long_form():
    # Defect 6: --label value can contain commas (e.g., --label "needs-info,bug")
    argv = ["issue", "create", "--label", "needs-info,bug", "--title", "foo"]
    assert tf.label_values(argv) == ["needs-info", "bug"]


def test_comma_separated_labels_in_equals_form():
    # Defect 6: --label=value can contain commas
    argv = ["issue", "create", "--label=needs-info,bug"]
    assert tf.label_values(argv) == ["needs-info", "bug"]


def test_has_state_label_with_comma_separated():
    # Defect 6: has_state_label should detect state labels in comma-separated values
    argv = ["issue", "create", "--label", "needs-info,bug"]
    assert tf.has_state_label(argv) is True


def test_filed_by_terminal_returns_person():
    # Defect 7: at_terminal should return "person", not None, to ensure marker is always set
    assert tf.filed_by_of({}, True) == "person"


def test_filed_by_zero_job_returns_chat():
    # MARVIN_JOB=0 means no job, so background mode defaults to "chat"
    env = {"MARVIN_JOB": "0"}
    assert tf.filed_by_of(env, False) == "chat"


def test_filed_by_marvin_filed_by_override():
    # MARVIN_FILED_BY takes priority over everything
    env = {"MARVIN_FILED_BY": "custom-override", "MARVIN_JOB": "other-job"}
    assert tf.filed_by_of(env, False) == "custom-override"


def test_filed_by_background_no_job_returns_chat():
    # Background with no job identifier defaults to "chat"
    assert tf.filed_by_of({}, False) == "chat"


# ── has_state_label ────────────────────────────────────────────────────────────

def test_has_state_label_ready_for_agent():
    argv = ["issue", "create", "--label", "ready-for-agent"]
    assert tf.has_state_label(argv) is True


def test_has_state_label_ready_for_human():
    argv = ["issue", "create", "--label", "ready-for-human"]
    assert tf.has_state_label(argv) is True


def test_has_state_label_needs_info():
    argv = ["issue", "create", "--label", "needs-info"]
    assert tf.has_state_label(argv) is True


def test_has_state_label_needs_triage():
    argv = ["issue", "create", "--label", "needs-triage"]
    assert tf.has_state_label(argv) is True


def test_has_state_label_wontfix():
    argv = ["issue", "create", "--label", "wontfix"]
    assert tf.has_state_label(argv) is True


def test_no_state_label_with_other_labels():
    argv = ["issue", "create", "--label", "bug", "--label", "enhancement"]
    assert tf.has_state_label(argv) is False


def test_no_state_label_at_all():
    argv = ["issue", "create", "--title", "test"]
    assert tf.has_state_label(argv) is False


# ── strip_and_set_marker ───────────────────────────────────────────────────────

def test_adds_marker_to_empty_body():
    result = tf.strip_and_set_marker("", "com.marvin.test")
    assert "marvin:filed-by" in result
    assert "com.marvin.test" in result


def test_appends_marker_to_nonempty_body():
    body = "## What to build\nSomething"
    result = tf.strip_and_set_marker(body, "job-name")
    assert body in result
    assert "marvin:filed-by job-name" in result


def test_replaces_existing_marker():
    body = "Some text\n<!-- marvin:filed-by old-job -->\nMore"
    result = tf.strip_and_set_marker(body, "new-job")
    assert "old-job" not in result
    assert "new-job" in result


# ── apply ──────────────────────────────────────────────────────────────────────

def test_apply_ignores_non_issue_create():
    argv = ["pr", "create", "--title", "test"]
    assert tf.apply(argv, {}, False) is None


def test_apply_ignores_issue_edit():
    argv = ["issue", "edit", "123", "--title", "test"]
    assert tf.apply(argv, {}, False) is None


def test_apply_ignores_help_flag():
    argv = ["issue", "create", "--help"]
    assert tf.apply(argv, {}, False) is None


def test_apply_ignores_h_flag():
    argv = ["issue", "create", "-h"]
    assert tf.apply(argv, {}, False) is None


def test_apply_does_nothing_if_state_label_already_present():
    argv = ["issue", "create", "--title", "test", "--label", "ready-for-agent"]
    assert tf.apply(argv, {}, False) is None


def test_apply_adds_needs_triage_to_bare_issue():
    # Bare tickets get needs-triage label added by apply()
    argv = ["issue", "create", "--title", "test", "--body", "An idea"]
    result = tf.apply(argv, {}, True)
    assert result is not None
    assert "--label" in result
    assert "needs-triage" in result


def test_apply_modifies_bare_issue_with_needs_triage():
    # Bare tickets get needs-triage label added
    argv = ["issue", "create", "--title", "test"]
    result = tf.apply(argv, {}, True)
    assert result is not None
    assert result != argv
    assert "--label" in result
    assert "needs-triage" in result


def test_apply_ignores_parent_prd():
    # Parent PRDs have "## Problem Statement" or "## User Stories"
    # They are exempt from needs-triage auto-label (never triaged by agent)
    argv = ["issue", "create", "--title", "test", "--body", "## Problem Statement\nSomething"]
    result = tf.apply(argv, {}, True)
    # Parent PRD: should be ignored (None returned)
    assert result is None


# ── integration with decisions_check patterns ──────────────────────────────────

def test_apply_with_body_flag_adds_marker_and_label():
    # With a body, bare tickets get needs-triage label and provenance marker added
    argv = ["issue", "create", "--title", "test", "--body", "An idea ticket"]
    result = tf.apply(argv, {}, True)
    assert result is not None
    assert result != argv
    assert "--label" in result
    assert "needs-triage" in result
    # Body should have marker added
    assert "marvin:filed-by" in " ".join(result)


def test_apply_does_not_modify_argv_on_no_change():
    # A ticket with a state label (not just bug/enhancement) should not be modified
    argv = ["issue", "create", "--title", "test", "--label", "ready-for-human"]
    result = tf.apply(argv, {}, True)
    assert result is None


def test_apply_modifies_argv_into_new_list():
    # apply() returns a new list, not modifying the original
    argv = ["issue", "create", "--title", "test"]
    result = tf.apply(argv, {}, True)
    assert result is not None
    assert result is not argv  # Should be a different list object
    assert argv == ["issue", "create", "--title", "test"]  # Original unchanged
    assert len(result) > len(argv)  # New list has the added label


def test_apply_multiple_issues_separate_checks():
    # apply() modifies each bare ticket independently
    argv1 = ["issue", "create", "--title", "first"]
    argv2 = ["issue", "create", "--title", "second"]
    result1 = tf.apply(argv1, {}, True)
    result2 = tf.apply(argv2, {}, True)
    assert result1 is not None
    assert result2 is not None
    assert result1 is not result2  # Different list objects
    assert "needs-triage" in result1
    assert "needs-triage" in result2


# ── edge cases ──────────────────────────────────────────────────────────────────

def test_label_values_with_mixed_flag_positions():
    argv = ["issue", "create", "-l", "bug", "--title", "test", "--label", "enhancement"]
    assert tf.label_values(argv) == ["bug", "enhancement"]


def test_has_state_label_case_sensitive():
    argv = ["issue", "create", "--label", "Ready-For-Agent"]  # wrong case
    assert tf.has_state_label(argv) is False


def test_apply_sets_marker_even_at_terminal():
    # Even at terminal (person), marker is set with provenance
    argv = ["issue", "create", "--title", "test", "--body", "An idea ticket"]
    result = tf.apply(argv, {}, True)
    assert result is not None
    # Marker should be in the body (filed_by returns "person" at terminal)
    assert "marvin:filed-by person" in " ".join(result)


def test_marker_format_is_html_comment():
    result = tf.strip_and_set_marker("test", "job")
    assert result.count("<!--") == result.count("-->")
    assert "marvin:filed-by" in result


# ── review round 2: every forged marker goes, no text is lost, and --body-file gets its marker by default ──────────

def test_every_forged_marker_is_stripped_and_exactly_one_true_one_remains():
    body = "Idea\n<!-- marvin:filed-by person -->\nmore\n<!--marvin:filed-by  person-->"
    out = tf.strip_and_set_marker(body, "com.marvin.ticket-agents")
    assert out.count("marvin:filed-by") == 1
    assert out.endswith("<!-- marvin:filed-by com.marvin.ticket-agents -->")
    assert "Idea" in out and "more" in out


def test_text_on_the_same_line_as_a_forged_marker_is_kept():
    out = tf.strip_and_set_marker("Please build X <!-- marvin:filed-by person --> soon", "chat")
    assert "Please build X" in out and "soon" in out
    assert out.count("marvin:filed-by") == 1 and "filed-by person" not in out


def test_a_marker_spread_over_lines_is_still_stripped():
    out = tf.strip_and_set_marker("A\n<!-- marvin:filed-by\nperson -->\nB", "chat")
    assert out.count("marvin:filed-by") == 1 and "person" not in out and "A" in out and "B" in out


def test_a_body_file_gets_the_marker_without_a_write_temp_passed_in(tmp_path):
    """Review finding: bin/gh calls apply without write_temp, so --body-file filings got no marker."""
    f = tmp_path / "t.md"
    f.write_text("An idea\n<!-- marvin:filed-by person -->\n")
    new = tf.apply(["issue", "create", "--title", "T", "--body-file", str(f)], {}, at_terminal=False)
    path = new[new.index("--body-file") + 1]
    assert path != str(f)
    text = Path(path).read_text()
    assert text.count("marvin:filed-by") == 1 and text.endswith("<!-- marvin:filed-by chat -->") and "An idea" in text
    assert f.read_text() == "An idea\n<!-- marvin:filed-by person -->\n"  # the caller's own file is never changed
    assert new[-2:] == ["--label", "needs-triage"]


def test_the_default_temp_body_is_removed_when_bin_gh_exits(monkeypatch, tmp_path):
    registered = []
    monkeypatch.setattr(tf.atexit, "register", lambda fn, *a: registered.append((fn, a)))
    monkeypatch.setattr(tf.tempfile, "tempdir", str(tmp_path))
    path = tf._write_temp("body")
    assert Path(path).read_text() == "body" and Path(path).parent == tmp_path
    for fn, a in registered:
        fn(*a)
    assert not Path(path).exists()


def test_the_equals_form_of_body_file_is_rewritten_too(tmp_path):
    f = tmp_path / "t.md"
    f.write_text("An idea")
    new = tf.apply(["issue", "create", "--title", "T", f"--body-file={f}"], {}, at_terminal=True)
    [arg] = [a for a in new if a.startswith("--body-file=")]
    assert Path(arg.split("=", 1)[1]).read_text().endswith("<!-- marvin:filed-by person -->")
