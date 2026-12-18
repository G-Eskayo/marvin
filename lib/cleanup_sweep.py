#!/usr/bin/env python3
"""Daily cleanup sweep for the MR pipeline (G-Eskayo/marvin#9), same shape
as cron_health.py -- silent failure is the recurring real problem in this
codebase, so every run writes what it did to OUTPUT_PATH. Scheduled daily on
every machine from config/jobs/cleanup-sweep.json (launchd on the Macs, a systemd
timer on mac-mini-2012; lib/job_units.py, marvin#911).

Two independent sweeps:

- **Stale claims**: a `claimed:*` issue whose `updatedAt` hasn't moved in
  over STALE_THRESHOLD_HOURS (a machine crashed, slept, or stalled) gets
  released via ticket_claim.release() -- the existing primitive, not new
  release machinery.
- **Resolved worktrees**: every worktree under sandbox_orchestration's
  WORKTREES_ROOT, for every project (the repo is read from the worktree's own
  clone, not assumed), is decided by decide_worktree(): removed once its PR is
  merged or closed, or when it is an empty attempt (no PR, no commits, no
  changes) older than EMPTY_MIN_AGE_HOURS whose issue is not claimed; kept
  while its PR is open or its ticket is running; and reported for a person to
  look at when it holds uncommitted work or commits with no PR. Found
  2026-10-06: nothing removed a resolved ticket's worktree (run_ticket never
  did, and this sweep was never scheduled and only knew G-Eskayo/marvin), so
  39 GiB of them filled the mac-mini to 94%.

- **Builder simulators** (ADR 0065: disposable once their ticket is done): a
  simulator named for a ticket ("Seal-118") is deleted once that number is
  closed in every project, and a leftover screenshot-capture simulator
  ("marvin-<hash>") once it is shut down. Xcode's own devices are never
  touched; anything the sweep can't tie to a ticket is listed for a person.
  Found 2026-10-14: Seal-118 ran for four days after its PR merged.

- **Leftover edits** (#629): a worktree with uncommitted edits or unpushed commits used to be kept as "needs a
  look" forever; nobody looked, and on 2026-10-24 all 43 pipeline worktrees (11.8 GiB) were in that state, with
  9.5 GiB more of helper worktrees under `<repo>/.claude/worktrees` that the sweep didn't know about. Gil's rule:
  back up, then remove. Once idle BACKUP_MIN_AGE_HOURS, with no claim, no open PR and no process inside, every edit
  is committed and pushed to `backup/<branch>-<date>` on origin; only when the remote ref matches is the folder
  removed. A folder with no git record is listed, never deleted.

Removal is lossless by construction: plain `git worktree remove` (never
--force, so git refuses if anything uncommitted or untracked is there) and the
branch is kept, so every commit stays reachable. Ignored build output
(.build, node_modules) is what the removal actually frees.
"""
from __future__ import annotations
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_env  # noqa: E402
import host_os  # noqa: E402
import machine_profile  # noqa: E402
import ticket_claim  # noqa: E402
from sandbox_orchestration import WORKTREES_ROOT  # noqa: E402
import cold_store  # noqa: E402

