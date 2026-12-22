"""marvin#826 step 2: the repo's rules run before each commit, not first at merge. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_rule_checks.py -v

The rules (secrets, the instance split in test_instance*.py, the Decisions format) used to fail only in the merge
gate, after the work was done (#767 and #770 each hard-coded the owner and went red there). lib/rule_checks.py runs
them as a pre-commit hook and as CI's "Rules" check. Real temp git repos and real `git commit`; nothing is mocked
except, where named, the rule-test runner.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import decisions_check as dc  # noqa: E402
import rule_checks as rc  # noqa: E402

needs_node = pytest.mark.skipif(not dc.find_node(), reason="node is not installed")
KEY = "sk-ant-" + "a1B2" * 10  # split so this file never matches its own pattern


def _git(repo: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.invalid")
    _git(r, "config", "user.name", "t")
    (r / "config" / "push-guard").mkdir(parents=True)
    (r / "config" / "push-guard" / "patterns.txt").write_text("# shared\nsk-ant-[A-Za-z0-9_-]{30,}\n")
    (r / "config" / "push-guard" / "paths.txt").write_text("(^|/)logs/.*\\.jsonl$\n")
    (r / "README.md").write_text("hi\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "init")
    return r


def _stage(repo: Path, rel: str, text: str) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    _git(repo, "add", rel)


# ── secrets ─────────────────────────────────────────────────────────────────

def test_a_staged_key_is_found_with_its_file_and_line(repo, tmp_path):
    _stage(repo, "lib/x.py", f'ok = 1\nTOKEN = "{KEY}"\n')
    hits = rc.secret_hits(repo, private=tmp_path / "none.txt")
    assert hits == ["lib/x.py:2 matches a secret pattern (config/push-guard/patterns.txt)"]


def test_a_short_test_fake_and_an_unstaged_key_are_not_flagged(repo, tmp_path):
    _stage(repo, "lib/x.py", 'FAKE = "sk-ant-abc123"\n')
    (repo / "lib" / "y.py").write_text(f'T = "{KEY}"\n')  # not staged: not in this commit
    assert rc.secret_hits(repo, private=tmp_path / "none.txt") == []


def test_a_key_already_committed_is_not_flagged_again_only_new_lines_are(repo, tmp_path):
    _stage(repo, "lib/x.py", f'T = "{KEY}"\n')
    _git(repo, "commit", "-q", "--no-verify", "-m", "old")
    _stage(repo, "lib/x.py", f'T = "{KEY}"\nnew = 2\n')
    assert rc.secret_hits(repo, private=tmp_path / "none.txt") == []


def test_the_owners_private_patterns_are_used_and_never_printed(repo, tmp_path):
    private = tmp_path / "private.txt"
    private.write_text("# mine\n555-0199\n")
    _stage(repo, "notes.txt", "call 555-0199\n")
    hits = rc.secret_hits(repo, private=private)
    assert hits == ["notes.txt:1 matches one of your private patterns"]
    assert "555" not in hits[0]


def test_a_forbidden_path_is_refused_even_when_its_content_is_clean(repo, tmp_path):
    _stage(repo, "logs/run.jsonl", "{}\n")
    assert rc.secret_hits(repo, private=tmp_path / "none.txt") == ["logs/run.jsonl: this path may never be committed (config/push-guard/paths.txt)"]


def test_a_repo_without_shared_patterns_still_refuses_transcripts(tmp_path):
    r = tmp_path / "bare"
    r.mkdir()
    _git(r, "init", "-q")
    _stage(r, "chat.transcript", "x\n")
    assert rc.secret_hits(r, private=tmp_path / "none.txt") == ["chat.transcript: this path may never be committed (config/push-guard/paths.txt)"]


# ── the Decisions format ────────────────────────────────────────────────────

BROKEN = "## Decisions\n<!-- marvin:decisions -->\n### : no id here?\n- [ ] only one option\n"
GOOD = "## Decisions\n<!-- marvin:decisions -->\n### pick: Which?\n- [ ] A\n- [ ] B\n"


@needs_node
def test_a_staged_doc_whose_decisions_block_does_not_parse_is_refused(repo):
    _stage(repo, "docs/plan.md", BROKEN)
    probs = rc.decisions_problems(repo, ["docs/plan.md"])
    assert len(probs) == 1 and probs[0].startswith("docs/plan.md: DECISIONS_UNPARSED")


@needs_node
def test_a_doc_that_only_records_a_decision_is_not_an_ask(repo):
    # An ADR's "## Decision" section records what was decided; only a real block must parse.
    _stage(repo, "docs/adr/0001.md", "# ADR\n\n## Decision\n\nWe use X.\n")
    _stage(repo, "docs/good.md", GOOD)
    _stage(repo, "lib/x.py", BROKEN)  # not markdown: not a doc
    assert rc.decisions_problems(repo, ["docs/adr/0001.md", "docs/good.md", "lib/x.py"]) == []


def test_a_deleted_doc_is_not_read(repo):
    assert rc.decisions_problems(repo, ["docs/gone.md"]) == []


# ── the hook as a whole ─────────────────────────────────────────────────────

def test_pre_commit_runs_the_rule_tests_and_refuses_when_they_fail(repo, tmp_path):
    _stage(repo, "lib/x.py", "x = 1\n")
    ran = []
    ok, report = rc.pre_commit(repo, env={}, private=tmp_path / "none.txt",
                               run_tests=lambda r: ran.append(r) or (False, "FAILED test_instance.py::ratchet"))
    assert ran == [repo] and not ok and "ratchet" in report


def test_pre_commit_with_nothing_staged_does_nothing(repo, tmp_path):
    ok, report = rc.pre_commit(repo, env={}, private=tmp_path / "none.txt", run_tests=lambda r: pytest.fail("ran"))
    assert ok


def test_an_auto_sync_commit_skips_the_slow_rules_but_never_the_secret_scan(repo, tmp_path):
    _stage(repo, "lib/x.py", f'T = "{KEY}"\n')
    env = {"MARVIN_COMMIT_KIND": "auto-sync"}
    ok, report = rc.pre_commit(repo, env=env, private=tmp_path / "none.txt", run_tests=lambda r: pytest.fail("ran"))
    assert not ok and "secret" in report


def test_the_rule_tests_are_the_content_rules_and_exist():
    for node in rc.RULE_TESTS:
        path, _, name = node.partition("::")
        assert f"def {name.split('[')[0]}(" in (ROOT / path).read_text(), node
    assert {n.split("::")[0] for n in rc.RULE_TESTS} == {"lib/tests/test_instance.py", "lib/tests/test_instance_move.py"}


def test_a_repo_without_the_rule_tests_passes_that_part(tmp_path):
    assert rc.run_rule_tests(tmp_path) == (True, "no rule tests in this repo")


def test_the_real_rule_tests_pass_here_and_quickly():
    import time
    t = time.monotonic()
    ok, out = rc.run_rule_tests(ROOT)
    assert ok, out
    assert time.monotonic() - t < 60, "a pre-commit hook has to stay fast"


# ── installed: a real `git commit` ──────────────────────────────────────────

def test_install_puts_the_hook_in_and_never_over_someone_elses(repo):
    assert rc.install_hook(repo) == "installed"
    assert rc.install_hook(repo) == "already installed"
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 0\n")
    assert rc.install_hook(repo).startswith("skipped")


def test_a_real_commit_with_a_staged_key_is_refused(repo, tmp_path):
    rc.install_hook(repo)
    _stage(repo, "lib/x.py", f'T = "{KEY}"\n')
    env = {**os.environ, "HOME": str(tmp_path / "home"), "MARVIN_RULES_SKIP_TESTS": "1"}
    r = _git(repo, "commit", "-m", "add key", env=env)
    assert r.returncode != 0 and "lib/x.py:1" in r.stderr
    assert _git(repo, "log", "--oneline").stdout.count("\n") == 1  # still only the first commit
    _stage(repo, "lib/x.py", "T = None\n")
    assert _git(repo, "commit", "-q", "-m", "clean", env=env).returncode == 0


# ── CI's "Rules" check ──────────────────────────────────────────────────────

@needs_node
def test_ci_checks_the_docs_the_branch_changed_since_its_base(repo, tmp_path):
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _stage(repo, "docs/plan.md", BROKEN)
    _git(repo, "commit", "-q", "--no-verify", "-m", "bad doc")
    rc_code, out = rc.ci(repo, base, run_tests=lambda r: (True, ""))
    assert rc_code == 1 and "docs/plan.md: DECISIONS_UNPARSED" in out
    assert rc.ci(repo, "HEAD", run_tests=lambda r: (True, ""))[0] == 0  # nothing changed since HEAD


def test_ci_without_a_base_checks_every_tracked_doc(repo):
    calls = []
    rc.ci(repo, None, run_tests=lambda r: (True, ""), check_docs=lambda r, paths: calls.append(paths) or [])
    assert calls == [["README.md"]]


def test_the_rules_check_is_on_the_required_list():
    import required_checks
    rules = next(c for c in required_checks.load(ROOT) if c["id"] == "rules")
    assert rules["command"] == ["python", "lib/rule_checks.py", "ci"] and rules["where"] == "both"


# ── dashboard code style on the lines a PR adds (marvin#1679) ─────────────────────────────────────────────────────────

def _style_run(calls, code=0, out=""):
    def run(argv, cwd):
        calls.append(argv)
        return code, out
    return run


def _dash(repo: Path, rel: str, text: str) -> None:
    _stage(repo, rel, text)
    _git(repo, "commit", "-q", "--no-verify", "-m", rel)


def test_style_runs_only_when_the_branch_changes_dashboard_js(repo):
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _dash(repo, "lib/x.py", "x = 1\n")
    calls = []
    assert rc.style_problems(repo, base, env={}, run=_style_run(calls)) == []
    assert calls == []  # a Python-only PR never starts node


def test_style_ignores_deleted_and_vendored_dashboard_files(repo):
    _dash(repo, "dashboard/src/gone.js", "export const a = 1\n")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "rm", "-q", "dashboard/src/gone.js")
    _git(repo, "commit", "-q", "--no-verify", "-m", "delete")
    _dash(repo, "dashboard/src/vendor/lib.js", 'var a = "x";\n')
    calls = []
    assert rc.style_problems(repo, base, env={}, run=_style_run(calls)) == []
    assert calls == []


def test_style_reports_the_checkers_findings_when_lines_break_it(repo):
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _dash(repo, "dashboard/src/new.jsx", 'export const a = "x";\n')
    (repo / "dashboard/node_modules/eslint").mkdir(parents=True)
    calls = []
    out = rc.style_problems(repo, base, env={}, run=_style_run(calls, 1, "dashboard/src/new.jsx:1 quotes: Strings must use singlequote."))
    assert calls and calls[0][-2:] == ["--base", base]
    assert out and "dashboard/src/new.jsx:1 quotes" in out[0] and "--fix" in out[0]


def test_style_passes_when_the_checker_passes(repo):
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _dash(repo, "dashboard/src/new.js", "export const a = 'x'\n")
    (repo / "dashboard/node_modules/eslint").mkdir(parents=True)
    assert rc.style_problems(repo, base, env={}, run=_style_run([], 0, "ok")) == []


def test_style_with_eslint_missing_in_ci_installs_it_then_checks(repo):
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _dash(repo, "dashboard/src/new.js", "export const a = 'x'\n")
    calls = []

    def run(argv, cwd):
        calls.append(argv)
        if argv[:2] == ["npm", "ci"]:
            (repo / "dashboard/node_modules/eslint").mkdir(parents=True)
        return 0, ""
    assert rc.style_problems(repo, base, env={"CI": "true"}, run=run) == []
    assert calls[0][:2] == ["npm", "ci"] and calls[1][:2] == ["node", "dashboard/scripts/style_check.mjs"]


def test_style_with_eslint_missing_fails_in_ci_and_never_silently_passes(repo):
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _dash(repo, "dashboard/src/new.js", "export const a = 'x'\n")
    for env in ({"MARVIN_REQUIRE_TOOLS": "1"}, {"CI": "true"}):
        calls = []
        out = rc.style_problems(repo, base, env=env, run=_style_run(calls, 1, "npm ERR! network"))
        assert [c[:2] for c in calls] == [["npm", "ci"]]  # tried to install, never ran the checker without eslint
        assert out and "eslint" in out[0] and "not installed" in out[0] and "npm ERR! network" in out[0]


def test_style_with_eslint_missing_locally_is_a_note_not_a_failure(repo, capsys):
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _dash(repo, "dashboard/src/new.js", "export const a = 'x'\n")
    assert rc.style_problems(repo, base, env={}, run=_style_run([])) == []
    assert "skipped" in capsys.readouterr().err


def test_style_without_a_base_judges_nothing(repo):
    _dash(repo, "dashboard/src/new.js", 'var a = "x";\n')
    calls = []
    assert rc.style_problems(repo, None, env={"MARVIN_REQUIRE_TOOLS": "1"}, run=_style_run(calls)) == []
    assert calls == []  # main or a local run: no "added" lines, so old files never fail


def test_ci_includes_the_style_findings(repo, monkeypatch):
    monkeypatch.setattr(rc, "style_problems", lambda r, b, **k: ["style: dashboard/src/a.js:1 semi"])
    code, out = rc.ci(repo, "HEAD", run_tests=lambda r: (True, ""))
    assert code == 1 and "style: dashboard/src/a.js:1 semi" in out


def test_the_real_checker_judges_added_lines_end_to_end(repo):
    eslint = ROOT / "dashboard" / "node_modules" / "eslint"
    if not eslint.exists():
        pytest.skip("dashboard/node_modules is not installed here")
    import shutil
    (repo / "dashboard").mkdir(exist_ok=True)
    shutil.copytree(ROOT / "dashboard" / "scripts", repo / "dashboard" / "scripts")
    shutil.copy(ROOT / "dashboard" / "eslint.style.config.mjs", repo / "dashboard")
    (repo / "dashboard" / "package.json").write_text('{"type": "module"}\n')
    os.symlink(ROOT / "dashboard" / "node_modules", repo / "dashboard" / "node_modules")
    (repo / ".gitignore").write_text("node_modules\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-verify", "-m", "checker")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _dash(repo, "dashboard/src/bad.js", 'export const a = "x";\n')
    out = rc.style_problems(repo, base, env={})
    assert out and "dashboard/src/bad.js:1 quotes" in out[0] and "dashboard/src/bad.js:1 semi" in out[0]


# ── timing_hits ────────────────────────────────────────────────────────────

BARE = "import time\n\ndef test_x():\n    time.sleep(2)\n"          # the bare sleep is line 4
POLLER = """import time
def wait_for_something(check):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.05)
"""


def _pre(repo, tmp_path, env=None):
    return rc.pre_commit(repo, env=env or {}, private=tmp_path / "none.txt", run_tests=lambda r: (True, ""))


def test_pre_commit_flags_a_bare_sleep_it_adds_with_its_file_and_line(repo, tmp_path):
    _stage(repo, "lib/tests/test_new.py", BARE)
    ok, report = _pre(repo, tmp_path)
    assert not ok and "timing: lib/tests/test_new.py:4: bare time.sleep() statement" in report


def test_editing_an_old_sleep_line_makes_it_an_added_line_and_it_is_flagged(repo, tmp_path):
    """Touching the line is the moment to fix it: an edited bare sleep is new code."""
    _stage(repo, "lib/tests/test_x.py", BARE)
    _git(repo, "commit", "-q", "--no-verify", "-m", "old")
    _stage(repo, "lib/tests/test_x.py", BARE.replace("time.sleep(2)", "time.sleep(3)"))
    ok, report = _pre(repo, tmp_path)
    assert not ok and "lib/tests/test_x.py:4: bare time.sleep()" in report


def test_untouched_old_sleep_is_grandfathered_and_a_new_one_is_caught(repo, tmp_path):
    _stage(repo, "lib/tests/test_x.py", BARE)
    _git(repo, "commit", "-q", "--no-verify", "-m", "old")
    _stage(repo, "lib/tests/test_x.py", BARE + "\n\ndef test_y():\n    pass\n")
    assert _pre(repo, tmp_path) == (True, "rules pass")
    _stage(repo, "lib/tests/test_x.py", BARE + "\n\ndef test_y():\n    time.sleep(1)\n")
    ok, report = _pre(repo, tmp_path)
    assert not ok
    assert "lib/tests/test_x.py:8: bare time.sleep()" in report and "test_x.py:4:" not in report


# ── a merge: only what neither side already had is new ──────────────────────

def _conflicted_merge(repo, main_adds: dict, resolution: str) -> None:
    """A branch and main both change README.md; main also adds `main_adds`. Left mid-merge with README resolved."""
    _git(repo, "checkout", "-q", "-b", "work")
    _stage(repo, "README.md", "branch\n")
    _git(repo, "commit", "-q", "--no-verify", "-m", "branch side")
    _git(repo, "checkout", "-q", "main")
    _stage(repo, "README.md", "main\n")
    for rel, text in main_adds.items():
        _stage(repo, rel, text)
    _git(repo, "commit", "-q", "--no-verify", "-m", "main side")
    _git(repo, "checkout", "-q", "work")
    assert _git(repo, "merge", "main").returncode != 0      # a real conflict: git stops, so the hook runs on commit
    _stage(repo, "README.md", resolution)


def test_a_merge_is_not_blamed_for_sleeps_main_already_had(repo, tmp_path):
    _conflicted_merge(repo, {"lib/tests/test_mains.py": BARE}, "branch\nmain\n")
    assert _pre(repo, tmp_path) == (True, "rules pass")


def test_a_sleep_written_while_resolving_a_merge_is_still_caught(repo, tmp_path):
    _conflicted_merge(repo, {"lib/tests/test_mains.py": BARE}, "branch\nmain\n")
    _stage(repo, "lib/tests/test_mains.py", BARE + "\n\ndef test_y():\n    time.sleep(1)\n")
    _stage(repo, "lib/tests/test_mine.py", BARE)
    ok, report = _pre(repo, tmp_path)
    assert not ok
    assert "test_mains.py:8:" in report and "test_mine.py:4:" in report and "test_mains.py:4:" not in report


def test_a_merge_never_loosens_the_secret_scan(repo, tmp_path):
    _conflicted_merge(repo, {"notes.txt": KEY + "\n"}, "branch\nmain\n")
    ok, report = _pre(repo, tmp_path)
    assert not ok and "secret: notes.txt:1" in report


def test_an_unreadable_merge_head_judges_every_line(repo, tmp_path):
    _stage(repo, "lib/tests/test_new.py", BARE)
    (repo / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\nnot a commit\n")
    ok, report = _pre(repo, tmp_path)
    assert not ok and "test_new.py:4:" in report


def test_pre_commit_judges_the_staged_file_not_the_working_tree(repo, tmp_path):
    """A partly staged file: the commit holds the sleep at line 4 even though the working copy moved and removed it."""
    _stage(repo, "lib/tests/test_p.py", BARE)
    (repo / "lib/tests/test_p.py").write_text("# a\n# b\n# c\n" + BARE.replace("time.sleep(2)", "pass"))
    ok, report = _pre(repo, tmp_path)
    assert not ok and "lib/tests/test_p.py:4: bare time.sleep()" in report

    # and the other way: a clean staged file with an unstaged sleep commits clean
    _stage(repo, "lib/tests/test_p.py", BARE.replace("time.sleep(2)", "pass"))
    (repo / "lib/tests/test_p.py").write_text(BARE)
    assert _pre(repo, tmp_path) == (True, "rules pass")


def test_ci_with_base_flags_only_lines_added_since_base(repo):
    _stage(repo, "lib/tests/test_old.py", BARE)
    _git(repo, "commit", "-q", "--no-verify", "-m", "history")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _stage(repo, "lib/tests/test_new.py", BARE)
    _git(repo, "commit", "-q", "--no-verify", "-m", "feature")
    code, out = rc.ci(repo, base, run_tests=lambda r: (True, ""), check_docs=lambda r, p: [])
    assert code == 1 and "timing: lib/tests/test_new.py:4: bare time.sleep()" in out
    assert "test_old.py" not in out


def _pr_merge_ref(repo, pr_file):
    """What GitHub checks out for a PR: main's tip with the PR merged in, while its base is an older main."""
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "checkout", "-q", "-b", "pr")
    _stage(repo, pr_file, BARE)
    _git(repo, "commit", "-q", "--no-verify", "-m", "the PR")
    _git(repo, "checkout", "-q", "main")
    _stage(repo, "lib/tests/test_mains.py", BARE)
    _git(repo, "commit", "-q", "--no-verify", "-m", "main moved on")
    _git(repo, "checkout", "-q", "--detach")
    _git(repo, "merge", "-q", "--no-ff", "--no-edit", "pr")
    return base


