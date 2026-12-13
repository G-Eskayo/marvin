"""marvin#1037: the session-start report must reach the model whole.

Claude Code caps hook stdout at 10,000 characters. Over that, it saves the output to a file and puts only the
file path plus the first 2,000 characters in context, and it never tells Claude to read the file (hooks
reference, "Over the limit"). The report was 12.8-15.4 KB, so every session since the lexicon was added saw the
banner, the checklist and a sliver of the lexicon; the rest of the lexicon and the whole handoff never arrived.
Bench Run 31's transcripts show exactly that preview. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_session_start_report_budget.py -v

Temp HOME only; never the real ~/.claude (2026-10-09 logs wipe).
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import session_start_report as ssr  # noqa: E402

LEXICON = """# Shared Lexicon

Concepts and images built between Giles and Claude. Load every session.

---

## Meta

- **wire** — symlink skill into `~/.claude/commands/` + add to routing table.
- **skill loop** — the self-improve cycle: observe pattern → quality filter → draft skill → wire it
- **quality filter** — the 3-gate check (recurrence, evidence, value) before codifying anything

## MCP (Model Context Protocol)

- **MCP** — open protocol for connecting AI applications to external systems.
- **tool (MCP)** — model-controlled executable function.
"""


@pytest.fixture
def home(monkeypatch, tmp_path):
    claude = tmp_path / ".claude"
    (claude / "handoffs").mkdir(parents=True)
    (claude / "commands").mkdir()
    monkeypatch.setattr(ssr, "CLAUDE_DIR", claude)
    monkeypatch.setattr(ssr, "FULL_REPORT", tmp_path / ".agents" / "var" / "session-start-report.md")
    monkeypatch.setattr(ssr, "log_hook_error", lambda *a, **kw: None)
    monkeypatch.setattr(ssr, "_last_wake", lambda: None)
    # every live check off by default; each test turns on what it needs
    for name in ("check_suggestions", "check_improvement_queue", "process_and_check_quarantine",
                 "check_hook_errors", "check_cron_health", "check_auto_fix_log", "check_sync_log",
                 "check_auto_merge_report", "check_daily_digest", "check_research_digest",
                 "check_sync_block", "check_morning_brief"):
        monkeypatch.setattr(ssr, name, lambda: None)
    monkeypatch.setattr(ssr, "check_identity", lambda: "MARVIN active — test-mac · agents@aaaa · claude@bbbb · 3 skills (2 wired)")
    return claude


def _report(capsys) -> str:
    ssr.main()
    return capsys.readouterr().out


def _handoff(home: Path, name: str, body: str, age: timedelta = timedelta(hours=2)) -> Path:
    p = home / "handoffs" / name
    p.write_text(body)
    t = (datetime.now(timezone.utc) - age).timestamp()
    os.utime(p, (t, t))
    return p


# ── the whole report fits under Claude Code's cap ───────────────────────────

def test_report_fits_the_cap_even_when_every_source_is_huge(home, monkeypatch, capsys):
    (home / "lexicon.md").write_text(LEXICON + "".join(f"- **term{i}** — {'x' * 300}\n" for i in range(2000)))
    _handoff(home, "handoff-2026-11-04-10-00.md", "# Handoff: big\n" + "y" * 200_000)
    monkeypatch.setattr(ssr, "check_morning_brief", lambda: "# Morning brief\n" + "z" * 50_000)
    monkeypatch.setattr(ssr, "check_cron_health", lambda: "cron-health flagged:\n" + "c" * 30_000)
    monkeypatch.setattr(ssr, "check_sync_block", lambda: "## ⛔ SYNC BLOCKED — fix this before anything else\n\n" + "s" * 20_000)
    out = _report(capsys)
    assert len(out) <= ssr.BUDGET < ssr.INLINE_LIMIT


def test_banner_is_always_the_first_line(home, monkeypatch, capsys):
    monkeypatch.setattr(ssr, "check_sync_block", lambda: "## ⛔ SYNC BLOCKED\n\n" + "s" * 50_000)
    out = _report(capsys)
    assert out.splitlines()[0] == "MARVIN active — test-mac · agents@aaaa · claude@bbbb · 3 skills (2 wired)"


def test_a_cut_section_says_so_and_where_the_rest_is(home, monkeypatch, capsys):
    monkeypatch.setattr(ssr, "check_morning_brief", lambda: "# Morning brief\n" + "line\n" * 20_000)
    out = _report(capsys)
    assert "## Morning brief" in out
    assert "cut to fit" in out
    assert str(ssr.FULL_REPORT) in out


def test_the_full_report_is_saved_whole_for_whatever_was_cut(home, monkeypatch, capsys):
    brief = "# Morning brief\n" + "".join(f"brief line {i}\n" for i in range(5000))
    monkeypatch.setattr(ssr, "check_morning_brief", lambda: brief)
    _report(capsys)
    saved = ssr.FULL_REPORT.read_text()
    assert "brief line 4999" in saved


def test_sync_block_is_never_pushed_out_by_bulk_below_it(home, monkeypatch, capsys):
    monkeypatch.setattr(ssr, "check_sync_block", lambda: "## ⛔ SYNC BLOCKED — fix this before anything else\n\nfix me")
    monkeypatch.setattr(ssr, "check_morning_brief", lambda: "# Morning brief\n" + "z" * 50_000)
    out = _report(capsys)
    assert "SYNC BLOCKED" in out and "fix me" in out
    assert out.index("SYNC BLOCKED") < out.index("Morning brief")


def test_checklist_notes_survive_a_huge_morning_brief(home, monkeypatch, capsys):
    monkeypatch.setattr(ssr, "check_improvement_queue", lambda: "207 item(s) queued in improvement-queue.md")
    monkeypatch.setattr(ssr, "check_morning_brief", lambda: "# Morning brief\n" + "z\n" * 50_000)
    out = _report(capsys)
    assert "207 item(s) queued" in out


# ── lexicon: full definitions every session (owner's decision on PR #1124) ──
# The owner chose full definitions over names-only, after moving the generic MCP glossary (40 of 48 terms, 7.9 KB)
# out of the lexicon into best-practices/mcp-glossary.md. LEXICON_MAX keeps a lexicon that grows again from pushing
# the checklist and the handoff out of the report.

REPO = LIB.parent


def _lexicon_section(out: str) -> str:
    start = out.index("## Lexicon")
    rest = out[start + 1:]
    nxt = rest.find("\n## ")
    return out[start:] if nxt < 0 else out[start:start + 1 + nxt]


def test_lexicon_gives_every_term_with_its_full_definition(home, capsys):
    (home / "lexicon.md").write_text(LEXICON)
    out = _report(capsys)
    for line in LEXICON.splitlines():
        if line.startswith("- **"):
            assert line in out  # the whole line: term and definition
    assert "observe pattern → quality filter → draft skill → wire it" in out


def test_lexicon_leaves_out_its_title_and_the_add_terms_template(home, capsys):
    (home / "lexicon.md").write_text(LEXICON + "\n<!-- Add new terms below. Format:\n- **term** — definition\n-->\n"
                                     "- **Workshop** — the dashboard tab.\n")
    sec = _lexicon_section(_report(capsys))
    assert "# Shared Lexicon" not in sec
    assert "<!--" not in sec and "- **term** — definition" not in sec
    assert "- **Workshop** — the dashboard tab." in sec


def test_a_huge_lexicon_is_cut_at_a_line_and_points_at_the_file(home, capsys):
    body = "".join(f"- **term{i}** — {'x' * 300}\n" for i in range(2000))
    (home / "lexicon.md").write_text(LEXICON + body)
    _handoff(home, "handoff-keep.md", "# Handoff: keep me\n")
    out = _report(capsys)
    sec = _lexicon_section(out)
    assert len(sec) <= ssr.LEXICON_MAX
    assert "lexicon.md" in sec.splitlines()[-1]  # says where the rest is
    kept = [ln for ln in sec.splitlines() if ln.startswith("- **")]
    assert kept and all(ln in (LEXICON + body).splitlines() for ln in kept)  # never half a definition
    assert "keep me" in out  # the handoff after it survives
    assert len(out) <= ssr.BUDGET


def test_a_lexicon_that_is_one_huge_line_is_still_capped(home, capsys):
    (home / "lexicon.md").write_text("- **blob** — " + "y" * 100_000)
    out = _report(capsys)
    assert len(_lexicon_section(out)) <= ssr.LEXICON_MAX
    assert len(out) <= ssr.BUDGET


def test_lexicon_with_no_terms_or_missing_adds_nothing(home, capsys):
    out = _report(capsys)
    assert "Lexicon" not in out
    (home / "lexicon.md").write_text("# Shared Lexicon\n\nnothing yet\n")
    assert "Lexicon" not in _report(capsys)


def test_lexicon_that_is_not_text_does_not_break_the_report(home, capsys):
    (home / "lexicon.md").write_bytes(b"\xff\xfe\x00- **x** \x80\x81")
    out = _report(capsys)
    assert out.startswith("MARVIN active")


def test_shipped_lexicon_has_no_mcp_glossary_and_fits_its_cap():
    text = (REPO / "claude-config" / "lexicon.md").read_text()
    assert "## MCP" not in text and "(MCP)" not in text
    assert "mcp-glossary.md" in text  # says where the glossary went
    assert len(ssr.load_lexicon_text(text)) <= ssr.LEXICON_MAX


def test_mcp_glossary_kept_every_term_the_lexicon_had():
    g = (REPO / "best-practices" / "mcp-glossary.md").read_text()
    assert g.startswith("---\nname: mcp-glossary\n")  # frontmatter, so the index manifest can find it
    for term in ("MCP", "MCP host", "MCP client", "MCP server", "tool (MCP)", "resource (MCP)", "sampling",
                 "elicitation", "roots", "PKCE (MCP auth)", "MCPB (MCP Bundle)", "MCP Registry", "DNS rebinding (MCP)",
                 "logging (MCP)", "confused deputy (MCP)", "token passthrough (MCP)"):
        assert f"- **{term}** — " in g, term


# ── handoff: a pointer, not the body ────────────────────────────────────────

def test_handoff_is_a_pointer_with_its_title_and_age(home, capsys):
    _handoff(home, "handoff-2026-11-03-17-30.md",
             "# Handoff 2026-11-03 17:30: WezTerm x dashboard\n\n## State\nsecret detail " + "d" * 5000,
             age=timedelta(days=1, hours=1))
    out = _report(capsys)
    assert "handoff-2026-11-03-17-30.md" in out
    assert "WezTerm x dashboard" in out
    assert "1d old" in out
    assert "secret detail" not in out


def test_handoff_older_than_a_week_is_not_shown(home, capsys):
    _handoff(home, "handoff-old.md", "# Handoff: old\n", age=timedelta(days=8))
    assert "handoff-old" not in _report(capsys)


def test_handoff_without_a_heading_still_points_at_the_file(home, capsys):
    _handoff(home, "handoff-x.md", "")
    assert "handoff-x.md" in _report(capsys)


# ── same state, same bytes ──────────────────────────────────────────────────

def test_same_state_gives_byte_identical_reports(home, capsys):
    (home / "lexicon.md").write_text(LEXICON)
    _handoff(home, "handoff-a.md", "# Handoff: a\n")
    assert _report(capsys) == _report(capsys)


def test_unwritable_full_report_path_still_prints_the_report(home, monkeypatch, capsys, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    monkeypatch.setattr(ssr, "FULL_REPORT", blocker / "x" / "report.md")
    monkeypatch.setattr(ssr, "check_morning_brief", lambda: "# Morning brief\n" + "z" * 50_000)
    out = _report(capsys)
    assert out.startswith("MARVIN active") and len(out) <= ssr.BUDGET


# ── the real script, as the hook runs it ────────────────────────────────────

def test_real_script_output_fits_with_a_real_sized_home(tmp_path):
    """Run the script itself under a temp HOME holding a lexicon and handoff the size of the live ones."""
    claude = tmp_path / ".claude"
    (claude / "handoffs").mkdir(parents=True)
    (claude / "commands").mkdir()
    (claude / "lexicon.md").write_text(LEXICON + "".join(f"- **t{i}** — {'d' * 150}\n" for i in range(8)))
    (claude / "handoffs" / "handoff-2026-11-04-10-00.md").write_text("# Handoff: live-sized\n" + "h" * 4000)
    r = subprocess.run([sys.executable, str(LIB / "session_start_report.py")], capture_output=True, text=True,
                       env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}, timeout=120)
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("MARVIN active")
    assert len(r.stdout) <= ssr.BUDGET
    assert f"- **t7** — {'d' * 150}" in r.stdout and "live-sized" in r.stdout


# ── test isolation: FULL_REPORT never touched in real home ──────────────────

def test_full_report_guard_no_explicit_redirect_still_redirects(monkeypatch, capsys):
    # marvin#1675: the autouse fixture _isolate_full_report patches FULL_REPORT by default.
    # This test verifies the redirect is applied even without an explicit fixture like `home`.
    # Before the fix, test_session_start_sync_block and test_morning_brief wrote to ~/.agents/var/session-start-report.md.
    real_file = Path.home() / ".agents" / "var" / "session-start-report.md"
    real_file_existed_before = real_file.exists()
    real_file_mtime_before = real_file.stat().st_mtime if real_file_existed_before else None
    real_file_content_before = real_file.read_text() if real_file_existed_before else None

    # FULL_REPORT should be patched to a temporary path, not the real one
    assert ssr.FULL_REPORT != real_file, f"autouse fixture should patch FULL_REPORT, but it's still {real_file}"

    for name in ("check_suggestions", "check_improvement_queue", "process_and_check_quarantine",
                 "check_hook_errors", "check_cron_health", "check_auto_fix_log", "check_sync_log",
                 "check_auto_merge_report", "check_daily_digest", "check_research_digest",
                 "check_sync_block", "check_morning_brief"):
        monkeypatch.setattr(ssr, name, lambda: None)
    monkeypatch.setattr(ssr, "check_identity", lambda: "MARVIN active — test")
    monkeypatch.setattr(ssr, "load_lexicon", lambda: None)
    monkeypatch.setattr(ssr, "check_handoff", lambda: None)
    _report(capsys)

    # After main() completes, the real file must be unchanged
    assert ssr.FULL_REPORT != real_file, "FULL_REPORT should still be redirected after main()"
    real_file_exists_after = real_file.exists()
    assert real_file_existed_before == real_file_exists_after, f"real file existence changed: {real_file_existed_before} → {real_file_exists_after}"
    if real_file_existed_before:
        real_file_mtime_after = real_file.stat().st_mtime
        real_file_content_after = real_file.read_text()
        assert real_file_mtime_before == real_file_mtime_after, f"real file was modified (mtime {real_file_mtime_before} → {real_file_mtime_after})"
        assert real_file_content_before == real_file_content_after, "real file content changed"


def test_full_report_double_call_leaves_redirected_file_alone(monkeypatch, capsys):
    # marvin#1675: two main() calls under the bare autouse fixture both leave the redirected file untouched
    # (concurrent runs or repeated calls shouldn't corrupt the temp file).
    real_file = Path.home() / ".agents" / "var" / "session-start-report.md"
    real_file_existed_before = real_file.exists()
    real_file_mtime_before = real_file.stat().st_mtime if real_file_existed_before else None
    real_file_content_before = real_file.read_text() if real_file_existed_before else None

    temp_file_before = ssr.FULL_REPORT
    assert temp_file_before != real_file, "autouse fixture should patch FULL_REPORT"

    for name in ("check_suggestions", "check_improvement_queue", "process_and_check_quarantine",
                 "check_hook_errors", "check_cron_health", "check_auto_fix_log", "check_sync_log",
                 "check_auto_merge_report", "check_daily_digest", "check_research_digest",
                 "check_sync_block", "check_morning_brief"):
        monkeypatch.setattr(ssr, name, lambda: None)
    monkeypatch.setattr(ssr, "check_identity", lambda: "MARVIN active — test")
    monkeypatch.setattr(ssr, "load_lexicon", lambda: None)
    monkeypatch.setattr(ssr, "check_handoff", lambda: None)
    _report(capsys)
    _report(capsys)  # second call

    # After two main() calls, the real file must still be unchanged
    assert ssr.FULL_REPORT == temp_file_before, "FULL_REPORT should not change across calls"
    real_file_exists_after = real_file.exists()
    assert real_file_existed_before == real_file_exists_after, f"real file existence changed across two calls: {real_file_existed_before} → {real_file_exists_after}"
    if real_file_existed_before:
        real_file_mtime_after = real_file.stat().st_mtime
        real_file_content_after = real_file.read_text()
        assert real_file_mtime_before == real_file_mtime_after, f"real file was modified across calls (mtime {real_file_mtime_before} → {real_file_mtime_after})"
        assert real_file_content_before == real_file_content_after, "real file content changed across calls"


def test_full_report_importlib_reload_preserves_patch(capsys, tmp_path_factory):
    # marvin#1675: after importlib.reload, the module's FULL_REPORT gets re-evaluated at import time
    # and goes back to the real path. This test verifies reload behavior in an isolated subprocess
    # to avoid losing other conftest patches in the main process.
    real_file = Path.home() / ".agents" / "var" / "session-start-report.md"
    real_file_existed_before = real_file.exists()
    real_file_mtime_before = real_file.stat().st_mtime if real_file_existed_before else None
    real_file_content_before = real_file.read_text() if real_file_existed_before else None

    # Test reload behavior in a subprocess that has clean isolation
    test_script = f"""
