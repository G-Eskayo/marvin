#!/usr/bin/env python3
"""Append-only disk-usage ledger for headroom forecasting (ADR 0056).

Tracks disk categories daily per machine: rebuildable caches, build output,
worktrees, models, iCloud cache, docker, user files, and other. Ledger lives
in ~/.claude/logs/disk-ledger.jsonl and is read by health_checks.py to
compute disk:headroom forecasts. Scheduled as part of the daily
cleanup-sweep job (lib/cleanup_sweep.py).

Every entry is one JSON line, keyed by machine ID and ISO date, so same-day
reruns overwrite (idempotent) but different days append.

Bounded size walks (#586 "Cleanup sweep leaves du processes hung on protected folders (TCC); add timeouts and
single-flight"): under launchd, macOS privacy (TCC) can make a read of ~/Documents, ~/Library/Containers or an iCloud
folder block forever instead of failing. Each du is therefore:
- probed first: a quick top-level listing (PROBE_TIMEOUT_S) decides whether this process may read the folder at all;
  one it may not is reported "not measured (protected)" and never walked;
- time-limited inside du itself: the child arms alarm() before exec, so the kernel ends it after DU_TIMEOUT_S even
  when the Python that started it is killed first (how ~9 du orphans sat under launchd for up to 15 h);
- run at nice +10.
A run is single flight: a non-blocking flock beside the ledger (the main-health pattern from #457), so a slow run
never has the next one queue behind it; the lock dies with its process and can't go stale.
Cost: O(1) extra processes per folder (probe + du), at most len(folders) x (PROBE_TIMEOUT_S + DU_TIMEOUT_S) wall time
in the worst case; memory O(top-level entries of one folder) for the probe output.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import signal
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_profile  # noqa: E402
from sandbox_orchestration import WORKTREES_ROOT  # noqa: E402

HOME = Path.home()
LEDGER_PATH = HOME / ".claude" / "logs" / "disk-ledger.jsonl"


DU_CMD = ["du", "-sk"]
DU_TIMEOUT_S = 600  # the sweep runs at night: minutes for a 50 GB folder, but never hours
PROBE_CMD = ["/bin/ls", "-f"]
PROBE_TIMEOUT_S = 10
NOT_MEASURED_PROTECTED = "not measured (protected)"
NOT_MEASURED_TIMED_OUT = "not measured (timed out)"
NOT_MEASURED_FAILED = "not measured (du failed)"


def _bounded(argv: list[str], timeout: int) -> tuple[int, str, str] | None:
    """Run argv at low priority with a hard time limit that lives in the child, so it holds even if this process
    dies. Returns (returncode, stdout, stderr), or None when it timed out or could not start."""
    def limit():  # runs in the child between fork and exec; alarm() survives exec and SIGALRM's default kills
        os.nice(10)
        signal.alarm(timeout)
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, errors="replace", preexec_fn=limit, start_new_session=True)
    except OSError:
        return None
    try:
        out, err = proc.communicate(timeout=timeout + 5)
    except subprocess.TimeoutExpired:  # belt and braces: the alarm should already have ended it
        proc.kill()
        proc.communicate()
        return None
    if proc.returncode == -signal.SIGALRM:
        return None
    return proc.returncode, out, err


def du_kb(path: Path, timeout: int | None = None) -> int | str:
    """KB used by path, 0 if it doesn't exist, or a "not measured (...)" reason. Never blocks past its limits."""
    path = Path(path)
    if not path.exists():
        return 0
    probe = _bounded([*PROBE_CMD, str(path)], PROBE_TIMEOUT_S)
    if probe is None or (probe[0] != 0 and "not permitted" in probe[2].lower()):
        return NOT_MEASURED_PROTECTED
    res = _bounded([*DU_CMD, str(path)], timeout or DU_TIMEOUT_S)
    if res is None:
        print(f"[disk_ledger] du gave up on {path} ({NOT_MEASURED_TIMED_OUT})", file=sys.stderr)
        return NOT_MEASURED_TIMED_OUT
    lines = res[1].strip().splitlines()
    parts = lines[-1].split() if lines else []
    return int(parts[0]) if parts and parts[0].isdigit() else 0


DU_MANY_TIMEOUT_S = 1800  # one walk of every path together (home is ~80 GB): longer than one folder's limit
GB_KB = 1048576