def test_ci_never_blames_a_waiting_pr_for_what_main_did_meanwhile(repo):
    base = rc.ci_base(repo, _pr_merge_ref(repo, "lib/tests/test_pr.py"), {"GITHUB_REF": "refs/pull/7/merge"})
    code, out = rc.ci(repo, base, run_tests=lambda r: (True, ""), check_docs=lambda r, p: [])
    assert "test_mains.py" not in out
    assert code == 1 and "timing: lib/tests/test_pr.py:4:" in out       # the PR's own sleep is still caught


def test_ci_base_changes_only_for_githubs_pr_merge_commit(repo):
    base = _pr_merge_ref(repo, "lib/tests/test_pr.py")
    for env in ({}, {"GITHUB_REF": "refs/heads/main"}, {"GITHUB_REF": "refs/pull/7/head"}, {"GITHUB_REF": "refs/heads/refs/pull/7/merge"}):
        assert rc.ci_base(repo, base, env) == base, env
    on_pr = {"GITHUB_REF": "refs/pull/7/merge"}
    assert rc.ci_base(repo, None, on_pr) is None
    _git(repo, "checkout", "-q", "pr")                                  # HEAD isn't a merge: nothing to read main from
    assert rc.ci_base(repo, base, on_pr) == base


def test_ci_with_base_reads_the_commit_not_the_working_tree(repo):
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _stage(repo, "lib/tests/test_new.py", BARE)
    _git(repo, "commit", "-q", "--no-verify", "-m", "feature")
    (repo / "lib/tests/test_new.py").write_text(BARE.replace("time.sleep(2)", "pass"))
    code, out = rc.ci(repo, base, run_tests=lambda r: (True, ""), check_docs=lambda r, p: [])
    assert code == 1 and "test_new.py:4:" in out