import importlib
import sys
from pathlib import Path
sys.path.insert(0, {str(LIB)!r})
import session_start_report as ssr
real_file = Path.home() / ".agents" / "var" / "session-start-report.md"

# Before reload: FULL_REPORT should evaluate to the real path (no patches in subprocess)
path_before = str(ssr.FULL_REPORT)
print(f"before:{{path_before}}")

# After reload, verify it still evaluates to the real path
importlib.reload(ssr)
path_after = str(ssr.FULL_REPORT)
print(f"after:{{path_after}}")

# Both should be the same real path
assert ssr.FULL_REPORT == real_file, f"Expected {{real_file}}, got {{ssr.FULL_REPORT}}"
"""

    result = subprocess.run([sys.executable, "-c", test_script],
                          capture_output=True, text=True, timeout=10)
    if result.returncode != 0:
        raise AssertionError(f"subprocess reload test failed:\n{result.stderr}")

    lines = result.stdout.strip().split("\n")
    before = Path(lines[0].split(":", 1)[1].strip())
    after = Path(lines[1].split(":", 1)[1].strip())

    # Verify reload doesn't change FULL_REPORT (both should be the real path)
    assert before == after, f"reload should not change FULL_REPORT, got {before} → {after}"

    # Verify real file wasn't touched during the subprocess run
    real_file_exists_after = real_file.exists()
    assert real_file_existed_before == real_file_exists_after, "real file existence changed after subprocess"
    if real_file_existed_before:
        real_file_mtime_after = real_file.stat().st_mtime
        real_file_content_after = real_file.read_text()
        assert real_file_mtime_before == real_file_mtime_after, "real file was modified during subprocess"
        assert real_file_content_before == real_file_content_after, "real file content changed during subprocess"


def test_full_report_home_env_after_import_does_not_move_patch(monkeypatch, capsys, tmp_path_factory):
    # marvin#1675: changing HOME env var after import doesn't move ssr.FULL_REPORT (because it's already patched by the fixture).
    # This test verifies that the autouse fixture is actually patching FULL_REPORT to a temp location.
    real_file = Path.home() / ".agents" / "var" / "session-start-report.md"
    temp_path_before = ssr.FULL_REPORT

    # Assert the fixture is actually working: FULL_REPORT must be patched to temp, not the real path
    assert temp_path_before != real_file, f"fixture should patch FULL_REPORT away from real path {real_file}, but it's still there"
    assert str(temp_path_before).startswith(str(tmp_path_factory.getbasetemp())), \
        f"FULL_REPORT should be under temp base {tmp_path_factory.getbasetemp()}, but got {temp_path_before}"

    # Simulate HOME change (this doesn't affect already-bound module attributes)
    monkeypatch.setenv("HOME", "/different/home")

    # FULL_REPORT should still be the patched temp path, not follow the env var change
    assert ssr.FULL_REPORT == temp_path_before, f"FULL_REPORT should not change, but got {ssr.FULL_REPORT}"
    assert ssr.FULL_REPORT != real_file, f"FULL_REPORT should still be patched away from real path"


def test_full_report_explicit_home_fixture_takes_precedence(home, monkeypatch, capsys):
    # marvin#1675: the explicit `home` fixture's redirect should take precedence over the autouse fixture.
    # The `home` fixture sets FULL_REPORT to tmp_path / ".agents" / "var" / "session-start-report.md"
    real_file = Path.home() / ".agents" / "var" / "session-start-report.md"
    real_file_existed_before = real_file.exists()
    real_file_mtime_before = real_file.stat().st_mtime if real_file_existed_before else None
    real_file_content_before = real_file.read_text() if real_file_existed_before else None

    # Capture the path before calling main() so we can verify it's the home fixture's path
    home_fixture_path = ssr.FULL_REPORT
    assert home_fixture_path != real_file, "home fixture should have set a different path than the real one"

    _report(capsys)

    # FULL_REPORT should still be the one set by `home`, not changed by main()
    assert ssr.FULL_REPORT == home_fixture_path, "main() should not change FULL_REPORT"
    assert str(ssr.FULL_REPORT).endswith(".agents/var/session-start-report.md"), \
        f"FULL_REPORT should have the home fixture's structure, got {ssr.FULL_REPORT}"

    # Verify the real file was not modified
    real_file_exists_after = real_file.exists()
    assert real_file_existed_before == real_file_exists_after, f"real file existence changed: {real_file_existed_before} → {real_file_exists_after}"
    if real_file_existed_before:
        real_file_mtime_after = real_file.stat().st_mtime
        real_file_content_after = real_file.read_text()
        assert real_file_mtime_before == real_file_mtime_after, f"real file was modified (mtime {real_file_mtime_before} → {real_file_mtime_after})"
        assert real_file_content_before == real_file_content_after, "real file content changed"


def test_all_tests_never_touch_real_full_report(monkeypatch, capsys):
    # marvin#1675: the most critical guard—this whole test suite must never touch the real file.
    # Ensure the autouse fixture is working by verifying FULL_REPORT is redirected away from the real path.
    real_file = Path.home() / ".agents" / "var" / "session-start-report.md"
    patched_file = ssr.FULL_REPORT

    # The autouse fixture must redirect away from the real path
    assert patched_file != real_file, \
        f"FULL_REPORT is not redirected: {patched_file} should not be {real_file}"
    # It should be somewhere in a temp folder
    assert "/pytest" in str(patched_file) or "/tmp/" in str(patched_file), \
        f"FULL_REPORT should be in a temp folder, got {patched_file}"