def du_many(paths: list[Path]) -> dict[str, int | str]:
    """KB per path from ONE du run, so a hard-linked file (pnpm store ↔ worktree node_modules, merge-gate copies)
    counts once, under the first path that reaches it (BSD du remembers inodes with more than one link across its
    arguments). Paths must not nest: du walks nested arguments twice. Each path is probed first; a protected one is
    reported, never walked. If the joint walk times out, each path is measured alone (links may then count twice)."""
    out: dict[str, int | str] = {}
    walk = []
    for p in map(Path, paths):
        if not p.exists():
            out[str(p)] = 0
            continue
        probe = _bounded([*PROBE_CMD, str(p)], PROBE_TIMEOUT_S)
        if probe is None or (probe[0] != 0 and "not permitted" in probe[2].lower()):
            out[str(p)] = NOT_MEASURED_PROTECTED
        else:
            walk.append(p)
    if not walk:
        return out
    res = _bounded([*DU_CMD, *map(str, walk)], DU_MANY_TIMEOUT_S)
    if res is None:
        print("[disk_ledger] joint du timed out; measuring each folder alone", file=sys.stderr)
        out.update({str(p): du_kb(p) for p in walk})
        return out
    for line in res[1].splitlines():
        kb, _, path = line.partition("\t")
        if kb.strip().isdigit():
            out[path.strip()] = int(kb)
    for p in walk:
        out.setdefault(str(p), NOT_MEASURED_FAILED)
    return out


def _find_dirs_named(root: Path, name: str) -> list[Path]:
    """Locate directories named `name` under `root`, without descending into matches.
    Uses same pruning-walk pattern as complement()."""
    result = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return result
    for item in names:
        p = root / item
        if p.is_symlink():
            continue
        if item == name and p.is_dir():
            result.append(p)
        elif p.is_dir():
            result.extend(_find_dirs_named(p, name))
    return result


def complement(root: Path, covered: set[Path]):
    """The paths under root that no covered path includes, as large as possible and never nested: a folder holding a
    covered path is opened one level, anything else is taken whole. Symlinks are skipped (their target is counted
    where it lives)."""
    covered = {Path(c) for c in covered}

    def holds(p):
        return any(p in c.parents for c in covered)

    def walk(d):
        try:
            names = sorted(os.listdir(d))
        except OSError:
            return
        for name in names:
            p = d / name
            if p.is_symlink() or p in covered:
                continue
            if holds(p):
                yield from walk(p)
            else:
                yield p
    yield from walk(Path(root))


def system_volumes(df_text: str, data_mount: str = "/System/Volumes/Data") -> dict[str, int]:
    """From `df -k -P`: the macOS volumes sharing the Data volume's APFS container (they all draw on the same free
    space). Each volume once (the sealed system shows as / and again as Update/mnt1; a snapshot as diskNsMsK)."""
    rows = []
    for line in (df_text or "").splitlines()[1:]:
        f = line.split()
        if len(f) >= 6 and f[0].startswith("/dev/") and f[2].isdigit():
            rows.append((f[0][5:], int(f[2]), " ".join(f[5:])))
    data = next((r for r in rows if r[2] == data_mount), None)
    if data is None:
        return {}
    container = re.match(r"(disk\d+)", data[0]).group(1)
    out = {"system_volumes": 0, "swap_vm": 0, "data_volume": data[1]}
    seen = set()
    for dev, used, mount in rows:
        base = re.match(r"(disk\d+s\d+)", dev)
        if not base or not dev.startswith(container + "s") or mount == data_mount:
            continue
        if not (mount == "/" or mount.startswith("/System/Volumes/")) or base.group(1) in seen:
            continue
        seen.add(base.group(1))
        out["swap_vm" if mount == "/System/Volumes/VM" else "system_volumes"] += used
    return out


def _df_text() -> str:
    res = _bounded(["/bin/df", "-k", "-P"], 30)
    return res[1] if res else ""


def swap_used_kb() -> int | None:
    try:
        text = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r"used = ([\d.]+)M", text)
        return int(float(m.group(1)) * 1024) if m else None
    except (OSError, subprocess.SubprocessError):
        return None