def test_ci_with_base_exempts_a_polling_loop_while_still_catching_a_bare_sleep(repo):
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _stage(repo, "lib/tests/test_poller.py", POLLER)
    _stage(repo, "lib/tests/test_new.py", BARE)
    _git(repo, "commit", "-q", "--no-verify", "-m", "feature")
    code, out = rc.ci(repo, base, run_tests=lambda r: (True, ""), check_docs=lambda r, p: [])
    assert code == 1 and "test_new.py:4:" in out and "test_poller" not in out


def test_ci_without_base_judges_no_timing_so_old_sleeps_never_fail_a_run(repo):
    """No base: nothing is "added". The rule grandfathers the sleeps main already has (a whole-file scan found 354)."""
    _stage(repo, "lib/tests/test_old.py", BARE)
    _git(repo, "commit", "-q", "--no-verify", "-m", "history")
    assert rc.ci(repo, None, run_tests=lambda r: (True, ""), check_docs=lambda r, p: []) == (0, "rules pass")


def test_pre_commit_with_auto_sync_skips_timing_check(repo, tmp_path):
    _stage(repo, "lib/tests/test_bad.py", BARE)
    assert "timing:" in _pre(repo, tmp_path)[1]  # the check is live for an ordinary commit
    assert _pre(repo, tmp_path, env={"MARVIN_COMMIT_KIND": "auto-sync"}) == (True, "rules pass")


