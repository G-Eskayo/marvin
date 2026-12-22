#!/usr/bin/env python3
"""rule_checks.py — the repo's rules, checked when the code is written, not first at merge (marvin#826 step 2).

Repo rules used to be tests that first ran in the merge gate, after the work was done: #767 and #770 each hard-coded
the owner's name, which lib/tests/test_instance.py forbids, and the gate refused every PR after them. The same rules
now run as a git pre-commit hook and as CI's required "Rules" check:

  secrets     each staged line a commit ADDS, against bin/pre-push-guard's own pattern files
              (config/push-guard/patterns.txt and paths.txt, plus ~/.claude/private-push-patterns.txt if present;
              a private match is reported without echoing the string)
  instance    the content rules in test_instance.py and test_instance_move.py (RULE_TESTS): no hard-coded owner,
              account or machine; the engine never tracks the owner's instance state
  style       the lines a PR adds to dashboard JS/JSX follow the dashboard's code style (marvin#1679): single quotes, no
              semicolons, double quotes in JSX attributes (dashboard/eslint.style.config.mjs, judged by
              dashboard/scripts/style_check.mjs). Only added lines count, so no PR reformats a whole file. CI only:
              it needs a base, and eslint from dashboard/node_modules (installed in CI; a failed install fails the check).
  decisions   a doc with a <!-- marvin:decisions --> block must parse as the dashboard parses it
              (docs/agents/decisions-format.md). Only a real block is judged: an ADR's "## Decision" section
              records a decision, it doesn't ask one.

Auto-sync commits (MARVIN_COMMIT_KIND=auto-sync) skip the rule tests and the Decisions check, which judge work, not
sweeps, but never the secret scan. MARVIN_RULES_SKIP_TESTS=1 skips the rule tests only. `git commit --no-verify`
skips the hook; CI's Rules check and the pre-push guard still run.

    rule_checks.py pre-commit          the hook: check what is staged
    rule_checks.py ci                  CI's Rules check: docs changed since $MARVIN_BASE (all docs without it),
                                       plus the whole rule test files
    rule_checks.py install [repo]      put the hook in <repo>'s git hooks (never over a different pre-commit hook)
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decisions_check  # noqa: E402
import timing_check  # noqa: E402

MARK = "# marvin-rule-checks (marvin#826)"
PRIVATE = Path.home() / ".claude" / "private-push-patterns.txt"
DEFAULT_PATHS = r"(^|/)logs/.*\.jsonl$|\.transcript$"  # as bin/pre-push-guard: a repo without paths.txt still refuses
# The content rules: what judges the repo's files, not instance.py's behaviour. Fast (~2 s), so they run per commit.
RULE_TESTS = [
    "lib/tests/test_instance.py::test_no_new_engine_file_hard_codes_an_owner_account_or_machine",
    "lib/tests/test_instance.py::test_the_grandfathered_list_only_shrinks",
    "lib/tests/test_instance.py::test_the_engine_never_tracks_the_instance_dir",
    "lib/tests/test_instance_move.py::test_the_engine_no_longer_tracks_the_owners_state",
    "lib/tests/test_instance_move.py::test_a_stale_writer_cannot_put_it_back",
]
# CI's Rules check runs these files whole: the rules and the checkers' own tests.
RULE_FILES = ["lib/tests/test_instance.py", "lib/tests/test_instance_move.py", "lib/tests/test_decisions_check.py",
              "lib/tests/test_rule_checks.py", "lib/tests/test_timing_check.py", "lib/tests/test_wait_until.py"]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=60).stdout


def _patterns(path: Path) -> list[re.Pattern]:
    out = []
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        if line.strip() and not line.lstrip().startswith("#"):
            try:
                out.append(re.compile(line))
            except re.error:
                continue  # an ERE Python can't read: bin/pre-push-guard still applies it at push
    return out


def _added_lines(repo: Path, base: str | None = None, against: tuple[str, ...] = ()) -> list[tuple[str, int, str]]:
    """(path, line number, text) for each line the staged changes add.

    If base is None, use --cached (pre-commit), compared with HEAD or with `against`. Otherwise use base..HEAD (CI).
    """
    out, path, n = [], None, 0
    if base:
        args = ["diff", "-U0", "--no-color", "--no-ext-diff", "--diff-filter=ACMR", base, "HEAD"]
    else:
        args = ["diff", "--cached", "-U0", "--no-color", "--no-ext-diff", "--diff-filter=ACMR", *against]

    for line in _git(repo, *args).splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            n = int(m.group(1)) if m else 0
        elif line.startswith("+") and path:
            out.append((path, n, line[1:]))
            n += 1
    return out


def _new_lines(repo: Path) -> list[tuple[str, int, str]]:
    """The staged lines this commit really writes. While a conflicted merge is being committed, "added since HEAD" is
    everything the other branch did, so main's old sleeps were blamed on whoever resolved the conflict and no such
    merge could be committed. A line is new only if no side of the merge had it. A merge head git can't read clears
    nothing. For the timing rule only: the secret scan still reads every added line."""
    added = _added_lines(repo)
    where = _git(repo, "rev-parse", "--git-path", "MERGE_HEAD").strip()
    try:
        heads = (Path(repo) / where).read_text().split() if where else []
    except OSError:
        return added          # not merging
    for head in heads:
        if _git(repo, "rev-parse", "--verify", "--quiet", f"{head}^{{commit}}").strip():
            since = {(path, n) for path, n, _ in _added_lines(repo, against=(head,))}
            added = [line for line in added if line[:2] in since]
    return added


def secret_hits(repo: Path, private: Path = PRIVATE) -> list[str]:
    repo = Path(repo)
    guard = repo / "config" / "push-guard"
    shared, mine = _patterns(guard / "patterns.txt"), _patterns(private)
    paths = _patterns(guard / "paths.txt") or [re.compile(DEFAULT_PATHS)]
    hits = []
    for p in _git(repo, "diff", "--cached", "--name-only", "--diff-filter=ACR").splitlines():
        if any(r.search(p) for r in paths):
            hits.append(f"{p}: this path may never be committed (config/push-guard/paths.txt)")
    for path, n, text in _added_lines(repo):
        if any(r.search(text) for r in shared):
            hits.append(f"{path}:{n} matches a secret pattern (config/push-guard/patterns.txt)")
        elif any(r.search(text) for r in mine):
            hits.append(f"{path}:{n} matches one of your private patterns")  # never echo the string itself
    return hits


_HIT_LINE = re.compile(r"^(\d+): ")


def _blob_reader(repo: Path, rev: str):
    """Read a file as `rev` has it: ":" is the index (what a commit will hold), "HEAD" the commit under test. The
    working tree can differ from both (a partly staged file), and its line numbers wouldn't match the diff's."""
    def read(path: str) -> str | None:
        r = subprocess.run(["git", "-C", str(repo), "show", f"{rev}:{path}"], capture_output=True, text=True,
                           errors="replace")
        return r.stdout if r.returncode == 0 else None
    return read


def timing_hits(repo: Path, added_lines: list[tuple[str, int, str]], read_file=None) -> list[str]:
    """Timing anti-patterns (lib/timing_check.py) on the lines being added, never on a file's untouched old lines.

    `read_file(path)` gives the file as it will be: the staged blob in pre-commit, HEAD's in CI. timing_check
    numbers each hit "<line>: <what>"; a hit not in that form is a checker bug, reported as one rather than kept or
    dropped silently.
    """
    read_file = read_file or _blob_reader(repo, "HEAD")
    by_file: dict[str, set[int]] = {}
    for path, lineno, _text in added_lines:
        by_file.setdefault(path, set()).add(lineno)
    hits = []
    for path, added in by_file.items():
        if path.endswith(".py"):
            check = lambda code, p: timing_check.check_python_code(code, p, read_file=read_file)
        elif path.endswith((".test.js", ".test.jsx")):
            check = timing_check.check_javascript_code
        else:
            continue
        try:
            code = read_file(path)
            file_hits = check(code, path) if code else []
        except (OSError, SyntaxError):
            continue  # unreadable or unparseable: fails open per file, like decisions_check
        for hit in file_hits:
            m = _HIT_LINE.match(hit)
            if not m:
                hits.append(f"{path}: timing_check gave an unnumbered hit ({hit!r}); fix lib/timing_check.py")
            elif int(m.group(1)) in added:
                hits.append(f"{path}:{hit}")
    return hits


def decisions_problems(repo: Path, paths: list[str], refusal=decisions_check.refusal) -> list[str]:
    out = []
    for p in paths:
        if not p.endswith(".md"):
            continue
        try:
            text = (Path(repo) / p).read_text(errors="replace")
        except OSError:
            continue  # deleted in this change
        if "<!-- marvin:decisions -->" not in text:
            continue
        why = refusal(text)
        if why and why.startswith("DECISIONS_UNPARSED"):
            out.append(f"{p}: {why}")
    return out


def run_rule_tests(repo: Path, full: bool = False) -> tuple[bool, str]:
    repo = Path(repo)
    nodes = [n for n in (RULE_FILES if full else RULE_TESTS) if (repo / n.split("::")[0]).is_file()]
    if not nodes:
        return True, "no rule tests in this repo"
    import cleanup_sweep
    with cleanup_sweep.disposable_basetemp() as basetemp_args:
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *nodes, *basetemp_args], cwd=repo,
                           capture_output=True, text=True, timeout=300)
    return p.returncode == 0, (p.stdout + p.stderr)[-4000:]


def pre_commit(repo: Path, env=os.environ, private: Path = PRIVATE, run_tests=run_rule_tests) -> tuple[bool, str]:
    repo = Path(repo)
    staged = _git(repo, "diff", "--cached", "--name-only", "--diff-filter=ACMR").splitlines()
    if not staged:
        return True, "nothing staged"
    problems = [f"secret: {h}" for h in secret_hits(repo, private)]
    if env.get("MARVIN_COMMIT_KIND") != "auto-sync":
        problems += [f"timing: {t}" for t in timing_hits(repo, _new_lines(repo), read_file=_blob_reader(repo, ""))]
        problems += [f"decisions: {d}" for d in decisions_problems(repo, staged)]
        if env.get("MARVIN_RULES_SKIP_TESTS") != "1":
            ok, out = run_tests(repo)
            if not ok:
                problems.append(f"rule tests failed:\n{out}")
    return not problems, "\n".join(problems) or "rules pass"


STYLE_JS = re.compile(r"^dashboard/.*\.(js|jsx|mjs)$")
STYLE_NEVER = re.compile(r"^dashboard/(src/vendor|dist|out|node_modules|coverage)/")


def _run_node(argv: list[str], cwd: Path) -> tuple[int, str]:
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=300)
    return p.returncode, (p.stdout + p.stderr).strip()


def style_problems(repo: Path, base: str | None, env=os.environ, run=_run_node) -> list[str]:
    """The dashboard style on the lines this branch adds since `base`. No base (main, a local run): nothing to judge."""
    repo = Path(repo)
    if not base:
        return []
    changed = _git(repo, "diff", "--name-only", "--diff-filter=ACMR", f"{base}...HEAD", "--", "dashboard").splitlines()
    if not [p for p in changed if STYLE_JS.match(p) and not STYLE_NEVER.match(p)]:
        return []
    eslint = repo / "dashboard" / "node_modules" / "eslint"
    if not eslint.exists():
        why = "style: eslint is not installed in dashboard/node_modules (run `npm ci` in dashboard/)"
        # CI (GitHub sets CI=true) installs it here, since the Rules job doesn't; the merge gate already installs
        # dashboard/node_modules for any PR that touches the dashboard. A failed install fails the check, never skips it.
        if env.get("MARVIN_REQUIRE_TOOLS") != "1" and env.get("CI") != "true":
            sys.stderr.write(f"{why}; style check skipped here, CI still runs it\n")
            return []
        code, out = run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], repo / "dashboard")
        if not eslint.exists():
            return [f"{why}, and this run requires it (CI or MARVIN_REQUIRE_TOOLS=1); npm ci said:\n{out[-1500:]}"]
    code, out = run(["node", "dashboard/scripts/style_check.mjs", "--base", base], repo)
    if code == 0:
        return []
    return [f"style: the lines this branch adds to dashboard JS/JSX break the dashboard style "
            f"(fix with: node dashboard/scripts/style_check.mjs --fix --base {base}):\n{out[-4000:]}"]


def ci_base(repo: Path, base: str | None, env=os.environ) -> str | None:
    """What a PR's changes are measured from in CI. GitHub checks out the PR merged into today's main (HEAD's first
    parent), but the base it names can be a week-old main: measured from that, everything main did meanwhile looked
    like the PR's, and each PR that had waited failed on main's old sleeps (2026-12-21, eight at once)."""
    if not base or not re.fullmatch(r"refs/pull/\d+/merge", env.get("GITHUB_REF") or ""):
        return base
    parents = _git(repo, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:]
    return parents[0] if len(parents) == 2 else base


def ci(repo: Path, base: str | None, run_tests=lambda r: run_rule_tests(r, full=True),
       check_docs=decisions_problems) -> tuple[int, str]:
    repo = Path(repo)
    if base:
        paths = _git(repo, "diff", "--name-only", "--diff-filter=ACMR", base, "HEAD").splitlines()
        added = _added_lines(repo, base)
    else:
        paths = _git(repo, "ls-files").splitlines()
        # No base (a run by hand, a new branch's first push): no lines are "added", so the timing rule judges nothing,
        # as style_problems does. A whole-file scan would fail on the old sleeps main still has (354 in 93 test files
        # on 2026-12-14), which this rule grandfathers: it stops new ones.
        added = []

    problems = list(check_docs(repo, [p for p in paths if p.endswith(".md")]))
    problems += style_problems(repo, base)
    problems += [f"timing: {t}" for t in timing_hits(repo, added)]

    ok, out = run_tests(repo)
    if not ok:
        problems.append(f"rule tests failed:\n{out}")
    return (1 if problems else 0), "\n".join(problems) or "rules pass"


def _hook_text() -> str:
    return (f"#!/bin/sh\n{MARK}\n# Installed by lib/rule_checks.py; see that file. Remove this file to switch it off.\n"
            f'exec "{sys.executable}" "{Path(__file__).resolve()}" pre-commit\n')


def install_hook(repo: Path, force: bool = False) -> str:
    gitdir = Path(_git(Path(repo), "rev-parse", "--git-common-dir").strip())
    gitdir = gitdir if gitdir.is_absolute() else Path(repo) / gitdir
    hook = gitdir / "hooks" / "pre-commit"
    if hook.exists():
        current = hook.read_text(errors="replace")
        if MARK not in current and not force:
            return "skipped: a different pre-commit hook is already installed"
        if current == _hook_text():
            return "already installed"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(_hook_text())
    hook.chmod(0o755)
    return "installed"


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "pre-commit":
        try:
            ok, report = pre_commit(Path.cwd())
        except Exception as e:  # noqa: BLE001 -- a broken check says so; CI's Rules check still runs
            sys.stderr.write(f"rule checks could not run ({e}); committing anyway. CI's Rules check still applies.\n")
            return 0
        if not ok:
            sys.stderr.write(f"commit refused by the repo's rules (lib/rule_checks.py, marvin#826):\n{report}\n")
            return 1
        return 0
    if cmd == "ci":
        code, report = ci(Path.cwd(), ci_base(Path.cwd(), os.environ.get("MARVIN_BASE") or None))
        print(report)
        return code
    if cmd == "install":
        print(install_hook(Path(argv[1]) if len(argv) > 1 else Path.home() / ".agents"))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