def _default_du_kb(path: Path) -> int | str:
    """du exits 1 when any subfolder is unreadable but still prints the total, so the total is kept whatever the exit
    code; and a 5 s timeout read big folders as 0. Both hid ~/Library/Developer (33 GB) as 0 (2026-10-14)."""
    return du_kb(path)


def code_tracked_kb(repo_root: Path = None) -> int:
    """Sum of `git ls-files` byte sizes in ~/.agents (tracked files only), converted to KB.
    Precise "tracked files," not a `du` approximation. Used by marvin size tracking."""
    repo_root = repo_root or HOME / ".agents"
    if not repo_root.exists():
        return 0
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "-z"],
            capture_output=True, timeout=30
        )
        if proc.returncode != 0:
            return 0
        total_bytes = 0
        for path_bytes in proc.stdout.split(b"\0"):
            if not path_bytes:
                continue
            try:
                path = repo_root / path_bytes.decode("utf-8", errors="replace")
                if path.exists():
                    total_bytes += path.stat().st_size
            except (OSError, AttributeError):
                pass
        return total_bytes // 1024
    except (OSError, subprocess.SubprocessError):
        return 0


SYSTEM_PATHS = {"applications": Path("/Applications"), "homebrew": Path("/opt/homebrew"),
                "library_root": Path("/Library")}
TEMP_ROOT = Path("/private/var/folders")
USER_TEMP = Path(os.environ.get("TMPDIR") or "/tmp")
# Copies made with APFS clones share their blocks: du counts each at full size, deleting one frees almost nothing
# (2026-12-04: 55 merge-gate copies read 36 GB; removing 19 freed 0 MB). Counted, never sized.
CLONE_PREFIXES = ("mr-merge-gate-",)


def _clone_copies() -> list[Path]:
    try:
        return [USER_TEMP / n for n in os.listdir(USER_TEMP) if n.startswith(CLONE_PREFIXES)]
    except OSError:
        return []