def test_a_hit_with_no_line_number_is_reported_as_a_checker_bug_not_kept_or_dropped(repo, monkeypatch):
    monkeypatch.setattr(rc.timing_check, "check_python_code", lambda code, p, read_file=None: ["lib/x.py:4: odd"])
    hits = rc.timing_hits(repo, [("lib/tests/test_a.py", 4, "")], read_file=lambda p: "x = 1\n")
    assert hits == ["lib/tests/test_a.py: timing_check gave an unnumbered hit ('lib/x.py:4: odd'); fix lib/timing_check.py"]


def test_numbered_hits_off_the_added_lines_are_dropped_and_on_them_kept(repo, monkeypatch):
    monkeypatch.setattr(rc.timing_check, "check_python_code", lambda code, p, read_file=None: ["3: a", "4: b", "5: c"])
    hits = rc.timing_hits(repo, [("lib/tests/test_a.py", 4, ""), ("lib/tests/test_a.py", 6, "")], read_file=lambda p: "x")
    assert hits == ["lib/tests/test_a.py:4: b"]


def test_js_test_files_are_checked_and_other_files_are_not(repo):
    js = "it('x', () => {\n  setTimeout(done, 100)\n})\n"
    read = {"dashboard/test/a.test.js": js, "dashboard/src/a.js": js, "README.md": "time.sleep(2)\n"}.get
    hits = rc.timing_hits(repo, [("dashboard/test/a.test.js", 2, ""), ("dashboard/src/a.js", 2, ""), ("README.md", 1, "")],
                          read_file=read)
    assert len(hits) == 1 and hits[0].startswith("dashboard/test/a.test.js:2: setTimeout")


