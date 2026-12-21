"""lib/timing_check.py: detect bare sleep/setTimeout/hard-coded wall-clock in test files."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import timing_check as tc


def test_bare_time_sleep_as_statement_flagged():
    """time.sleep(2) as a bare statement (not in while/for) → flagged, names wait_until."""
    code = "def test_x():\n    time.sleep(2)\n    assert True\n"
    hits = tc.check_python_code(code, "test_foo.py", read_file=lambda p: code)
    assert len(hits) == 1
    assert "sleep" in hits[0] and "wait_until" in hits[0]


def test_bare_time_sleep_inside_while_loop_not_flagged():
    """time.sleep(0.05) inside while/for loop (polling shape) → not flagged."""
    code = "def test_x():\n    while True:\n        if cond():\n            break\n        time.sleep(0.05)\n"
    hits = tc.check_python_code(code, "test_foo.py", read_file=lambda p: code)
    assert len(hits) == 0


def test_aliased_import_sleep_bare_call_flagged():
    """from time import sleep as nap; nap(2) bare → flagged."""
    code = "from time import sleep as nap\ndef test_x():\n    nap(2)\n"
    hits = tc.check_python_code(code, "test_foo.py", read_file=lambda p: code)
    assert len(hits) == 1 and "nap" in hits[0] or "sleep" in hits[0]


def test_asyncio_sleep_bare_in_async_test_flagged():
    """asyncio.sleep(2) as bare statement in async def test_... → flagged."""
    code = "async def test_x():\n    await asyncio.sleep(2)\n    assert True\n"
    hits = tc.check_python_code(code, "test_foo.py", read_file=lambda p: code)
    assert len(hits) == 1 and "asyncio" in hits[0].lower() or "sleep" in hits[0]


def test_time_sleep_with_variable_not_flagged():
    """time.sleep(n) where n is a variable (configurable backoff) → not flagged."""
    code = "def test_x(timeout=1.0):\n    time.sleep(timeout)\n"
    hits = tc.check_python_code(code, "test_foo.py", read_file=lambda p: code)
    assert len(hits) == 0


def test_javascript_settimeout_in_test_file_flagged():
    """setTimeout(fn, 500) in *.test.js → flagged, names waitUntil."""
    code = "test('something', async () => {\n  setTimeout(() => { done(); }, 500);\n});\n"
    hits = tc.check_javascript_code(code, "foo.test.js")
    assert len(hits) == 1 and "setTimeout" in hits[0] and "waitUntil" in hits[0]


def test_home_cache_literal_in_test_file_flagged():
    """Path.home() / ".cache" or ~/.claude literal string in test file → flagged."""  # timing-ok: a fixture for the home-path rule
    code = 'def test_x():\n    p = Path.home() / ".cache" / "chroma"\n    return p\n'  # timing-ok: a fixture for the home-path rule
    hits = tc.check_python_code(code, "test_foo.py", read_file=lambda p: code)
    assert len(hits) == 1 and (".cache" in hits[0] or "hard-coded" in hits[0].lower())


def test_wallclock_minute_minute_literal_flagged():
    """int(time.time() // 60) or datetime.now().minute in test file → flagged."""
    code = "def test_x():\n    minute = int(time.time() // 60)\n    return minute\n"
    hits = tc.check_python_code(code, "test_foo.py", read_file=lambda p: code)
    assert len(hits) == 1 and ("time" in hits[0] or "minute" in hits[0])


def test_injected_clock_shape_not_flagged():
    """Module-level NOW = 1_800_000_000.0 passed explicitly (like test_gh_budget.py) → not flagged."""
    code = "NOW = 1_800_000_000.0\ndef run_with_now(now):\n    return now\n"
    hits = tc.check_python_code(code, "test_foo.py", read_file=lambda p: code)
    assert len(hits) == 0


def test_time_sleep_in_non_test_file_not_flagged():
    """time.sleep(2) in lib/some_module.py (not a test file) → not flagged."""
    code = "def process():\n    time.sleep(2)\n"
    hits = tc.check_python_code(code, "lib/some_module.py", read_file=lambda p: code)
    assert len(hits) == 0


def test_timing_ok_marker_not_refused():
    """# timing-ok: reason on the flagged line → not refused, reason in report."""
    code = "def test_x():\n    time.sleep(2)  # timing-ok: testing real 2s debounce\n"
    hits = tc.check_python_code(code, "test_foo.py", read_file=lambda p: code)
    assert len(hits) == 0  # exempted by marker


def test_javascript_timing_ok_marker():
    """// timing-ok: reason in JS test file → not refused."""
    code = "test('wait', () => {\n  setTimeout(work, 500);  // timing-ok: testing debounce\n});\n"
    hits = tc.check_javascript_code(code, "foo.test.js")
    assert len(hits) == 0  # exempted by marker


def test_python_syntax_error_does_not_crash():
    """Python file with syntax error in added lines → reported without crashing."""
    code = "def test_x(\n  if True:"  # Syntax error
    hits = tc.check_python_code(code, "test_foo.py", read_file=lambda p: code)
    # Should report parse error or return empty, not crash
    assert isinstance(hits, list)


def test_large_file_no_hang():
    """Single added file of several thousand lines → completes without hanging."""
    lines = ["def test_x():\n    pass\n"] + ["    # comment\n"] * 5000
    code = "".join(lines)
    hits = tc.check_python_code(code, "test_foo.py", read_file=lambda p: code)
    assert isinstance(hits, list)  # Completed


def test_deleted_file_skipped():
    """Path in diff that no longer exists → skipped, no crash."""
    # Simulate by passing a non-existent path
    hits = tc.check_python_code("ignored", "test_gone.py", read_file=lambda p: (
        None if p == "test_gone.py" else "code"
    ))
    # Should handle gracefully
    assert isinstance(hits, list)


# The home-path rule is about the real home: a test that builds its own temp home (the fix the rule recommends) must
# never be flagged for it (review round 2026-12-14: the first regex flagged any ".claude" string, tmp_path's included).



@pytest.mark.parametrize("line", [
    'p = Path.home() / ".claude" / "logs"',  # timing-ok: a fixture for the home-path rule
    'p = Path.home()/".cache"',  # timing-ok: a fixture for the home-path rule
    'p = os.path.expanduser("~/.claude/settings.json")',  # timing-ok: a fixture for the home-path rule
    "p = '~/.cache/chroma'",  # timing-ok: a fixture for the home-path rule
    'subprocess.run(["ls", "~/.claude"])',  # timing-ok: a fixture for the home-path rule
])
def test_the_real_home_is_flagged(line):
    code = f"def test_x():\n    {line}\n"
    hits = tc.check_python_code(code, "lib/tests/test_h.py")
    assert hits == ["2: hard-coded home path (use injected temp home)"]


@pytest.mark.parametrize("line", [
    'log = tmp_path / ".claude" / "logs" / "gh-calls.jsonl"',
    'home = tmp_path / "home"; (home / ".cache").mkdir()',
    'env = {"HOME": str(tmp_path)}; p = Path(env["HOME"]) / ".claude"',
    'assert ".claude" in str(p)',
    'p = Path.home() / ".claude"  # timing-ok: reads the real settings on purpose',
])
def test_a_temp_home_or_a_marked_line_is_not_flagged(line):
    code = f"def test_x():\n    {line}\n"
    assert tc.check_python_code(code, "lib/tests/test_h.py") == []