def measure_categories(du: callable = None, not_measured: list | None = None, df_text: str | None = None,
                       breakdown: dict | None = None, du_batch: callable = None,
                       extra: dict | None = None) -> dict[str, int]:
    r"""Measure disk usage by category (all in KB).

    - rebuildable_caches: npm, pnpm, pip caches and all of ~/Library/Caches
    - build_output: .build, .swiftpm, node_modules (not from worktrees)
    - worktrees: all pipeline worktrees under WORKTREES_ROOT
    - models: .ollama, .cache/huggingface, other ML model stores
    - icloud_cache: ~/Library/Mobile\ Documents (synced iCloud data)
    - docker: from `docker system df --format '{{json .}}'`
    - user_files: Documents, Desktop, Pictures, Downloads, ~/Library/Messages, ~/Library/Photos
    - xcode: ~/Library/Developer (simulators, DerivedData, device support; builder simulators leak here)
    - app_support: ~/Library/Application Support, Containers, Group Containers (app data, VM bundles, wallpapers)
    - other: everything else, filled in by with_other() once the disk's used space is known

    If du callable is provided, use it instead of subprocess (for testing). A folder du could not measure (a
    "not measured (...)" string) adds nothing and is appended to not_measured as {"path", "reason"}.
    """
    skipped = not_measured if not_measured is not None else []
    big = breakdown if breakdown is not None else {}
    lib = HOME / "Library"
    plan: list[tuple[str, Path]] = [
        ("rebuildable_caches", HOME / ".npm" / "_cacache"), ("rebuildable_caches", HOME / ".pnpm-store"),
        ("rebuildable_caches", HOME / ".cache" / "pip"),
        ("rebuildable_caches", lib / "Caches"),  # Homebrew, Electron, SwiftPM and every app's cache
        ("worktrees", WORKTREES_ROOT),
        ("models", HOME / ".ollama"), ("models", HOME / ".cache" / "huggingface"),
        ("icloud_cache", lib / "Mobile Documents"),
        # Messages and Photos live under ~/Library: a "~/Messages" entry here missed 53 GB on the laptop (2026-10-14)
        *[("user_files", HOME / d) for d in ["Documents", "Desktop", "Pictures", "Downloads", "Library/Messages",
                                              "Library/Photos"]],
        # Found 2026-10-14: 18 GB of simulators, wallpapers and app data grew on the mini with no category to show it
        ("xcode", lib / "Developer"),
        *[("app_support", lib / d) for d in ["Application Support", "Containers", "Group Containers"]],
    ]
    # ticket 1574: everything else in home, taken whole at the highest level no named folder sits under, so the
    # paths never nest and the home is counted exactly once.
    named = {p for _, p in plan}
    plan += [("home_other", p) for p in complement(HOME, named)]
    plan += [(cat, p) for cat, p in SYSTEM_PATHS.items()]
    clones = _clone_copies()
    plan += [("temp", p) for p in complement(TEMP_ROOT, set(clones))]
    if extra is not None:
        extra["clone_copies"] = len(clones)

    if du is not None:                     # tests, and the old per-folder path
        sizes = {str(p): du(p) for _, p in plan}
    else:
        sizes = (du_batch or du_many)([p for _, p in plan])

    result = {k: 0 for k in ("rebuildable_caches", "build_output", "worktrees", "models", "icloud_cache", "docker",
                             "user_files", "xcode", "app_support", "home_other", *SYSTEM_PATHS, "temp", "system_volumes",
                             "swap_vm", "other")}
    for cat, p in plan:
        kb = sizes.get(str(p), 0)
        if not isinstance(kb, int):
            skipped.append({"path": str(p), "reason": str(kb or NOT_MEASURED_FAILED)})
            continue
        result[cat] += kb
        if cat == "home_other" and kb >= GB_KB:
            big[p.relative_to(HOME).as_posix()] = kb

    vols = system_volumes(_df_text() if df_text is None else df_text)
    result["system_volumes"] = vols.get("system_volumes", 0)
    result["swap_vm"] = vols.get("swap_vm", 0)

    # Docker
    try:
        proc = subprocess.run(
            ["docker", "system", "df", "--format", "{{json .}}"],
            capture_output=True, text=True, timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            if isinstance(data, dict):
                for section in ["Volumes", "Containers", "Images"]:
                    for item in data.get(section, []):
                        try:
                            result["docker"] += int(item.get("Size", "").split()[0])
                        except (ValueError, IndexError):
                            pass
    except Exception:
        pass
    return result


def measure_marvin_breakdown(categories: dict[str, int], du_batch: callable = None, not_measured: list | None = None
                             ) -> tuple[dict[str, int | str], dict[str, dict[str, int | str]]]:
    """Measure MARVIN-specific disk usage breakdown: venv, node_modules dirs, graphify-out, ~/.claude/* folders.
    Returns (parts: dict[str,int], folders: dict[str, dict[str,int]]) where:
    - parts: KB per part (venv, node_modules, graphify_out, transcripts, chroma, logs, sync_repo, worktrees_clones,
      worktrees_pipeline), or a "not measured (...)" reason when any of its folders failed: never a 0 that isn't one.
      An absent folder is an honest 0. Borrowed models are never a part (design test 5): the caller files them under
      marvin.borrowed.
    - folders: detailed folder breakdown per part for drill-down, each a KB number or its reason.
    Each failed path is also appended to `not_measured` ({"path", "reason"}), as measure_categories does.

    Reuses categories["worktrees"] and categories["models"] already measured by the caller (not re-measured).
    Uses one batched du_many call for efficiency."""

    claude_root = HOME / ".claude"
    projects_root = claude_root / "projects"
    chroma_root = claude_root / "chroma"
    logs_root = claude_root / "logs"

    parts: dict[str, int] = {}
    folders: dict[str, dict[str, int]] = {}

    # Plan: collect all paths to measure in one batch
    measure_plan: list[tuple[str, str, Path]] = []  # (part, label, path)

    # venv
    measure_plan.append(("venv", "venv", HOME / ".agents" / "venv"))

    # node_modules directories anywhere under ~/.agents
    node_modules_dirs = _find_dirs_named(HOME / ".agents", "node_modules")
    for nd in node_modules_dirs:
        measure_plan.append(("node_modules", str(nd.relative_to(HOME)), nd))

    # graphify-out
    measure_plan.append(("graphify_out", "graphify-out", HOME / ".agents" / "graphify-out"))

    # ~/.claude subfolders (projects, chroma, logs)
    if projects_root.exists():
        measure_plan.append(("transcripts", "projects", projects_root))
    if chroma_root.exists():
        measure_plan.append(("chroma", "chroma", chroma_root))
    if logs_root.exists():
        measure_plan.append(("logs", "logs", logs_root))

    # ~/.claude/worktrees (agent worktrees separate from pipeline ones in categories["worktrees"])
    claude_worktrees = claude_root / "worktrees"
    if claude_worktrees.exists():
        measure_plan.append(("worktrees_clones", "claude/worktrees", claude_worktrees))

    # sync_repo
    sync_git = HOME / ".claude-sync.git"
    if sync_git.exists():
        measure_plan.append(("sync_repo", "sync.git", sync_git))

    # Measure all paths in one batch
    paths = [p for _, _, p in measure_plan]
    sizes = (du_batch or du_many)(paths)

    # Accumulate into parts and folders. One failed folder makes its whole part "not measured": a sum missing a folder
    # would understate the part and draw a drop that never happened.
    for part, label, path in measure_plan:
        kb = sizes.get(str(path), 0)
        folders.setdefault(part, {})[label] = kb
        if not isinstance(kb, int):
            reason = str(kb or NOT_MEASURED_FAILED)
            folders[part][label] = reason
            parts[part] = reason
            if not_measured is not None:
                not_measured.append({"path": str(path), "reason": reason})
        elif isinstance(parts.get(part, 0), int):
            parts[part] = parts.get(part, 0) + kb

    # Reused from the caller's categories (not re-measured); absent there means it wasn't measured, not that it's empty.
    worktrees = categories.get("worktrees")
    parts["worktrees_pipeline"] = worktrees if isinstance(worktrees, int) else NOT_MEASURED_FAILED

    # A part whose folders don't exist (no chroma yet, no agent worktrees) was looked for and is empty.
    for part in ("venv", "node_modules", "graphify_out", "transcripts", "chroma", "logs", "sync_repo", "worktrees_clones"):
        parts.setdefault(part, 0)

    return parts, folders


def with_other(categories: dict[str, int], used_kb: int) -> dict[str, int]:
    """"other" = used space no named category explains (macOS, apps, unlisted folders). It was declared but never
    computed, so it always read 0 and anything outside the named folders was invisible."""
    named = sum(v for k, v in categories.items() if k != "other")
    return {**categories, "other": max(0, used_kb - named)}


def append_entry(
    categories: dict[str, int],
    free_kb: int,
    total_kb: int,
    device: str | None = None,
    now: datetime | None = None,
    path: Path = LEDGER_PATH,
    not_measured: list | None = None,
    cold_drive: dict | None = None,
    extra: dict | None = None,
) -> None:
    """Append one entry to the ledger (JSONL format).

    Same-device-per-day entries overwrite (idempotent), but different days
    append, creating an append-only ledger. Keyed by registry_id() and ISO
    date so reruns on the same day replace.
    """
    device = device or machine_profile.registry_id()
    now = now or datetime.now(timezone.utc)
    iso_date = now.date().isoformat()

    entry = {
        "device": device,
        "date": iso_date,
        "timestamp": now.isoformat(),
        "free_kb": free_kb,
        "total_kb": total_kb,
        "categories": categories,
    }
    if not_measured:
        entry["not_measured"] = not_measured
    entry.update({k: v for k, v in (extra or {}).items() if v is not None})
    if cold_drive is not None:
        entry["cold_drive"] = cold_drive  # its own field: `categories` are shares of the internal disk

    path.parent.mkdir(parents=True, exist_ok=True)

    # Read existing entries, filter out today's entry for this device, append new one
    existing = []
    if path.exists():
        for line in path.read_text().strip().split("\n"):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not (row.get("device") == device and row.get("date") == iso_date):
                    existing.append(row)
                else:   # the movers' tallies survive a re-measure
                    for tally in ("moved_to_cold_kb", "offloaded_kb"):
                        if row.get(tally):
                            entry[tally] = row[tally]
            except json.JSONDecodeError:
                pass

    existing.append(entry)

    lines = [json.dumps(e) for e in existing]
    path.write_text("\n".join(lines) + "\n" if lines else "")


def _cold_drive_record() -> dict | None:
    import cold_drive  # lib/cold_drive.py (marvin#1420)
    return cold_drive.ledger_record()


def cold_drive_or_none() -> dict | None:
    """The cold drive's ledger record; a failure there never costs the internal disk's daily entry."""
    try:
        return _cold_drive_record()
    except Exception as e:  # noqa: BLE001
        print(f"[disk_ledger] cold drive not recorded: {e}", file=sys.stderr)
        return None


def add_moved_to_cold(kb: int, device: str | None = None, now: datetime | None = None,
                      path: Path = LEDGER_PATH) -> None:
    """Add kb to today's `moved_to_cold_kb` (internal disk freed by the cold drive mover, marvin#1437). With no entry
    yet today, one is started with free/total read now and its categories marked not measured; the daily run fills
    them in later and keeps the tally."""
    _add_to_today(lambda today: today.__setitem__("moved_to_cold_kb", int(today.get("moved_to_cold_kb") or 0) + int(kb)),
                  device, now, path)


def add_offloaded(kb_by_category: dict[str, int], device: str | None = None, now: datetime | None = None,
                  path: Path = LEDGER_PATH) -> None:
    """Add to today's `offloaded_kb` {category: KB} (cold offload, marvin#1789: hand_worktrees, build_output,
    simulators). Kept like moved_to_cold_kb: it survives the daily re-measure."""
    def add(today):
        tally = dict(today.get("offloaded_kb") or {})
        for cat, kb in kb_by_category.items():
            tally[cat] = int(tally.get(cat) or 0) + int(kb)
        today["offloaded_kb"] = tally
    _add_to_today(add, device, now, path)


def _add_to_today(update, device: str | None, now: datetime | None, path: Path) -> None:
    device = device or machine_profile.registry_id()
    now = now or datetime.now(timezone.utc)
    iso_date = now.date().isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = []
        if path.exists():
            for line in path.read_text().splitlines():
                try:
                    rows.append(json.loads(line)) if line.strip() else None
                except json.JSONDecodeError:
                    pass
        today = next((r for r in rows if r.get("device") == device and r.get("date") == iso_date), None)
        if today is None:
            stat = os.statvfs(HOME)
            today = {"device": device, "date": iso_date, "timestamp": now.isoformat(),
                     "free_kb": (stat.f_bavail * stat.f_frsize) // 1024,
                     "total_kb": (stat.f_blocks * stat.f_frsize) // 1024, "categories": {}, "not_measured": ["all"]}
            rows.append(today)
        update(today)
        tmp = path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(r) + "\n" for r in rows))
        os.replace(tmp, path)