OUTPUT_PATH = Path.home() / ".claude" / "logs" / "mr-pipeline-sweep.md"
LOCK_PATH = Path.home() / ".claude" / "logs" / "cleanup-sweep.lock"
STALE_THRESHOLD_HOURS = 24
EMPTY_MIN_AGE_HOURS = 24
BACKUP_MIN_AGE_HOURS = 48  # leftover edits untouched this long are backed up and removed (#629)
BACKUP_MAX_FILE_BYTES = 50 * 2**20    # bigger leftovers (a model, a recording) are not committed: they'd grow the
BACKUP_MAX_TOTAL_BYTES = 200 * 2**20  # clone's .git and fail GitHub's 100 MB limit; kept for a person instead
MARVIN_ROOT = Path(__file__).resolve().parent.parent
PUSH_GUARD = MARVIN_ROOT / "bin" / "pre-push-guard"
PUSH_GUARD_SHARED = MARVIN_ROOT / "config" / "push-guard" / "patterns.txt"
HOME = Path.home()  # one seam: tests point it (and WORKTREES_ROOT) at a temp dir (conftest)
AERIAL_SUBPATH = Path("Library") / "Application Support" / "com.apple.wallpaper" / "aerials" / "videos"
ISSUE_NUMBER_RE = re.compile(r"#(\d+)$|^ticket/(\d+)(?:-|$)")  # pipeline/…#N, or ticket/<n>-<slug> (#226)
GITHUB_REPO_RE = re.compile(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$")
# #866: pytest's basetemps ($TMPDIR/pytest-of-<user>/pytest-N) reached 4.9 GB on the Mac mini. None = this Mac's temp
# folders (pytest_temp_roots); tests point it at a temp dir of their own (conftest).
TMP_ROOTS: list[Path] | None = None
PYTEST_TEMP_MIN_AGE_S = 3600
# A disposable basetemp (disposable_basetemp) must NOT start with "pytest-": every plain pytest session prunes that
# prefix to its newest 3, and a name it can't number goes first, so a live run's folder was wiped mid-run.
PYTEST_BASETEMP_RE = re.compile(r"^(?:pytest-\d+|marvin-pytest-[0-9a-f]+)$")

# Every gh call below runs through gh_env (#866): launchd and ssh shells have a locked keychain, so plain gh answered
# 401 and the sweep kept every worktree as "could not check GitHub".


def _default_list_claimed_open_issues() -> list[dict]:
    result = gh_env.run(
        ["gh", "issue", "list", "--repo", ticket_claim.REPO, "--state", "open",
         "--json", "number,labels,updatedAt"],
    )
    issues = json.loads(result.stdout)
    return [
        issue for issue in issues
        if any(label["name"].startswith("claimed:") for label in issue.get("labels", []))
    ]


def _git(path: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=path, capture_output=True, text=True)


def linked_worktrees(clone: Path) -> list[dict]:
    """Linked worktrees of one clone (the main checkout is never listed), from git itself.
    Returns a list of dicts with keys: path, head, branch, prunable."""
    out = _git(clone, "worktree", "list", "--porcelain")
    if out.returncode != 0:
        return []
    items, cur = [], {}
    for line in out.stdout.splitlines() + [""]:
        if not line:
            if cur:
                items.append(cur)
            cur = {}
            continue
        key, _, val = line.partition(" ")
        cur[key] = val or True
    return [{"path": Path(w["worktree"]), "head": w.get("HEAD"), "branch": str(w["branch"]).removeprefix("refs/heads/"),
             "prunable": "prunable" in w}
            for w in items[1:] if isinstance(w.get("branch"), str)]


def has_linked_worktrees(clone: Path) -> bool:
    """The cold mover's safety gate: does this clone have ANY linked worktree, detached-HEAD ones included? Fails
    closed: a `git worktree list` that fails counts as yes. linked_worktrees() lists only branch worktrees (for the
    trimmers), so it can't be this gate: a detached pipeline/bisect worktree would break when its clone is packed
    (#1456 review)."""
    out = _git(clone, "worktree", "list", "--porcelain")
    if out.returncode != 0:
        return True
    return sum(1 for line in out.stdout.splitlines() if line.startswith("worktree ")) > 1


def worktree_roots() -> list[Path]:
    """Where worktrees live: the pipeline's root plus every repo's helper worktrees (`.claude/worktrees` under
    ~/Developer/* and ~/.agents), found on disk so a new repo is covered with no code change (#629)."""
    home = HOME
    roots = [WORKTREES_ROOT, home / ".agents" / ".claude" / "worktrees"]
    dev = home / "Developer"
    if dev.is_dir():
        roots += sorted(d / ".claude" / "worktrees" for d in dev.iterdir() if d.is_dir())
    return [r for r in roots if r.is_dir()]


def _cwds_in_use() -> set[str]:
    """Working directories of every running process (one lsof call), so a worktree a session is inside is left
    alone. lsof missing or failing returns an empty set; the 48 h idle rule still guards live work. lsof is found
    through host_os: /usr/sbin on a Mac, /usr/bin on mac-mini-2012 (marvin#911)."""
    lsof = host_os.lsof_bin()
    if lsof is None:
        return set()
    try:
        out = subprocess.run([lsof, "-n", "-d", "cwd", "-Fn"], capture_output=True, text=True,
                             timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {line[1:] for line in out.splitlines() if line.startswith("n/")}


def _in_use(path: Path, cwds: set[str]) -> bool:
    p = str(Path(path).resolve())
    return any(c == p or c.startswith(p + "/") for c in cwds)


def _default_list_worktrees() -> list[dict]:
    """One dict per git worktree under worktree_roots(): path, branch, the clone
    it belongs to, that clone's GitHub repo (None if not on GitHub), commits
    ahead of origin/main, whether anything is uncommitted, age in hours, and
    whether a process is inside it. A folder git doesn't recognize comes back
    with "broken": True."""
    out = []
    cwds = _cwds_in_use()
    for root in worktree_roots():
        out += _list_root(root, cwds)
    return out


def _list_root(root: Path, cwds: set[str]) -> list[dict]:
    out = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        branch = _git(entry, "branch", "--show-current")
        common = _git(entry, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if common.returncode != 0:
            if (entry / ".git").exists():
                out.append({"path": entry, "broken": True})
            continue
        if branch.returncode != 0 or not branch.stdout.strip():
            continue
        clone = Path(common.stdout.strip()).parent
        url = _git(clone, "remote", "get-url", "origin").stdout.strip()
        match = GITHUB_REPO_RE.search(url)
        ahead = _git(entry, "rev-list", "--count", "origin/main..HEAD").stdout.strip()
        out.append({
            "path": entry,
            "branch": branch.stdout.strip(),
            "clone": clone,
            "repo": match.group(1) if match else None,
            "ahead": int(ahead) if ahead.isdigit() else None,
            "dirty": bool(_git(entry, "status", "--porcelain").stdout.strip()),
            "age_hours": (time.time() - entry.stat().st_mtime) / 3600,
            "in_use": _in_use(entry, cwds),
        })
    return out


def _default_pr_state(repo: str, branch: str) -> str | None:
    """MERGED / CLOSED / OPEN for the newest PR from this branch, None if there is none.
    Raises on a gh failure so an outage never reads as "no PR"."""
    result = gh_env.run(
        ["gh", "pr", "list", "--repo", repo, "--head", branch, "--state", "all",
         "--json", "state", "--jq", ".[0].state"],
    )
    return result.stdout.strip() or None


def _default_is_claimed(repo: str, number: int) -> bool:
    result = gh_env.run(
        ["gh", "issue", "view", str(number), "--repo", repo, "--json", "labels,state"],
    )
    issue = json.loads(result.stdout)
    return issue.get("state") == "OPEN" and any(l["name"].startswith("claimed:") for l in issue.get("labels", []))


def _default_remove_worktree(wt: dict) -> bool:
    """Lossless removal; False when git refuses (something uncommitted or untracked is there)."""
    return _git(Path(wt["clone"]), "worktree", "remove", str(wt["path"])).returncode == 0


def _push_guard_allows(path: Path, head: str, ref: str) -> tuple[bool, str]:
    """ADR 0071 guard on exactly what the backup push would publish, run directly so a repo without the hook
    (clarity-captions) is still checked, always with MARVIN's shared patterns. Returns (allowed, reason)."""
    if not PUSH_GUARD.exists():
        return False, "script is missing"
    env = {**os.environ, "PUSH_GUARD_SHARED": str(PUSH_GUARD_SHARED)}
    r = subprocess.run([str(PUSH_GUARD), "origin"], cwd=path, capture_output=True, text=True, env=env,
                       input=f"HEAD {head} refs/heads/{ref} {'0' * 40}\n")
    if r.returncode == 0:
        return True, ""
    return False, r.stderr.strip() or "matches a push-guard pattern"


def backup_worktree(wt: dict, today: str | None = None,
                    guard: Callable[[Path, str, str], tuple[bool, str]] | None = None) -> tuple[str | None, str]:
    """Commit every leftover edit (ignored build output stays out) and push the worktree's HEAD to
    `backup/<branch>-<today>` on origin. Returns (ref, reason): ref only when origin's copy matches HEAD, with an empty reason;
    otherwise (None, reason_why_it_failed). The push guard runs first (it is the check that matters here); git hooks
    are then skipped (--no-verify), since the guard already ran and the commit hooks are for shipping, not saving."""
    path = Path(wt["path"])
    today = today or datetime.now(timezone.utc).strftime("%Y%m%d")
    ref = f"backup/{wt['branch']}-{today}"
    if _git(path, "add", "-A").returncode != 0:
        return None, "git add failed, couldn't be backed up"
    staged = _git(path, "diff", "--cached", "--name-only", "-z").stdout.split("\0")
    sizes = [(path / f).stat().st_size for f in staged if f and (path / f).is_file()]
    if sizes and (max(sizes) > BACKUP_MAX_FILE_BYTES or sum(sizes) > BACKUP_MAX_TOTAL_BYTES):
        _git(path, "reset", "-q")  # leave the edits exactly as they were
        return None, "leftover edits too large to back up, couldn't be backed up"
    if _git(path, "diff", "--cached", "--quiet").returncode != 0:
        msg = f"WIP backup by the cleanup sweep (#629): leftover edits from {path.name}"
        # core.hooksPath=/dev/null: --no-verify skips pre-commit only; a post-commit hook (marvin's graphify and
        # brain-map rebuild) left a process inside the worktree, so the cold mover refused it as in use.
        commit = _git(path, "-c", "user.name=MARVIN cleanup sweep", "-c", "user.email=marvin@localhost",
                      "-c", "core.hooksPath=/dev/null", "commit", "-q", "--no-verify", "-m", msg)
        if commit.returncode != 0:
            return None, "git commit failed, couldn't be backed up"
    head = _git(path, "rev-parse", "HEAD").stdout.strip()
    allowed, guard_reason = (guard or _push_guard_allows)(path, head, ref)
    if not allowed:
        return None, f"push guard: {guard_reason}"
    push_result = _git(path, "push", "-q", "--no-verify", "origin", f"HEAD:refs/heads/{ref}")
    if push_result.returncode != 0:
        push_stderr = push_result.stderr.strip() or "(no details)"
        return None, f"git push failed, couldn't be backed up: {push_stderr[-200:]}"
    remote = _git(path, "ls-remote", "origin", f"refs/heads/{ref}").stdout.split()
    if not (head and remote and remote[0] == head):
        return None, "remote ref doesn't match HEAD after push, couldn't be backed up"
    return ref, ""


def trim_aerial_videos(folder: Path | None = None) -> int:
    """macOS's aerial screen saver downloads a new 250-620 MB video almost daily and never deletes old ones (12 GiB
    on the Mini, 2026-10-24). Keep only the newest (the one showing); return bytes freed. Disposable (ADR 0065):
    Apple re-downloads any it needs."""
    folder = folder or HOME / AERIAL_SUBPATH
    if not folder.is_dir():
        return 0
    videos = sorted(folder.glob("*.mov"), key=lambda p: p.stat().st_mtime, reverse=True)
    freed = 0
    for old in videos[1:]:
        freed += old.stat().st_size
        old.unlink()
    return freed


def pytest_temp_roots() -> list[Path]:
    """The temp folders pytest-of-<user> can live in on this Mac: $TMPDIR (what pytest uses), macOS's per-user temp
    folder (launchd jobs may run with a different $TMPDIR), /tmp, and the cold drive's build-cache when connected.
    TMP_ROOTS overrides (tests)."""
    if TMP_ROOTS is not None:
        return list(TMP_ROOTS)
    import tempfile
    cands = [Path(tempfile.gettempdir())]
    try:
        darwin = os.confstr("CS_DARWIN_USER_TEMP_DIR")
        if darwin:
            cands.append(Path(darwin))
    except (ValueError, OSError, AttributeError):
        pass
    cands.append(Path("/tmp"))

    # Add build-cache temp roots from the cold drive if connected
    try:
        import cold_store
        drive_root = cold_store.drive_root()
        if drive_root:
            build_cache_root = Path(drive_root) / "build-cache"
            if build_cache_root.exists() and build_cache_root.is_dir():
                cands.append(build_cache_root)
    except Exception:
        pass  # Cold drive not available or error accessing it

    out: list[Path] = []
    for c in cands:
        try:
            r = c.resolve()
        except OSError:
            continue
        if r.is_dir() and r not in out:
            out.append(r)
    return out


@contextlib.contextmanager
def disposable_basetemp():
    """A context manager that yields pytest CLI args [\"--basetemp\", path] for a fresh, non-colliding basetemp,
    and unconditionally removes the path on exit. The path is created via build_cache_root.temp_root() when available,
    or falls back to the real pytest-of-<user> owner dir otherwise."""
    import build_cache_root
    owner_dir = None
    path = None
    try:
        # Try to use the build_cache_root temp root (which falls back to SSD if cold drive is unavailable)
        try:
            path = build_cache_root.temp_root("pytest_basetemp", drive=None, catalog=None)
            # The path is already created and cached, but add a unique suffix for this session
            hex_suffix = uuid.uuid4().hex[:8]
            session_path = path / f"marvin-pytest-{hex_suffix}"
            session_path.mkdir(parents=True, exist_ok=True)
            path = session_path
        except Exception:
            # Fallback: use the standard pytest temp root if build_cache_root fails
            roots = pytest_temp_roots()
            if not roots:
                raise OSError("No temp root available")
            owner_dir = roots[0] / f"pytest-of-{os.getenv('USER', 'user')}"
            owner_dir.mkdir(parents=True, exist_ok=True)
            hex_suffix = uuid.uuid4().hex[:8]
            path = owner_dir / f"marvin-pytest-{hex_suffix}"
            path.mkdir(parents=True, exist_ok=True)
        yield ["--basetemp", str(path)]
    finally:
        if path and path.exists():
            shutil.rmtree(path, ignore_errors=True)


def _open_paths() -> set[str] | None:
    """Every path a running process has open, its working folder included (one lsof call). None when that can't be
    read: the caller then removes nothing, since it can't tell what is in use."""
    lsof = host_os.lsof_bin()
    if lsof is None:
        return None
    try:
        r = subprocess.run([lsof, "-n", "-w", "-Fn"], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if not r.stdout.strip():   # lsof exits 1 on a few unreadable processes but still lists the rest
        return None
    return {line[1:] for line in r.stdout.splitlines() if line.startswith("n/")}


def _tree_bytes(path: Path) -> int:
    total = 0
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        for name in filenames + dirnames:
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            total += getattr(st, "st_blocks", 0) * 512 or st.st_size
    return total


def _last_write(d: Path) -> float:
    """The newest mtime of the basetemp and its direct children: a running suite makes a folder per test there."""
    newest = d.lstat().st_mtime
    try:
        for c in os.scandir(d):
            try:
                newest = max(newest, c.stat(follow_symlinks=False).st_mtime)
            except OSError:
                pass
    except OSError:
        pass
    return newest


def _clone_last_access(path: Path) -> float:
    """The most recent mtime of any file in the .git directory tree.
    This tracks git operations (commits, fetches, writes) and indicates actual use."""
    git_dir = path / ".git"
    if not git_dir.is_dir():
        return path.stat().st_mtime  # Fallback to top-level if .git is missing
    newest = 0.0
    try:
        for root, dirs, files in os.walk(git_dir):
            # Don't descend into object pack index files or large binary blobs
            dirs[:] = [d for d in dirs if d not in {'.', '..'}]
            for file in files:
                try:
                    p = Path(root) / file
                    newest = max(newest, p.stat(follow_symlinks=False).st_mtime)
                except OSError:
                    pass
    except OSError:
        pass
    return newest or path.stat().st_mtime


def trim_pytest_temps(roots: list[Path] | None = None, open_paths: set[str] | None = None,
                      now: float | None = None, min_age_s: float = PYTEST_TEMP_MIN_AGE_S) -> dict:
    """pytest is meant to keep its last 3 basetemps, but helpers' parallel runs defeat that: $TMPDIR/pytest-of-<user>
    held 4.9 GB on the Mac mini (pytest-23 … pytest-420, 2026-10-30). Removes each `pytest-<n>` folder there that was
    last written over `min_age_s` ago and that no process has open (no open file, no working folder inside). Always
    kept: the newest in each pytest-of folder, and whatever `pytest-current` points at. Links are never followed or
    removed. If open files can't be listed, nothing is removed. Cost: one lsof, then one directory walk per removal.
    Returns {"removed": [names], "kept": [{"name", "reason"}], "freed_bytes", "detail"}."""
    roots = pytest_temp_roots() if roots is None else roots
    now = time.time() if now is None else now
    owners = []
    for root in roots:
        try:
            owners += [p for p in sorted(Path(root).glob("pytest-of-*")) if p.is_dir() and not p.is_symlink()]
        except OSError:
            continue
    removed, kept, freed = [], [], 0
    cands: list[tuple[Path, Path, float]] = []
    for owner in owners:
        try:
            dirs = [d for d in owner.iterdir()
                    if PYTEST_BASETEMP_RE.match(d.name) and not d.is_symlink() and d.is_dir()]
        except OSError:
            continue
        if not dirs:
            continue
        current = owner / "pytest-current"
        current_target = current.resolve() if current.is_symlink() else None
        stamped = sorted(((d, _last_write(d)) for d in dirs), key=lambda x: x[1], reverse=True)
        kept.append({"name": stamped[0][0].name, "reason": "the newest"})
        for d, t in stamped[1:]:
            if current_target is not None and d.resolve() == current_target:
                kept.append({"name": d.name, "reason": "pytest-current points at it"})
            elif now - t < min_age_s:
                kept.append({"name": d.name, "reason": "written in the last hour"})
            else:
                cands.append((owner, d, t))
    if not cands:
        return {"removed": [], "kept": kept, "freed_bytes": 0, "detail": "no old pytest temp folders"}
    opened = _open_paths() if open_paths is None else open_paths
    if opened is None:
        return {"removed": [], "kept": kept + [{"name": d.name, "reason": "open files unknown"} for _, d, _ in cands],
                "freed_bytes": 0, "detail": "kept all: could not list open files (lsof), so can't tell what is in use"}
    for _owner, d, _t in cands:
        real = str(d.resolve())
        if any(p == real or p.startswith(real + "/") for p in opened):
            kept.append({"name": d.name, "reason": "a process has a file open inside it"})
            continue
        size = _tree_bytes(d)
        shutil.rmtree(d, ignore_errors=True)   # rmtree removes links, never what they point at
        if d.exists():
            kept.append({"name": d.name, "reason": "could not remove all of it"})
            continue
        removed.append(d.name)
        freed += size
    return {"removed": removed, "kept": kept, "freed_bytes": freed,
            "detail": f"removed {len(removed)} pytest temp folder(s), {freed // 2**20} MiB"}


def drop_build_output(worktree: Path, rel_paths: list[str]) -> list[str]:
    """Remove regenerable build output (SwiftPM .build, node_modules) from a pipeline worktree once a ticket run
    ends; returns what was removed. Only directories inside the worktree that git ignores are removed, and an
    untracked symlink (node_modules linked to a shared cache) is unlinked, never followed, so work is never lost."""
    worktree = Path(worktree)
    root = worktree.resolve()
    removed = []
    for rel in rel_paths:
        if Path(rel).is_absolute() or ".." in Path(rel).parts:
            continue
        p = worktree / rel
        if not (p.is_symlink() or p.is_dir()) or not p.parent.resolve().is_relative_to(root):
            continue
        if p.is_symlink():
            # a "node_modules/" ignore rule matches directories only, so git sees the link as untracked, not ignored
            if _git(worktree, "ls-files", "--", rel).stdout.strip():
                continue
            p.unlink()
        elif _git(worktree, "check-ignore", "-q", rel).returncode != 0:
            continue
        else:
            shutil.rmtree(p)
        removed.append(rel)
    return removed


def _extract_issue_number(branch: str) -> int | None:
    match = ISSUE_NUMBER_RE.search(branch)
    return int(match.group(1) or match.group(2)) if match else None


def find_stale_claims(
    threshold_hours: float = STALE_THRESHOLD_HOURS,
    list_claimed_open_issues: Callable[[], list[dict]] | None = None,
    now: datetime | None = None,
) -> list[dict]:
    list_claimed_open_issues = list_claimed_open_issues or _default_list_claimed_open_issues
    now = now or datetime.now(timezone.utc)

    stale = []
    for issue in list_claimed_open_issues():
        updated_at = datetime.fromisoformat(issue["updatedAt"].replace("Z", "+00:00"))
        age_hours = (now - updated_at).total_seconds() / 3600
        if age_hours <= threshold_hours:
            continue
        for label in issue["labels"]:
            if label["name"].startswith("claimed:"):
                stale.append({
                    "issue_number": issue["number"],
                    "machine_id": label["name"].removeprefix("claimed:"),
                    "age_hours": age_hours,
                })
    return stale


def sweep_stale_claims(
    threshold_hours: float = STALE_THRESHOLD_HOURS,
    list_claimed_open_issues: Callable[[], list[dict]] | None = None,
    release: Callable[[int, str], None] | None = None,
    now: datetime | None = None,
) -> list[dict]:
    release = release or ticket_claim.release
    stale = find_stale_claims(threshold_hours, list_claimed_open_issues, now)
    for entry in stale:
        release(entry["issue_number"], entry["machine_id"])
    return stale


def decide_worktree(wt: dict, pr_state: str | None, claimed: bool) -> tuple[str, str]:
    """("remove" | "backup" | "keep" | "review", reason). "backup" = push its
    leftover work to a backup branch, then remove (#629). "review" = kept for
    now and listed in the log (recent leftover work, or an open PR's)."""
    if wt.get("repo") is None:
        return "keep", "not a GitHub clone the sweep knows how to check"
    if wt.get("in_use"):
        return "keep", "a process is working inside it"
    if claimed:
        return "keep", "its ticket is claimed (running)"
    if wt.get("dirty"):
        if pr_state == "OPEN" or wt.get("age_hours", 0) < BACKUP_MIN_AGE_HOURS:
            return "review", "has uncommitted work"
        return "backup", "has uncommitted work"
    if pr_state in ("MERGED", "CLOSED"):
        return "remove", f"PR {pr_state.lower()}"
    if pr_state == "OPEN":
        return "keep", "PR open"
    if wt.get("ahead"):
        if wt.get("age_hours", 0) < BACKUP_MIN_AGE_HOURS:
            return "review", f"{wt['ahead']} commit(s) with no PR"
        return "backup", f"{wt['ahead']} commit(s) with no PR"
    if wt.get("age_hours", 0) < EMPTY_MIN_AGE_HOURS:
        return "keep", "new, may be a ticket starting"
    return "remove", "empty attempt (no PR, no commits, no changes)"


LOW_DISK_EMPTY_MIN_AGE_HOURS = 0.5  # below the floor, an empty attempt this old with no live run is disposable (#1520)
_PIPELINE_NAME_RE = re.compile(r"^pipeline-g-eskayo-(?P<repo>.+)-(?P<n>\d+)$")


def _running_ticket_lines() -> str:
    """Command lines of live ticket runs on this Mac (run_ticket, box builds), for a cheap is-it-running check that
    needs no GitHub call: the claim lives on GitHub, and during a cooldown that read is the one refused (#1520)."""
    out = subprocess.run(["ps", "-Ao", "args"], capture_output=True, text=True).stdout
    return "\n".join(l for l in out.splitlines() if "run_ticket" in l or "box_build" in l)


def _ticket_run_alive(repo_slug: str, number: str, lines: str) -> bool:
    for line in lines.splitlines():
        if re.search(rf"run_ticket\.py\b.*(?<![\w#/-]){number}(?!\w)", line):
            return True
        if re.search(rf"/{re.escape(repo_slug)}#{number}(?!\d)", line, re.I):
            return True
    return False


def _du_kb(path: Path) -> int:
    r = subprocess.run(["du", "-sk", str(path)], capture_output=True, text=True)
    try:
        return int(r.stdout.split()[0])
    except (IndexError, ValueError):
        return 0


def remove_empty_attempts(list_worktrees: Callable[[], list[dict]] | None = None,
                          remove: Callable[[dict], bool] | None = None,
                          size_kb: Callable[[Path], int] | None = None,
                          running: Callable[[], str] | None = None,
                          pipeline_root: Path | None = None,
                          min_age_hours: float = LOW_DISK_EMPTY_MIN_AGE_HOURS) -> dict:
    """Low-disk first aid (marvin#1520): pipeline worktrees of failed attempts that hold nothing, removed without
    waiting out the daily sweep's 24 h hold. Only under the pipeline's root (never a helper's worktree), only with
    zero commits ahead of origin/main, nothing uncommitted or untracked, no process inside, no live run of that
    ticket on this Mac, and older than `min_age_hours`. Lossless removal (git refuses anything untracked); the branch
    stays. No GitHub call, so a cooldown can't stop it. Called by disk_triggers.reclaim, which runs only below the
    dispatch floor. Returns {"changed", "freed_bytes", "removed", "detail"}."""
    list_worktrees = list_worktrees or _default_list_worktrees
    remove = remove or _default_remove_worktree
    size_kb = size_kb or _du_kb
    root = Path(pipeline_root or WORKTREES_ROOT).resolve()
    lines = (running or _running_ticket_lines)()
    removed, refused, freed = [], [], 0
    for wt in list_worktrees():
        path = Path(wt.get("path", ""))
        if wt.get("broken") or wt.get("repo") is None or path.resolve().parent != root:
            continue
        m = _PIPELINE_NAME_RE.match(path.name)
        if not m or wt.get("ahead") != 0 or wt.get("dirty") or wt.get("in_use"):
            continue
        if wt.get("age_hours", 0) < min_age_hours or _ticket_run_alive(m.group("repo"), m.group("n"), lines):
            continue
        kb = size_kb(path)
        if remove(wt):
            removed.append(path.name)
            freed += kb * 1024
        else:
            refused.append(path.name)
    detail = f"removed {len(removed)} empty attempt(s)" + (f", git refused {len(refused)}" if refused else "")
    return {"changed": bool(removed), "freed_bytes": freed, "removed": removed, "refused": refused, "detail": detail}


def sweep_worktrees(
    list_worktrees: Callable[[], list[dict]] | None = None,
    pr_state: Callable[[str, str], str | None] | None = None,
    is_claimed: Callable[[str, int], bool] | None = None,
    remove_worktree: Callable[[dict], bool] | None = None,
    backup: Callable[[dict], str | None] | None = None,
    can_push: bool = True,
) -> dict:
    """can_push=False (a pull-only node, ADR 0069): a worktree that would be backed up is kept instead, since the
    backup is a push."""
    list_worktrees = list_worktrees or _default_list_worktrees
    pr_state = pr_state or _default_pr_state
    is_claimed = is_claimed or _default_is_claimed
    remove_worktree = remove_worktree or _default_remove_worktree
    backup = backup or backup_worktree

    removed, review = [], []
    for wt in list_worktrees():
        if wt.get("broken"):
            review.append({**wt, "reason": "folder has no git record (its worktree metadata is gone); not deleted"})
            continue
        repo, number = wt.get("repo"), _extract_issue_number(wt["branch"])
        try:
            state = pr_state(repo, wt["branch"]) if repo else None
            claimed = bool(repo and number is not None and is_claimed(repo, number))
        except Exception as exc:  # a GitHub failure must never read as "no PR"
            review.append({**wt, "reason": f"could not check GitHub: {str(exc)[:120]}"})
            continue
        action, reason = decide_worktree(wt, state, claimed)
        if action == "backup" and not can_push:
            review.append({**wt, "reason": f"{reason}; not backed up: this is a pull-only node (ADR 0069), kept"})
        elif action == "backup":
            ref, backup_reason = backup(wt)
            if not ref:
                review.append({**wt, "reason": f"{reason}; backup {backup_reason}, kept"})
            elif remove_worktree(wt):
                removed.append({**wt, "reason": f"{reason}, backed up to {ref}"})
            else:
                review.append({**wt, "reason": f"{reason}, backed up to {ref}, but git refused to remove it"})
        elif action == "remove":
            if remove_worktree(wt):
                removed.append({**wt, "reason": reason})
            else:
                review.append({**wt, "reason": f"{reason}, but git refused to remove it"})
        elif action == "review":
            review.append({**wt, "reason": reason})
    return {"removed": removed, "review": review}


# ---- finished worktrees' leftovers to the cold drive (marvin#1437, storage plan step 3) ---------------------------
COLD_DAYS = 3  # owner decision 2026-11-30: an item untouched this long is cold; done work moves at once
MIN_MOVE_BYTES = 50 * 10**6  # less than this isn't worth a drive spin-up and a catalog record
DISPATCH_TASKS = Path.home() / ".claude" / "dispatch" / "tasks"
MOVER_STATUS_PATH = Path.home() / ".claude" / "logs" / "mover-status.json"


def _default_running() -> set[tuple[str, int]]:
    """(repo, ticket) for every task the pipeline has running on this machine. Any task file counts: a stale one
    keeps a worktree on the SSD, which costs space, never work."""
    out = set()
    for p in DISPATCH_TASKS.glob("*.json") if DISPATCH_TASKS.is_dir() else []:
        try:
            t = json.loads(p.read_text())
            out.add((t.get("repo"), int(t.get("ticket"))))
        except (OSError, ValueError, TypeError):
            continue
    return out


def _ignored_paths(path: Path) -> list[str]:
    """What git ignores in a worktree (build output, node_modules, caches, downloaded models): the leftovers. Source
    and edits are never in this list. O(F) in git."""
    r = _git(path, "status", "--porcelain", "--ignored=matching", "-z")
    if r.returncode != 0:
        return []
    return sorted(e[3:].rstrip("/") for e in r.stdout.split("\0") if e.startswith("!! "))


def _unpushed(path: Path) -> bool:
    """True when no remote branch holds HEAD (a squash-merged PR still counts as pushed: its branch holds HEAD)."""
    r = _git(path, "branch", "-r", "--contains", "HEAD")
    return r.returncode != 0 or not r.stdout.strip()


def _decide_cold(wt: dict, state: str | None, claimed: bool, running: bool, policy: str,
                 cold_days: float) -> tuple[str | None, str]:
    """("done" | "parked" | "finished" | None, reason). done = PR merged or closed, clean, pushed: pack, then remove the
    worktree. finished (policy "finished") = any worktree whose run has ended: leftovers backed up, output packed,
    worktree removed.
    parked (policy "parked" only) = an idle attempt with no open PR: pack only its ignored output, leave the code
    and every edit where they are, with a marker."""
    if wt.get("in_use"):
        return None, "a process is working inside it"
    if running:
        return None, "the pipeline is running its ticket"
    if policy == "finished":
        # Gil, 2026-12-01: once a run ends, GitHub holds the code (leftover edits are backed up first) and Approve and
        # rework fetch from GitHub, so the worktree leaves the machine whatever its PR's state or age.
        return "finished", "its run has finished"
    if claimed:
        return None, "its ticket is claimed (running)"
    if state == "OPEN":
        return None, "PR open"
    if state in ("MERGED", "CLOSED") and not wt.get("dirty") and not _unpushed(Path(wt["path"])):
        return "done", f"PR {state.lower()}"
    if policy != "parked":
        if state in ("MERGED", "CLOSED"):
            return None, "uncommitted work" if wt.get("dirty") else "commits not on GitHub"
        return None, "no merged or closed PR"
    if wt.get("age_hours", 0) < cold_days * 24:
        return None, f"touched in the last {cold_days:g} days"
    return "parked", f"idle {wt.get('age_hours', 0) / 24:.0f} days, no open PR"


def move_worktrees_to_cold(
    drive,
    list_worktrees: Callable[[], list[dict]] | None = None,
    pr_state: Callable[[str, str], str | None] | None = None,
    is_claimed: Callable[[str, int], bool] | None = None,
    running: Callable[[], set] | None = None,
    remove_worktree: Callable[[dict], bool] | None = None,
    policy: str = "done",
    dry_run: bool = False,
    protected: set[str] | frozenset = frozenset(),
    log_path: Path | None = None,
    ledger: Callable[[int], None] | None = None,
    cold_days: float = COLD_DAYS,
    min_move_bytes: int = MIN_MOVE_BYTES,
    only: set[str] | frozenset | None = None,
    backup: Callable[[dict], str | None] | None = None,
) -> dict:
    """Pack each finished worktree's leftovers onto the cold drive (cold_store.Drive: copy -> verify -> delete).
    The same worktree listing, PR lookup and claim check as sweep_worktrees; a GitHub failure keeps the worktree.
    Stops at the first drive-level failure (unplugged, full): every later move would fail the same way.
    `only` (paths): look at just these worktrees (a run retiring its own). Policy "finished" asks GitHub nothing; a
    worktree with edits or commits not on GitHub is backed up there first (`backup`, default backup_worktree) and
    kept if that fails, then its ignored output is packed (any size) and the worktree removed."""
    import cold_store
    backup = backup or backup_worktree
    only_resolved = None if only is None else {str(Path(p).resolve()) for p in only}
    list_worktrees = list_worktrees or _default_list_worktrees
    pr_state = pr_state or _default_pr_state
    is_claimed = is_claimed or _default_is_claimed
    running_now = (running or _default_running)()
    remove_worktree = remove_worktree or _default_remove_worktree
    out = {"moved": [], "would_move": [], "kept": [], "freed_bytes": 0, "stopped": None}

    def keep(wt, reason):
        out["kept"].append({"name": Path(wt["path"]).name, "path": str(wt["path"]), "reason": reason})

    for wt in list_worktrees():
        path = Path(wt["path"])
        if only_resolved is not None and str(path.resolve()) not in only_resolved:
            continue
        if wt.get("broken"):
            keep(wt, "no git record; not touched")
            continue
        if path.name in protected:
            keep(wt, "kept on purpose")
            continue
        repo, number = wt.get("repo"), _extract_issue_number(wt.get("branch") or "")
        if repo is None:
            keep(wt, "not a GitHub clone")
            continue
        if policy == "finished":
            state, claimed = None, False   # the finished policy needs nothing from GitHub
        else:
            try:
                state = pr_state(repo, wt["branch"])
                claimed = number is not None and is_claimed(repo, number)
            except Exception as exc:  # a GitHub failure must never read as "merged"
                keep(wt, f"could not check GitHub: {str(exc)[:120]}")
                continue
        mode, reason = _decide_cold(wt, state, claimed, (repo, number) in running_now, policy, cold_days)
        if mode is None:
            keep(wt, reason)
            continue
        rels = _ignored_paths(path)
        finished = mode == "finished"
        if not rels and not finished:
            keep(wt, f"{reason}, but nothing to move (no build output)")
            continue
        item = f"worktree:{repo}#{number}" if number is not None else f"worktree:{repo}:{path.name}"
        size = sum(_tree_bytes(path / r) if (path / r).is_dir() and not (path / r).is_symlink()
                   else os.lstat(path / r).st_size for r in rels)
        if size < min_move_bytes and not finished:
            keep(wt, f"{reason}, but only {size / 1e6:.0f} MB of build output: not worth a move")
            continue
        if dry_run:
            out["would_move"].append({"name": path.name, "path": str(path), "bytes": size, "reason": reason,
                                      "mode": mode})
            continue
        if finished and (wt.get("dirty") or _unpushed(path)):
            ref, backup_reason = backup(wt)
            if ref is None:
                keep(wt, f"{reason}, but its leftover edits couldn't be backed up to GitHub ({backup_reason}), so it stays")
                continue
        rec = None
        if rels:
            try:
                rec = drive.pack(path, rels, item_id=item, kind="worktree", project=repo.split("/")[-1],
                                 ticket=str(number) if number is not None else None,
                                 source_of_truth=f"https://github.com/{repo}/tree/{wt['branch']}",
                                 marker=(mode == "parked"))
            except cold_store.ColdError as err:
                keep(wt, str(err))
                if err.code in (cold_store.UNREACHABLE, cold_store.NO_SPACE, cold_store.BUSY):
                    out["stopped"] = str(err)
                    break
                continue
        moved = {"name": path.name, "path": str(path), "bytes": rec["size_raw"] if rec else 0,
                 "stored": rec["size_stored"] if rec else 0, "reason": reason, "mode": mode, "removed": False}
        if mode in ("done", "finished"):
            moved["removed"] = bool(remove_worktree(wt))
        out["moved"].append(moved)
        out["freed_bytes"] += moved["bytes"]
    if not dry_run:
        _log_cold_moves(out, log_path or OUTPUT_PATH)
        if out["freed_bytes"]:
            try:
                (ledger or _default_ledger)(out["freed_bytes"] // 1024)
            except Exception as exc:  # noqa: BLE001 -- the move happened; a ledger hiccup is logged, not raised
                print(f"[cold mover] couldn't record in the disk ledger: {exc}", file=sys.stderr)
    return out


def _default_ledger(kb: int) -> None:
    import disk_ledger
    disk_ledger.add_moved_to_cold(kb)


def _log_cold_moves(out: dict, path: Path) -> None:
    lines = [f"- Moved to the cold drive ({m['reason']}): `{m['path']}`, {m['bytes'] / 1e9:.2f} GB stored as "
             f"{m['stored'] / 1e9:.2f} GB" + ("; worktree removed" if m["removed"] else
                                               "; code and edits left in place" if m["mode"] == "parked" else
                                               "; git refused to remove the worktree")
             for m in out["moved"]]
    lines += [f"- Not moved to the cold drive ({k['reason']}): `{k['path']}`" for k in out["kept"]]
    if out["stopped"]:
        lines.append(f"- Cold drive mover stopped: {out['stopped']}")
    lines.append(f"- Cold drive: {out['freed_bytes'] / 1e9:.2f} GB freed on the internal disk")
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text() if path.exists() else "# MR pipeline cleanup sweep\n\n"
    path.write_text(existing + f"\n## {datetime.now(timezone.utc).isoformat()} cold drive mover\n\n" +
                    "\n".join(lines) + "\n")


def _write_mover_status(out: dict) -> None:
    """Atomic temp+rename write of the mover status (moved count, freed bytes, stopped, refused backups)."""
    refused = [
        {"name": k["name"], "reason": k["reason"]}
        for k in out.get("kept", [])
        if "couldn't be backed up" in k.get("reason", "")
    ]
    status = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "moved": len(out.get("moved", [])),
        "freed_bytes": out.get("freed_bytes", 0),
        "stopped": out.get("stopped"),
        "refused_backups": refused,
    }
    MOVER_STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = MOVER_STATUS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, indent=1))
    os.replace(tmp, MOVER_STATUS_PATH)


def run_finished_mover(protected: frozenset = frozenset()) -> dict:
    """Move finished worktrees to the cold drive: calls cold_store.default_drive(), turns ColdError into a printed
    skip (stdout, not stderr, so it never trips cron_health's failure-pattern scan). Otherwise calls
    move_worktrees_to_cold(drive, policy="finished", protected=protected), writes the mover-status file (moved count,
    freed bytes, stopped, and refused backups), and returns the result."""
    import cold_store
    try:
        drive = cold_store.default_drive()
    except cold_store.ColdError as err:
        print(f"[cold mover] skipped (drive unreachable or mounted elsewhere): {err}")
        return {"moved": [], "would_move": [], "kept": [], "freed_bytes": 0, "stopped": str(err)}
    result = move_worktrees_to_cold(drive, policy="finished", protected=protected)
    _write_mover_status(result)
    return result


SIM_TICKET_RE = re.compile(r"[-_ #](\d+)$")  # "Seal-118", "clarity_140", "build #7"
CAPTURE_SIM_RE = re.compile(r"^marvin-[0-9a-f]{8}$")  # simulator_capture._device_name


def _simctl_json(*args: str) -> dict:
    if shutil.which("xcrun") is None:
        return {}   # no Xcode (e.g. mac-mini-2012 on Linux): no simulators, nothing to sweep
    out = subprocess.run(["xcrun", "simctl", "list", *args, "--json"], capture_output=True, text=True, timeout=60)
    return json.loads(out.stdout) if out.returncode == 0 and out.stdout.strip() else {}


def _default_list_simulators() -> list[dict]:
    devices = _simctl_json("devices").get("devices", {})
    return [{"name": d["name"], "udid": d["udid"], "state": d.get("state", "")} for ds in devices.values() for d in ds]


def _default_stock_names() -> set[str]:
    return {t["name"] for t in _simctl_json("devicetypes").get("devicetypes", [])}


def _default_delete_simulator(sim: dict) -> bool:
    subprocess.run(["xcrun", "simctl", "shutdown", sim["udid"]], capture_output=True, timeout=60)
    return subprocess.run(["xcrun", "simctl", "delete", sim["udid"]], capture_output=True, timeout=120).returncode == 0


def _default_issue_state(repo: str, number: int) -> str | None:
    """OPEN / CLOSED, None when the repo has no such issue. Raises on any other gh failure."""
    result = gh_env.run(["gh", "issue", "view", str(number), "--repo", repo, "--json", "state", "-q", ".state"],
                        check=False)
    if result.returncode != 0:
        if "Could not resolve" in result.stderr or "not found" in result.stderr.lower():
            return None
        raise gh_env.GhError(gh_env.explain(result.stderr, gh_env.env()))
    return result.stdout.strip() or None


def _ticket_open_anywhere(number: int, repos: list[str] | None = None,
                          issue_state: Callable[[str, int], str | None] | None = None) -> bool:
    """A simulator name carries a number, not a repo, so the ticket counts as done only when no project has it
    open, and at least one project has it closed. A number no project knows is treated as open (leave it)."""
    if repos is None:
        import project_profile as pp
        repos = [p["repo"] for p in pp.all_profiles()]
    issue_state = issue_state or _default_issue_state
    states = [issue_state(repo, number) for repo in repos]
    return "OPEN" in states or not any(states)


def decide_simulator(sim: dict, stock: set[str], ticket_open: Callable[[int], bool]) -> tuple[str, str]:
    """("remove" | "keep" | "review", reason)."""
    name = sim["name"]
    if name in stock:
        return "keep", "one of Xcode's own devices"
    if CAPTURE_SIM_RE.match(name):
        if sim.get("state") == "Booted":
            return "keep", "a screenshot capture may be using it"
        return "remove", "leftover screenshot-capture simulator"
    match = SIM_TICKET_RE.search(name)
    if not match:
        return "review", "can't tie it to a ticket"
    number = int(match.group(1))
    if ticket_open(number):
        return "keep", f"ticket #{number} is still open"
    return "remove", f"ticket #{number} is closed in every project"


def sweep_simulators(
    list_simulators: Callable[[], list[dict]] | None = None,
    stock_names: Callable[[], set[str]] | None = None,
    ticket_open: Callable[[int], bool] | None = None,
    delete_simulator: Callable[[dict], bool] | None = None,
) -> dict:
    if list_simulators is None and shutil.which("xcrun") is None:
        return {"removed": [], "review": []}   # no Xcode on this machine (mac-mini-2012): no simulators exist
    sims = (list_simulators or _default_list_simulators)()
    stock = (stock_names or _default_stock_names)()
    if not stock:  # without it, "iPhone 17" looks like ticket #17: delete nothing
        return {"removed": [], "review": [{"name": "(all simulators)", "udid": "", "reason": "couldn't read Xcode's device list, so none were checked"}]}
    lookup = ticket_open or _ticket_open_anywhere
    known: dict[int, bool] = {}
    ticket_open = lambda n: known[n] if n in known else known.setdefault(n, lookup(n))  # noqa: E731
    delete_simulator = delete_simulator or _default_delete_simulator

    removed, review = [], []
    for sim in sims:
        try:
            action, reason = decide_simulator(sim, stock, ticket_open)
        except Exception as exc:  # a GitHub failure must never read as "ticket closed"
            review.append({**sim, "reason": f"could not check GitHub: {str(exc)[:120]}"})
            continue
        if action == "remove":
            if delete_simulator(sim):
                removed.append({**sim, "reason": reason})
            else:
                review.append({**sim, "reason": f"{reason}, but simctl refused to delete it"})
        elif action == "review":
            review.append({**sim, "reason": reason})
    return {"removed": removed, "review": review}


def _default_compress_transcripts() -> dict | None:
    """Transcripts are kept forever (ADR 0065: irreplaceable), so the cold ones are compressed losslessly."""
    try:
        import cold_compress
        return cold_compress.compress_transcripts()
    except Exception as exc:  # noqa: BLE001 -- never stops the sweep
        return {"compressed": [], "failed": [], "saved_kb": 0, "skipped": f"failed: {str(exc)[:120]}"}


def _write_log(stale: list[dict], worktrees: dict, simulators: dict | None = None,
               compressed: dict | None = None, aerials_freed: int = 0, pytest_temps: dict | None = None,
               notes: list[str] | None = None, leaked_temps: dict | None = None) -> None:
    timestamp = datetime.now(timezone.utc).isoformat()
    lines = [f"- {n}" for n in notes or []]
    lines += [
        f"- Released stale claim: issue #{e['issue_number']} held by `{e['machine_id']}`, "
        f"{e['age_hours']:.1f}h since last update"
        for e in stale
    ]
    lines += [f"- Removed worktree ({w['reason']}): `{w['path']}`" for w in worktrees["removed"]]
    lines += [f"- Needs a look, kept ({w['reason']}): `{w['path']}`" for w in worktrees["review"]]
    sims = simulators or {"removed": [], "review": []}
    lines += [f"- Removed simulator ({s['reason']}): `{s['name']}`" for s in sims["removed"]]
    lines += [f"- Simulator needs a look, kept ({s['reason']}): `{s['name']}`" for s in sims["review"]]
    if compressed and compressed.get("skipped"):
        lines.append(f"- Transcript compression skipped: {compressed['skipped']}")
    elif compressed and compressed["compressed"]:
        lines.append(f"- Compressed {len(compressed['compressed'])} cold transcript(s), "
                     f"{compressed['saved_kb'] // 1024} MiB saved (same files, same paths)")
    lines += [f"- Transcript not compressed ({f['reason']}): `{f['path']}`" for f in (compressed or {}).get("failed", [])]
    if aerials_freed:
        lines.append(f"- Removed old aerial screen-saver videos: {aerials_freed // 2**20} MiB (kept the newest)")
    pt = pytest_temps or {}
    if pt.get("removed"):
        lines.append(f"- Removed {len(pt['removed'])} old pytest temp folder(s): {pt.get('freed_bytes', 0) // 2**20} MiB "
                     "(kept the newest and any in use)")
    elif str(pt.get("detail", "")).startswith(("kept all", "pytest temp trim failed")):
        lines.append(f"- pytest temp folders: {pt['detail']}")
    lt = leaked_temps or {}
    if lt.get("removed"):
        lines.append(f"- Removed {len(lt['removed'])} old leaked temp folder(s): {lt.get('freed_bytes', 0) // 2**20} MiB "
                     "(marvin tools, helpers, merge gate)")
    elif str(lt.get("detail", "")).startswith(("kept all", "leaked temp trim failed")):
        lines.append(f"- Leaked temp folders: {lt['detail']}")
    body = "\n".join(lines) + "\n" if lines else "Nothing to clean up: no stale claims, no resolved worktrees.\n"
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    existing = OUTPUT_PATH.read_text() if OUTPUT_PATH.exists() else "# MR pipeline cleanup sweep\n\n"
    OUTPUT_PATH.write_text(existing + f"\n## {timestamp}\n\n{body}")


OUTCOME_CHECK_MACHINE = "mac-mini-1"  # one Mac measures and comments, so the two never race (the primary host)


def _default_outcome_check() -> None:
    """Purpose metrics whose check date has passed get measured and recorded on their ticket (marvin#304), and the
    top pending suggestions go through ticket promotion (marvin#305)."""
    try:
        import machine_profile
        if machine_profile.registry_id() != OUTCOME_CHECK_MACHINE:
            return
        import purpose_metrics
        purpose_metrics.run()
    except Exception as exc:  # noqa: BLE001 -- never let it stop the sweep; retried tomorrow
        print(f"[cleanup-sweep] outcome check failed: {exc}", file=sys.stderr)
    try:
        # Ticket promotion: the consumer the analysts' suggestions never had (marvin#305), top few per day.
        import output_contracts
        output_contracts.run_promotion()
    except Exception as exc:  # noqa: BLE001
        print(f"[cleanup-sweep] ticket promotion failed: {exc}", file=sys.stderr)


PULL_ONLY_NOTE = ("Pull-only node (ADR 0069): skipped releasing stale claims, backup pushes and ticket promotion; "
                  "this machine never writes to GitHub or the synced ~/.claude")


# ── dev clones: discovery and cold storage ──────────────────────────────────────────────────────────────────

def _dev_clones() -> list[Path]:
    """Every main clone on this Mac in ~/Developer with a `.git` directory (excludes worktrees, whose `.git` is a file)."""
    dev = HOME / "Developer"
    if not dev.is_dir():
        return []
    return sorted(c for c in dev.iterdir() if c.is_dir() and (c / ".git").is_dir())


def _resolve_clone_bases() -> set[Path] | None:
    """Clone paths the pipeline or other systems depend on: live working copies we should not move.
    Loads the project catalog and resolves every project's clone to get the set of base clones.
    Fails closed: None if project_profile is unavailable or errors, and the mover then skips its run (an empty set
    would mean "nothing depends on any clone", #1456 review)."""
    bases = set()
    try:
        import project_profile
        for profile in project_profile.all_profiles():
            resolved = project_profile.resolve_clone(profile, ensure=False)
            if resolved:
                bases.add(resolved)
    except Exception as exc:  # noqa: BLE001
        # Fail closed: if the catalog can't be loaded, don't move clones
        print(f"[cleanup-sweep] warning: could not load project profiles, skipping clone discovery: {exc}", file=sys.stderr)
        return None
    return bases


def _repo_of(clone: Path) -> str | None:
    """The GitHub repo URL of a clone, extracted from its origin remote."""
    result = _git(clone, "remote", "get-url", "origin")
    if result.returncode != 0:
        return None
    m = GITHUB_REPO_RE.search(result.stdout.strip())
    return m.group(1) if m else None


def _clone_git_state(path: Path) -> dict:
    """Git state of a clone: dirty/stashed/unpushed booleans. Used to decide whether a clone is idle enough to move."""
    state = {"dirty": False, "stashed": False, "unpushed": False}
    # Check for uncommitted/untracked changes
    status = _git(path, "status", "--porcelain")
    if status.returncode != 0:
        return {**state, "dirty": True}  # fail closed: state unreadable counts as dirty
    state["dirty"] = bool(status.stdout.strip())
    # Check for stashed changes
    stash = _git(path, "stash", "list")
    if stash.returncode != 0:
        return {**state, "stashed": True}  # fail closed: stash unreadable counts as stashed
    state["stashed"] = bool(stash.stdout.strip())
    # Check for unpushed commits: reuse the existing _unpushed() which is fail-closed
    state["unpushed"] = _unpushed(path)
    return state


def _decide_cold_clone(path: Path, age_hours: float, has_worktrees: bool, is_resolve_base: bool,
                       repo_running: bool, in_use: bool) -> tuple[str | None, str]:
    """Decide whether a clone should be moved to cold storage and what action to take.
    Returns (action, reason): action is "whole" (whole clone to cold drive) or None (keep locally),
    with an explanatory reason."""
    if in_use:
        return None, "a process is using it"
    if is_resolve_base:
        return None, "the pipeline or a project depends on it"
    if has_worktrees:
        return None, "it has linked worktrees"
    if repo_running:
        return None, "a task is currently dispatching it"
    # COLD_DAYS = 30 (not yet moved to config; this uses a sensible default for now)
    if age_hours < 30 * 24:
        return None, "last accessed within 30 days"
    state = _clone_git_state(path)
    if state["dirty"] or state["stashed"]:
        return None, "has uncommitted or stashed changes"
    if state["unpushed"]:
        return None, "has unpushed commits"
    return "whole", "idle, clean, and not in use for 30+ days"


def _is_pull_only() -> bool:
    """This machine's kind, from the registry (machine_profile.pull_only). If it can't be read, assume pull-only:
    skipping a day's GitHub writes is cheap, a push from the untrusted box is not."""
    try:
        return bool(machine_profile.pull_only())
    except Exception:  # noqa: BLE001
        return True


TM_THIN_MAX_BACKUP_AGE_HOURS = 36  # a drive backup older than this and the local snapshots may be the newest copy
TM_THIN_BYTES = 10**12            # "free up to 1 TB": thin every Time Machine snapshot macOS will let go
TM_TIMEOUT_S = 600
TM_SNAPSHOT_RE = re.compile(r"^com\.apple\.TimeMachine\.\S+$", re.M)  # never the com.apple.os.update-* ones
TM_BACKUP_STAMP_RE = re.compile(r"(\d{4}-\d{2}-\d{2}-\d{6})\.backup/?\s*$")

# Prefixes of known temp folders created by marvin and helpers (from actual mkdtemp and mkdtempSync call sites)
KNOWN_TEMP_PREFIXES = {
    "gh-feed-",
    "gh-feed-w-",
    "mrhist-",
    "gate-",
    "fake-real-home-",
    "marvin-test-home-",
    "marvin-pytest-",
    "marvin-build-tmpdir-",
}


def _real_tmutil(*args: str) -> tuple[int, str]:
    r = subprocess.run(["tmutil", *args], capture_output=True, text=True, timeout=TM_TIMEOUT_S)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


_tmutil = _real_tmutil  # the seam: conftest swaps in a stand-in so no test touches a real Mac's snapshots


def _tm_count(run: Callable[..., tuple[int, str]]) -> int:
    rc, out = run("listlocalsnapshots", "/")
    return len(TM_SNAPSHOT_RE.findall(out)) if rc == 0 else 0


OS_UPDATE_SNAPSHOT_RE = re.compile(r"^com\.apple\.os\.update-\S+$", re.M)


def snapshot_counts(run: Callable[..., tuple[int, str]] | None = None) -> dict:
    """Count Time Machine snapshots by type (time_machine and os_update).
    Returns {"time_machine": N, "os_update": M}."""
    run = run or _tmutil
    rc, out = run("listlocalsnapshots", "/")
    if rc != 0:
        return {"time_machine": 0, "os_update": 0}
    return {
        "time_machine": len(TM_SNAPSHOT_RE.findall(out)),
        "os_update": len(OS_UPDATE_SNAPSHOT_RE.findall(out)),
    }


def trim_leaked_temp_dirs(roots: list[Path] | None = None, open_paths: set[str] | None = None,
                          now: float | None = None, min_age_s: float = PYTEST_TEMP_MIN_AGE_S) -> dict:
    """Trim leaked temp directories with known prefixes from top-level entries of temp roots.
    Reuses pytest trim logic (_open_paths, _tree_bytes, age-floor) but operates on
    top-level entries with KNOWN_TEMP_PREFIXES, not nested under pytest-of-*.
    Returns {"removed": [names], "kept": [{"name", "reason"}], "freed_bytes", "detail"}."""
    roots = pytest_temp_roots() if roots is None else roots
    now = time.time() if now is None else now
    removed, kept, freed = [], [], 0
    cands: list[tuple[Path, Path, float]] = []

    for root in roots:
        try:
            entries = [d for d in root.iterdir()
                      if any(d.name.startswith(p) for p in KNOWN_TEMP_PREFIXES)
                      and not d.is_symlink() and d.is_dir()]
        except OSError:
            continue
        for d in entries:
            try:
                t = _last_write(d)
            except OSError:
                continue
            if now - t < min_age_s:
                kept.append({"name": d.name, "reason": "written in the last hour"})
            else:
                cands.append((root, d, t))

    if not cands:
        return {"removed": [], "kept": kept, "freed_bytes": 0, "detail": "no old leaked temp folders"}

    opened = _open_paths() if open_paths is None else open_paths
    if opened is None:
        return {"removed": [], "kept": kept + [{"name": d.name, "reason": "open files unknown"} for _, d, _ in cands],
                "freed_bytes": 0, "detail": "kept all: could not list open files (lsof), so can't tell what is in use"}

    for _root, d, _t in cands:
        real = str(d.resolve())
        if any(p == real or p.startswith(real + "/") for p in opened):
            kept.append({"name": d.name, "reason": "a process has a file open inside it"})
            continue
        size = _tree_bytes(d)
        shutil.rmtree(d, ignore_errors=True)
        if d.exists():
            kept.append({"name": d.name, "reason": "could not remove all of it"})
            continue
        removed.append(d.name)
        freed += size

    return {"removed": removed, "kept": kept, "freed_bytes": freed,
            "detail": f"removed {len(removed)} leaked temp folder(s), {freed // 2**20} MiB"}


def thin_local_snapshots(run: Callable[..., tuple[int, str]] | None = None, now: datetime | None = None) -> dict:
    """Thin this Mac's local Time Machine snapshots, without sudo, once they are redundant (marvin#1439).

    2026-12-01: the Mini had 13 GiB free. Four hourly local snapshots held most of ~45 GB nobody could see, including
    the blocks of a simulator runtime deleted that day. One `tmutil thinlocalsnapshots` took it to 29 GiB. Time Machine
    makes one every hour and macOS thins only under pressure, so it creeps back; this runs in the nightly sweep.

    Thins only when the last backup to a real drive finished within TM_THIN_MAX_BACKUP_AGE_HOURS (and not in the
    future). A Mac with no drive backup (the laptop: "No destinations configured") keeps its snapshots, which may be its
    only copy. Returns {"ok", "before", "after", "thinned", "detail"}; ok is False only when the thin itself failed."""
    run = run or _tmutil
    now = now or datetime.now()  # tmutil names backups in local time
    out = {"ok": True, "before": 0, "after": 0, "thinned": 0, "detail": ""}
    try:
        rc, latest = run("latestbackup")
    except (OSError, subprocess.SubprocessError) as exc:
        return {**out, "detail": f"skipped: tmutil unavailable ({type(exc).__name__})"}
    m = TM_BACKUP_STAMP_RE.search(latest.strip()[-200:]) if rc == 0 else None
    try:
        backed_up = datetime.strptime(m.group(1), "%Y-%m-%d-%H%M%S") if m else None
    except ValueError:
        backed_up = None
    if backed_up is None:
        return {**out, "detail": "skipped: no completed backup to a drive, so local snapshots may be the only copy"}
    age_h = (now - backed_up).total_seconds() / 3600
    if age_h < -1:
        return {**out, "detail": f"skipped: last drive backup is dated in the future ({backed_up:%Y-%m-%d %H:%M})"}
    if age_h > TM_THIN_MAX_BACKUP_AGE_HOURS:
        return {**out, "detail": f"skipped: last drive backup is too old ({age_h:.0f} h)"}
    try:
        out["before"] = _tm_count(run)
        if not out["before"]:
            return {**out, "detail": "none to thin"}
        rc, msg = run("thinlocalsnapshots", "/", str(TM_THIN_BYTES), "4")
        if rc != 0:
            return {**out, "ok": False, "detail": f"thin failed (exit {rc}): {msg.strip()[:160]}"}
        out["after"] = _tm_count(run)
    except (OSError, subprocess.SubprocessError) as exc:
        return {**out, "ok": False, "detail": f"thin failed: {type(exc).__name__}"}
    out["thinned"] = max(out["before"] - out["after"], 0)
    if not out["thinned"]:
        return {**out, "detail": f"macOS kept all {out['before']}: still {out['after']} after the thin"}
    return {**out, "detail": f"thinned {out['thinned']} of {out['before']} (last drive backup {age_h:.0f} h ago)"}


def move_dev_clones_to_cold(drive, dry_run: bool = False, keep: list[str] | None = None) -> dict:
    """Move idle dev clones to the cold drive. Only clones older than COLD_DAYS with no
    uncommitted work, no worktrees, and not in use are moved. Returns {"moved": [...], "kept": [...], "detail": str}."""
    keep_names = set(keep or [])
    moved = []
    kept = []
    cwds = _cwds_in_use()
    resolve_bases = _resolve_clone_bases()
    if resolve_bases is None:
        return {"moved": [], "kept": [{"path": str(p), "reason": "could not load the project catalog"} for p in _dev_clones()],
                "detail": "skipped: could not load the project catalog"}
    # Repos with a pipeline task on this Mac, from the pipeline's own task records (the design's reuse of
    # _default_running; task_dispatch has no running_repos, so the draft skipped every run, #1456 review).
    running_repos = {repo for repo, _ in _default_running() if repo}

    for path in _dev_clones():
        if path.name in keep_names:
            kept.append({"path": str(path), "reason": "in --keep list"})
            continue

        age_hours = (time.time() - _clone_last_access(path)) / 3600
        wts = has_linked_worktrees(path)
        is_base = path in resolve_bases
        in_use = _in_use(path, cwds)
        repo = _repo_of(path)
        repo_running = repo in running_repos if repo else False

        action, reason = _decide_cold_clone(path, age_hours, wts, is_base, repo_running, in_use)

        if action is None:
            kept.append({"path": str(path), "reason": reason})
            continue

        if action == "whole":
            if not dry_run:
                try:
                    rels = sorted(os.listdir(path))
                    # Use full repo (owner/name) to avoid collisions between same-named repos from different owners
                    item_id_base = cold_store.slug(repo) if repo else cold_store.slug(path.name)
                    result = drive.pack(
                        path,
                        rels,
                        item_id=f"clone:{item_id_base}",
                        kind="clone",
                        project=repo,
                        source_of_truth=f"https://github.com/{repo}" if repo else None,
                        marker=True
                    )
                    moved.append({"path": str(path), "id": result["id"]})
                except cold_store.ColdError as err:
                    kept.append({"path": str(path), "reason": str(err)[:100]})
                    if err.code in (cold_store.UNREACHABLE, cold_store.NO_SPACE, cold_store.BUSY):
                        break  # stop processing on drive-level failures
            else:
                # Dry-run: use the same item_id logic as the real run for consistency
                item_id_base = cold_store.slug(repo) if repo else cold_store.slug(path.name)
                moved.append({"path": str(path), "id": f"(dry-run) clone:{item_id_base}"})

    return {
        "moved": moved,
        "kept": kept,
        "detail": f"moved {len(moved)} clone(s), kept {len(kept)}"
    }


def run_clone_mover() -> None:
    """Run the clone mover as part of the daily sweep, if a drive is configured."""
    try:
        drive = cold_store.default_drive()
        if drive is None:
            return
        result = move_dev_clones_to_cold(drive)
        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(OUTPUT_PATH, "a") as f:
            # Always log the result, whether moved or kept
            f.write(f"\n## {datetime.now(timezone.utc).isoformat()}\n\n- Dev clones: {result['detail']}\n")
            if result["moved"]:
                for m in result["moved"]:
                    f.write(f"  - moved: {m['path']} (id: {m['id']})\n")
            if result.get("kept"):
                for k in result["kept"][:5]:  # Show first 5 kept reasons to avoid verbosity
                    f.write(f"  - kept: {k.get('path', k.get('name', '?'))}: {k['reason']}\n")
    except cold_store.ColdError as exc:  # noqa: BLE001
        # Drive-level failures are noteworthy
        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(OUTPUT_PATH, "a") as f:
            f.write(f"\n## {datetime.now(timezone.utc).isoformat()}\n\n- Clone mover failed: {exc}\n")
    except Exception as exc:  # noqa: BLE001 -- never stops the sweep
        # Other errors are logged to stderr but don't stop the sweep
        print(f"[cleanup-sweep] clone mover failed: {exc}", file=sys.stderr)


def move_caches_to_cold(drive, caches: list[dict] | None = None, dry_run: bool = False) -> dict:
    """Move configured cache folders to the cold drive. Only moves caches that exist and aren't in use.
    Returns {"moved": [...], "kept": [...], "detail": str}."""
    moved = []
    kept = []
    cwds = _cwds_in_use()
    caches = caches or []

    for cache_config in caches:
        name = cache_config.get("name", "")
        path_str = cache_config.get("path", "")
        source_of_truth = cache_config.get("source_of_truth")

        if not name or not path_str:
            continue

        path = Path(path_str).expanduser()
        if not path.exists():
            kept.append({"name": name, "reason": "does not exist on this machine"})
            continue

        if _in_use(path, cwds):
            kept.append({"name": name, "reason": "in use by a running process"})
            continue

        if not dry_run:
            try:
                rels = sorted(os.listdir(path))
                result = drive.pack(
                    path,
                    rels,
                    item_id=f"cache:{cold_store.slug(name)}",
                    kind="cache",
                    replacement_cost="costly",
                    source_of_truth=source_of_truth,
                    marker=True
                )
                moved.append({"name": name, "id": result["id"]})
            except cold_store.ColdError as err:
                kept.append({"name": name, "reason": str(err)[:100]})
                if err.code in (cold_store.UNREACHABLE, cold_store.NO_SPACE, cold_store.BUSY):
                    break  # stop processing on drive-level failures
        else:
            moved.append({"name": name, "id": f"(dry-run) cache:{cold_store.slug(name)}"})

    return {
        "moved": moved,
        "kept": kept,
        "detail": f"moved {len(moved)} cache(s), kept {len(kept)}"
    }


def run_daily_sweep(
    list_claimed_open_issues: Callable[[], list[dict]] | None = None,
    list_worktrees: Callable[[], list[dict]] | None = None,
    pr_state: Callable[[str, str], str | None] | None = None,
    is_claimed: Callable[[str, int], bool] | None = None,
    release: Callable[[int, str], None] | None = None,
    remove_worktree: Callable[[dict], bool] | None = None,
    threshold_hours: float = STALE_THRESHOLD_HOURS,
    now: datetime | None = None,
    backup: Callable[[dict], str | None] | None = None,
    pull_only: bool | None = None,
) -> dict:
    """Cron entry point. Runs sweeps (claims, worktrees, disk ledger, disk trim),
    logs what was removed/released/kept for review (same visibility standard as
    cron_health.py), returns a summary. On a pull-only node (mac-mini-2012, ADR 0069; marvin#911) every step that
    writes GitHub or the synced ~/.claude is skipped and the log says so; the local, lossless ones still run.
    A GitHub failure (no token on this machine) skips the claim step with a log line instead of stopping the sweep."""
    pull_only = _is_pull_only() if pull_only is None else pull_only
    notes: list[str] = [PULL_ONLY_NOTE] if pull_only else []
    stale: list[dict] = []
    if not pull_only:
        try:
            stale = sweep_stale_claims(threshold_hours, list_claimed_open_issues, release, now)
        except gh_env.GhError as exc:
            notes.append(f"Stale claims not checked: {str(exc)[:200]}")
    worktrees = sweep_worktrees(list_worktrees, pr_state, is_claimed, remove_worktree, backup, can_push=not pull_only)
    try:
        simulators = sweep_simulators()
    except Exception as exc:  # noqa: BLE001 -- e.g. no Xcode on this machine; never stops the sweep
        simulators = {"removed": [], "review": [{"name": "(all simulators)", "reason": f"sweep failed: {str(exc)[:120]}"}]}

    # Disk ledger and trim (log separately via their own functions)
    try:
        import disk_ledger as dl  # noqa: E402
        dl.run_daily_ledger()
    except Exception:
        pass

    try:
        import disk_trim as dt  # noqa: E402
        dt.trim_with_logging(dry_run=False)
    except Exception:
        pass

    if not pull_only:
        _default_outcome_check()   # ticket promotion rewrites suggestions (the inbox pile, or suggestions.md before its import): never on the box

    compressed = _default_compress_transcripts()

    try:
        aerials_freed = trim_aerial_videos()
    except OSError:
        aerials_freed = 0

    try:
        pytest_temps = trim_pytest_temps()
    except Exception as exc:  # noqa: BLE001 -- never stops the sweep
        pytest_temps = {"removed": [], "freed_bytes": 0, "detail": f"pytest temp trim failed: {type(exc).__name__}"}

    try:
        leaked_temps = trim_leaked_temp_dirs()
    except Exception as exc:  # noqa: BLE001 -- never stops the sweep
        leaked_temps = {"removed": [], "freed_bytes": 0, "detail": f"leaked temp trim failed: {type(exc).__name__}"}

    try:
        tm = thin_local_snapshots()
    except Exception as exc:  # noqa: BLE001 -- never stops the sweep
        tm = {"ok": False, "before": 0, "detail": f"failed ({type(exc).__name__})"}
    if tm["before"] or not tm["ok"]:  # a routine skip (no drive backup, none to thin) is not news every night
        notes.append(f"Time Machine local snapshots: {tm['detail']}")

    if not pull_only:
        try:
            run_finished_mover()
        except Exception as exc:  # noqa: BLE001 -- a mover failure must not break the daily sweep
            notes.append(f"Cold drive mover failed: {type(exc).__name__}: {str(exc)[:200]}")
        try:
            run_clone_mover()
        except Exception as exc:  # noqa: BLE001 -- a mover failure must not break the daily sweep
            notes.append(f"Clone mover failed: {type(exc).__name__}: {str(exc)[:200]}")

    _write_log(stale, worktrees, simulators, compressed, aerials_freed, pytest_temps, notes, leaked_temps)
    return {"stale_claims_released": len(stale), "worktrees_removed": len(worktrees["removed"]),
            "worktrees_for_review": len(worktrees["review"]), "simulators_removed": len(simulators["removed"])}


def clear_rebuildable() -> dict:
    """First aid for a nearly full disk (2026-10-28: macOS's aerial wallpaper refilled the Mac mini between daily
    sweeps, 3-8 GB a day, and two Approves were refused). Runs only the trims this sweep already makes on disposable,
    rebuildable files, through the same functions: old aerial videos (trim_aerial_videos, keep the newest) and
    disk_trim's allowlisted caches (deny-first, and only below its own free-space floor). No rule of its own, and none
    of the other sweeps (claims, worktrees, simulators). Single flight with the daily sweep (same lock): while that
    runs, this returns at once and touches nothing. Called through purpose_metrics.FIRST_AID "disk-clear-rebuildable"
    by the merge gate's disk check and the health check's low-disk result. Logged to OUTPUT_PATH when it freed
    anything. Returns {"changed", "freed_bytes", "detail", "ok"}: ok is False when any trim failed, so the health check
    says first aid failed rather than "ok, freed 0 MiB" (marvin#1421)."""
    import fcntl
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK_PATH, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"changed": False, "freed_bytes": 0, "detail": "the cleanup sweep is already running on this Mac",
                    "ok": True}
        notes = []
        try:
            aerials = trim_aerial_videos()
        except OSError as exc:
            aerials, _ = 0, notes.append(f"aerial videos failed: {type(exc).__name__}")
        caches = 0
        try:
            import disk_trim
            r = disk_trim.trim_with_logging(dry_run=False)
            kb = r.get("total_kb_freed", 0) if isinstance(r, dict) else 0
            caches = kb * 1024 if isinstance(kb, int) and not isinstance(kb, bool) and kb > 0 else 0
        except Exception as exc:  # noqa: BLE001 -- a broken cache trim must not stop the video trim's result
            notes.append(f"caches failed: {type(exc).__name__}")
    freed = aerials + caches
    mib = lambda n: f"{n // 2**20} MiB"  # noqa: E731
    detail = f"freed {mib(freed)} (aerial videos {mib(aerials)}, caches {mib(caches)})" + (f"; {'; '.join(notes)}" if notes else "")
    if freed:
        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        existing = OUTPUT_PATH.read_text() if OUTPUT_PATH.exists() else "# MR pipeline cleanup sweep\n\n"
        OUTPUT_PATH.write_text(existing + f"\n## {datetime.now(timezone.utc).isoformat()}\n\n- First aid (disk nearly full): {detail}\n")
    return {"changed": freed > 0, "freed_bytes": freed, "detail": detail, "ok": not notes}


def main() -> dict:
    """launchd entry point, single flight (#586, the #457 main-health pattern): a sweep still running (say, stuck in a
    size walk) makes the next one return {"busy": True} at once instead of queueing. The flock dies with its process,
    so it can never go stale."""
    import fcntl
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK_PATH, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("[cleanup-sweep] another sweep is still running; skipped", file=sys.stderr)
            return {"busy": True}
        return run_daily_sweep()


if __name__ == "__main__":
    print(json.dumps(main()))