def test_unreadable_or_unparseable_files_are_skipped_not_crashed_on(repo):
    def read(p):
        if p.endswith("gone.py"):
            raise OSError("permission denied")
        return "def broken(:\n" if p.endswith("bad.py") else None
    added = [("lib/tests/test_gone.py", 1, ""), ("lib/tests/test_bad.py", 1, ""), ("lib/tests/test_none.py", 1, "")]
    assert rc.timing_hits(repo, added, read_file=read) == []


def test_concurrent_pre_commit_calls_do_not_cross_contaminate(tmp_path):
    """Two pre_commit() runs at once, each with a different bad file staged, report only their own."""
    import threading
    results = {}

    def make_repo_and_check(key):
        r = tmp_path / key
        r.mkdir()
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"]):
            _git(r, *args)
        (r / "config" / "push-guard").mkdir(parents=True)
        (r / "config" / "push-guard" / "patterns.txt").write_text("")
        _stage(r, f"lib/tests/test_{key}.py", BARE)
        results[key] = rc.pre_commit(r, env={}, private=tmp_path / "none.txt", run_tests=lambda _r: (True, ""))

    threads = [threading.Thread(target=make_repo_and_check, args=(k,)) for k in ("one", "two")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for mine, theirs in (("one", "two"), ("two", "one")):
        ok, report = results[mine]
        assert not ok and f"test_{mine}.py:4:" in report and f"test_{theirs}" not in report


def test_the_timing_check_test_files_are_in_rule_files():
    """test_timing_check.py and test_wait_until.py added to RULE_FILES."""
    assert "lib/tests/test_timing_check.py" in rc.RULE_FILES
    assert "lib/tests/test_wait_until.py" in rc.RULE_FILES
    # Verify they exist in the repo
    assert (ROOT / "lib" / "tests" / "test_timing_check.py").exists()
    assert (ROOT / "lib" / "tests" / "test_wait_until.py").exists()