def run_daily_ledger() -> dict:
    """Cron entry point: measure all categories, append to ledger, return summary.

    Called from cleanup_sweep.run_daily_sweep() with both other sweeps, so
    the whole daily job logs together. Single flight: if another run holds the lock, returns {"busy": True} at once.
    """
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(LEDGER_PATH.with_suffix(".lock"), "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("[disk_ledger] another run is still measuring; skipped", file=sys.stderr)
            return {"busy": True}
        not_measured: list = []
        breakdown: dict = {}
        found: dict = {}
        categories = measure_categories(not_measured=not_measured, breakdown=breakdown, extra=found)

        stat = os.statvfs(HOME)
        total_kb = (stat.f_blocks * stat.f_frsize) // 1024
        free_kb = (stat.f_bavail * stat.f_frsize) // 1024
        categories = with_other(categories, total_kb - free_kb)

        # Measure MARVIN-specific breakdown
        marvin_parts, marvin_folders = measure_marvin_breakdown(categories, not_measured=not_measured)

        now = datetime.now(timezone.utc)
        cold = cold_drive_or_none()
        extra_data = {
            "home_breakdown": breakdown,
            "swap_used_kb": swap_used_kb(),
            **found,
            "marvin": {"parts": marvin_parts, "folders": marvin_folders, "borrowed": {
                "models": categories.get("models", 0)
            }}
        }
        append_entry(categories, free_kb, total_kb, device=None, now=now, path=LEDGER_PATH, not_measured=not_measured,
                     cold_drive=cold, extra=extra_data)

        return {
            "timestamp": now.isoformat(),
            "device": machine_profile.registry_id(),
            "free_kb": free_kb,
            "total_kb": total_kb,
            "categories": categories,
            "not_measured": not_measured,
            "cold_drive": cold,
            "marvin": extra_data.get("marvin"),
        }


if __name__ == "__main__":
    import json as json_
    summary = run_daily_ledger()
    print(json_.dumps(summary, indent=2))
