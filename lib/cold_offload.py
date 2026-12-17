#!/usr/bin/env python3
"""Cold offload (marvin#1789): the disk users on the Mac mini that the worktree mover (marvin#1437) didn't reach.

On 2026-12-17 the internal disk got down to 1.2 GB with the cold drive 5.1 TB free; these had to be cleared by hand.
Three parts, each by its replacement-cost tier (ADR 0065):

1. Hand-made worktrees (interactive sessions' `git worktree add` into ~/Developer): the same "done" rule as pipeline
   worktrees, through the same mover (cleanup_sweep.move_worktrees_to_cold): PR merged or closed, nothing
   uncommitted or untracked, HEAD on GitHub -> ignored output packed onto the drive (copy -> verify -> delete), then
   `git worktree remove`. A dirty one is KEPT, never backed up: unlike a pipeline run, an interactive session's
   leftover edits may be work a person means to come back to (irreplaceable tier). Never touched: the main checkout,
   a locked or detached worktree, one any process has its cwd or an open file in, one with commits not on GitHub,
   and every worktree when lsof can't say who is inside (fails closed). Needs the drive.
2. Git-ignored build output (`.build`, `DerivedData`, `node_modules`) in clones and hand-made worktrees under
   ~/Developer, idle more than `build_output_idle_days` (default 3): disposable, deleted (not packed). Idle = no write
   anywhere in the folder and no commit/checkout in that tree for that long. Each is re-checked with
   `git check-ignore`; links are never followed; anything a process has open inside is kept.
3. Simulators shut down and not booted in `simulator_idle_days`: costly tier, so `xcrun simctl erase` runs only when
   the internal disk is below disk_trim's low-space threshold (ADR 0056), with a log line saying how to get it back.

Ollama's models are NOT moved here: lib/ollama_cold_bench.py measures the load cost first, the switch is the owner's.

Free space is judged by df (statvfs), never du: APFS clones make du overcount (memory: apfs-clones-du-overcount).
Sizes listed per item are estimates from the block walk.

Cost per run: one lsof, one `git ls-files` per tree under the roots, one walk of each build folder that is a candidate
(O(files in it)), one GitHub lookup per hand-made worktree, one simctl list: O(items).

    marvin-cold drive offload --dry-run      # list what it would do; changes nothing
    marvin-cold drive offload                # do it (the daily cleanup sweep also runs it)
"""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cleanup_sweep as cs  # noqa: E402

OFFLOAD_STATUS_PATH = Path.home() / ".claude" / "logs" / "offload-status.json"
DEFAULTS = {
    "hand_worktree_roots": ["~/Developer"],
    "build_dir_names": [".build", "DerivedData", "node_modules"],
    "build_output_idle_days": 3,
    "simulator_idle_days": 7,
    "simulator_min_bytes": 100 * 10**6,
}
HOW_BACK_SIM = "boot it and reinstall the app to get it back (the device and its runtime stay)"
DAY = 86400


def offload_config(cfg: dict | None = None) -> dict:
    """config/cold_store.json drive.offload over DEFAULTS."""
    if cfg is None:
        import cold_store
        cfg = cold_store.load_config()
    return {**DEFAULTS, **(((cfg or {}).get("drive") or {}).get("offload") or {})}


def _roots(roots: list | None, cfg: dict) -> list[Path]:
    return [Path(os.path.expanduser(str(r))) for r in (roots if roots is not None else cfg["hand_worktree_roots"])]


def _inside(path: Path, opened: set[str]) -> bool:
    """Does any open path (a cwd or an open file) sit at or under `path`? Prefix-safe: `wt-273-minutes` is not in
    `wt-273`."""
    p = str(Path(path).resolve())
    return any(o == p or o.startswith(p + "/") for o in opened)


def _under_pipeline_roots(path: Path) -> bool:
    rp = Path(path).resolve()
    return any(rp == r.resolve() or rp.is_relative_to(r.resolve()) for r in cs.worktree_roots())


def git_trees(roots: list[Path]) -> list[tuple[Path, bool]]:
    """(folder, is_linked_worktree) for each git tree one level under the roots. Links are not followed (a link to a
    worktree elsewhere isn't this folder's to move); pipeline and helper worktree roots are left to their mover."""
    out = []
    for root in roots:
        try:
            entries = sorted(root.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.is_symlink() or not e.is_dir():
                continue
            g = e / ".git"
            if g.is_symlink() or not (g.is_dir() or g.is_file()) or _under_pipeline_roots(e):
                continue
            out.append((e, g.is_file()))
    return out


# ---- 1. hand-made worktrees -------------------------------------------------------------------------------------

def list_hand_worktrees(roots: list[Path], opened: set[str] | None) -> list[dict]:
    """The linked worktrees one level under the roots, in cleanup_sweep's worktree shape. One that must stay gets
    "keep_reason". opened None (lsof failed) keeps every one: no idle rule guards these."""
    out = []
    for path, linked in git_trees(roots):
        if not linked:
            continue   # the main checkout of a repo: never moved
        wt = cs.describe_worktree(path, opened or set())
        if wt is None:
            out.append({"path": path, "keep_reason": "no branch (detached HEAD): no PR to match"})
            continue
        if wt.get("broken"):
            out.append(wt)
            continue
        gitdir = cs._git(path, "rev-parse", "--absolute-git-dir").stdout.strip()
        if opened is None:
            wt["keep_reason"] = "can't tell which folders running processes use (lsof failed), so none is moved"
        elif _inside(path, opened):
            wt["keep_reason"] = "a process is working inside it (cwd or open file)"
        elif gitdir and (Path(gitdir) / "locked").exists():
            wt["keep_reason"] = "locked (git worktree lock)"
        out.append(wt)
    return out


def move_hand_worktrees(drive, roots: list[Path] | None = None, opened: set[str] | None = frozenset(),
                        dry_run: bool = False, pr_state: Callable | None = None, remove_worktree: Callable | None = None,
                        log_path: Path | None = None, ledger: Callable[[int], None] | None = None,
                        running: Callable[[], set] | None = None) -> dict:
    """Hand-made worktrees through the pipeline mover, policy "done", removed even with no build output. Never backs
    anything up: a dirty or unpushed one is kept."""
    cfg = offload_config()
    roots = _roots(roots, cfg)
    opened = None if opened is None else set(opened)
    return cs.move_worktrees_to_cold(
        drive, list_worktrees=lambda: list_hand_worktrees(roots, opened), pr_state=pr_state,
        is_claimed=lambda r, n: False if n is None else cs._default_is_claimed(r, n),
        running=running, remove_worktree=remove_worktree, policy="done", dry_run=dry_run, log_path=log_path,
        ledger=ledger, min_move_bytes=0, item_prefix="hand-worktree", remove_done_without_output=True,
        backup=lambda wt: (None, "hand-made worktrees are never backed up"))


# ---- 2. idle build output ---------------------------------------------------------------------------------------

def _git_activity(tree: Path) -> float:
    """Newest commit/checkout/reset in this tree: its HEAD, ORIG_HEAD and HEAD reflog. Not the index (any `git status`
    rewrites it) and not FETCH_HEAD (background fetches)."""
    gitdir = cs._git(tree, "rev-parse", "--absolute-git-dir").stdout.strip()
    newest = 0.0
    for n in ("HEAD", "ORIG_HEAD", "logs/HEAD"):
        try:
            newest = max(newest, os.lstat(Path(gitdir) / n).st_mtime) if gitdir else newest
        except OSError:
            pass
    return newest


def _walk(path: Path) -> tuple[int, float]:
    """(bytes on disk, newest mtime) of a folder, links not followed. One walk: O(files)."""
    total, newest = 0, os.lstat(path).st_mtime
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        for name in dirnames + filenames:
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            total += getattr(st, "st_blocks", 0) * 512 or st.st_size
            newest = max(newest, st.st_mtime)
    return total, newest


def _ignored_build_dirs(tree: Path, names: set[str]) -> list[str]:
    """Ignored folders in this tree named like build output. `ls-files` only reads (status would rewrite the index)."""
    r = cs._git(tree, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory")
    if r.returncode != 0:
        return []
    return sorted(e.rstrip("/") for e in r.stdout.split("\0") if e.endswith("/") and Path(e.rstrip("/")).name in names)


def build_output_candidates(roots: list[Path], opened: set[str] | None, names: set[str], idle_days: float,
                            now: float | None = None) -> tuple[list[dict], list[dict]]:
    now = time.time() if now is None else now
    cands, kept = [], []
    for tree, _linked in git_trees(roots):
        rels = _ignored_build_dirs(tree, names)
        if not rels:
            continue
        active = _git_activity(tree)
        top = str(tree.resolve())
        for rel in rels:
            p = tree / rel
            item = {"path": str(p), "tree": str(tree), "rel": rel}
            if p.is_symlink() or not p.is_dir():
                continue   # a link to a shared cache frees nothing here and is never followed
            if cs._git(tree, "check-ignore", "-q", rel).returncode != 0:
                kept.append({**item, "reason": "git doesn't ignore it"})
                continue
            if cs._git(p.parent, "rev-parse", "--show-toplevel").stdout.strip() != top:
                kept.append({**item, "reason": "belongs to another git tree"})
                continue
            if opened is None:
                kept.append({**item, "reason": "can't tell what is open (lsof failed)"})
                continue
            if _inside(p, opened):
                kept.append({**item, "reason": "a process has a file or its cwd inside it"})
                continue
            if now - active < idle_days * DAY:
                kept.append({**item, "reason": f"commit or checkout in the last {idle_days:g} days"})
                continue
            size, newest = _walk(p)
            if now - newest < idle_days * DAY:
                kept.append({**item, "reason": f"written in the last {idle_days:g} days", "bytes": size})
                continue
            cands.append({**item, "bytes": size, "idle_days": (now - max(newest, active)) / DAY})
    return cands, kept


def drop_idle_build_output(roots: list[Path] | None = None, opened: set[str] | None = frozenset(),
                           dry_run: bool = False, now: float | None = None) -> dict:
    """Delete idle git-ignored build output (disposable tier: the next build makes it again)."""
    cfg = offload_config()
    roots = _roots(roots, cfg)
    cands, kept = build_output_candidates(roots, None if opened is None else set(opened),
                                          set(cfg["build_dir_names"]), float(cfg["build_output_idle_days"]), now)
    out = {"would_remove": [], "removed": [], "kept": kept, "freed_bytes": 0}
    for c in cands:
        if dry_run:
            out["would_remove"].append(c)
            continue
        if cs.drop_build_output(Path(c["tree"]), [c["rel"]]):   # re-checks check-ignore; links unlinked, never followed
            out["removed"].append(c)
            out["freed_bytes"] += c["bytes"]
        else:
            kept.append({**c, "reason": "drop_build_output refused it"})
    return out


# ---- 3. idle simulators -----------------------------------------------------------------------------------------

def _default_list_sims() -> list[dict]:
    devices = cs._simctl_json("devices").get("devices", {})
    return [d for ds in devices.values() for d in ds]


def _default_erase(sim: dict) -> bool:
    return subprocess.run(["xcrun", "simctl", "erase", sim["udid"]], capture_output=True, timeout=300).returncode == 0


def _default_disk_low() -> bool:
    import disk_trim
    return disk_trim.get_disk_free_pct() < disk_trim.DISK_YELLOW_BELOW_PCT


def _booted_at(sim: dict) -> float | None:
    raw = sim.get("lastBootedAt")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def erase_idle_simulators(dry_run: bool = False, list_sims: Callable | None = None, erase: Callable | None = None,
                          disk_low: Callable[[], bool] | None = None, now: float | None = None,
                          idle_days: float | None = None, min_bytes: int | None = None) -> dict:
    """Erase shut-down simulators not booted in idle_days (costly tier): only when the disk is short of space."""
    cfg = offload_config() if idle_days is None or min_bytes is None else {}
    idle_days = float(cfg["simulator_idle_days"]) if idle_days is None else idle_days
    min_bytes = int(cfg["simulator_min_bytes"]) if min_bytes is None else min_bytes
    now = time.time() if now is None else now
    out = {"would_erase": [], "erased": [], "kept": [], "freed_bytes": 0}
    sims = (list_sims or _default_list_sims)()
    if not sims:
        return out
    if not (disk_low or _default_disk_low)():
        out["kept"] = [{"name": s.get("name"), "reason": "the disk has room (simulators are costly tier)"} for s in sims]
        return out
    for s in sims:
        name, size = s.get("name"), s.get("dataPathSize")
        booted = _booted_at(s)
        item = {"name": name, "udid": s.get("udid"), "bytes": size if isinstance(size, int) else 0}
        if s.get("state") != "Shutdown":
            reason = f"state {s.get('state')}"
        elif s.get("isAvailable") is False:
            reason = "its runtime is unavailable (the simulator sweep handles those)"
        elif not isinstance(size, int) or size < min_bytes:
            reason = f"under {min_bytes / 1e6:.0f} MB of data"
        elif booted is not None and now - booted < idle_days * DAY:
            reason = f"booted in the last {idle_days:g} days"
        else:
            reason = None
        if reason:
            out["kept"].append({**item, "reason": reason})
            continue
        item["how_back"] = HOW_BACK_SIM
        if dry_run:
            out["would_erase"].append(item)
        elif (erase or _default_erase)(s):
            out["erased"].append(item)
            out["freed_bytes"] += item["bytes"]
        else:
            out["kept"].append({**item, "reason": "simctl erase failed"})
    return out


# ---- the whole run ----------------------------------------------------------------------------------------------

def df_free_bytes(path: Path | None = None) -> int:
    """Free bytes as df reports them (statvfs), never du."""
    st = os.statvfs(path or Path.home())
    return st.f_bavail * st.f_frsize


def _default_record(kb_by_category: dict[str, int]) -> None:
    import disk_ledger
    disk_ledger.add_offloaded(kb_by_category)


def _log(out: dict, path: Path) -> None:
    w, b, s = out["worktrees"], out["build_output"], out["simulators"]
    lines = [f"- Hand-made worktree moved to the cold drive and removed ({m['reason']}): `{m['path']}`, "
             f"{m['bytes'] / 1e9:.2f} GB of output packed" for m in w.get("moved", [])]
    lines += [f"- Hand-made worktree kept ({k['reason']}): `{k['path']}`" for k in w.get("kept", [])]
    if w.get("stopped"):
        lines.append(f"- Hand-made worktrees skipped: {w['stopped']}")
    lines += [f"- Build output deleted (idle {c['idle_days']:.0f} days, git-ignored; the next build makes it again): "
              f"`{c['path']}`, ~{c['bytes'] / 1e9:.2f} GB" for c in b["removed"]]
    lines += [f"- Simulator erased (idle, disk short of space): {e['name']} ({e['udid']}), ~{e['bytes'] / 1e9:.2f} GB;"
              f" how to get it back: {e['how_back']}" for e in s["erased"]]
    lines.append(f"- Offload: df free {out['df_free_before'] / 1e9:.2f} GB before, {out['df_free_after'] / 1e9:.2f} GB "
                 f"after ({out['df_freed_bytes'] / 1e9:+.2f} GB)")
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text() if path.exists() else "# MR pipeline cleanup sweep\n\n"
    path.write_text(existing + f"\n## {datetime.now(timezone.utc).isoformat()} cold offload (marvin#1789)\n\n"
                    + "\n".join(lines) + "\n")


def _write_status(out: dict) -> None:
    w, b, s = out["worktrees"], out["build_output"], out["simulators"]
    status = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "counts": {"hand_worktrees": len(w.get("moved", [])), "build_output": len(b["removed"]),
                   "simulators": len(s["erased"])},
        "bytes": {"hand_worktrees": sum(m["bytes"] for m in w.get("moved", [])), "build_output": b["freed_bytes"],
                  "simulators": s["freed_bytes"]},
        "df_freed_bytes": out["df_freed_bytes"],
        "stopped": w.get("stopped"),
    }
    OFFLOAD_STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = OFFLOAD_STATUS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, indent=1))
    os.replace(tmp, OFFLOAD_STATUS_PATH)


def status_summary(path: Path | None = None) -> str:
    """"; last offload: ..." for the Health card from the offload status, "" when there's none."""
    try:
        st = json.loads((path or OFFLOAD_STATUS_PATH).read_text())
        c, b = st["counts"], st.get("bytes") or {}
    except (OSError, ValueError, TypeError, KeyError):
        return ""
    gb = lambda k: f"{(b.get(k) or 0) / 1e9:.1f} GB"  # noqa: E731
    parts = [f"{c.get('hand_worktrees', 0)} hand-made worktree(s) ({gb('hand_worktrees')} packed)",
             f"{c.get('build_output', 0)} build folder(s) ({gb('build_output')})",
             f"{c.get('simulators', 0)} simulator(s) erased ({gb('simulators')})"]
    df = st.get("df_freed_bytes")
    out = "; last offload: " + ", ".join(parts) + (f", df {df / 1e9:+.1f} GB" if isinstance(df, int) else "")
    return out + (f" (worktrees skipped: {st['stopped']})" if st.get("stopped") else "")


_UNSET = object()


def run_offload(dry_run: bool = False, drive=_UNSET, roots: list | None = None, opened=_UNSET,
                pr_state: Callable | None = None, remove_worktree: Callable | None = None,
                list_sims: Callable | None = None, erase: Callable | None = None,
                disk_low: Callable[[], bool] | None = None, free_bytes: Callable[[], int] | None = None,
                ledger: Callable[[int], None] | None = None,
                record: Callable[[dict], None] | None = None, log_path: Path | None = None,
                now: float | None = None) -> dict:
    """All three parts with one lsof. drive None (unplugged) skips only the worktree part. A real run logs, writes
    the offload status for Health and adds each category's freed KB to the disk ledger; a dry run writes nothing."""
    free_bytes = free_bytes or df_free_bytes
    if drive is _UNSET:
        import cold_store
        try:
            drive = cold_store.default_drive()
        except cold_store.ColdError:
            drive = None
    opened = cs._open_paths() if opened is _UNSET else opened
    before = free_bytes()
    out = {"dry_run": dry_run, "df_free_before": before}
    if drive is None and not dry_run:
        out["worktrees"] = {"moved": [], "would_move": [], "kept": [], "freed_bytes": 0,
                            "stopped": "the cold drive isn't connected; hand-made worktrees left in place"}
    else:
        out["worktrees"] = move_hand_worktrees(drive, roots, opened, dry_run, pr_state, remove_worktree,
                                               log_path=log_path, ledger=ledger)
    out["build_output"] = drop_idle_build_output(roots, opened, dry_run, now)
    out["simulators"] = erase_idle_simulators(dry_run, list_sims, erase, disk_low, now)
    if dry_run:
        out.update(df_free_after=None, df_freed_bytes=None)
        return out
    after = free_bytes()
    out.update(df_free_after=after, df_freed_bytes=after - before)
    kb = {"hand_worktrees": sum(m["bytes"] for m in out["worktrees"].get("moved", [])) // 1024,
          "build_output": out["build_output"]["freed_bytes"] // 1024,
          "simulators": out["simulators"]["freed_bytes"] // 1024}
    kb = {k: v for k, v in kb.items() if v}
    if kb:
        try:
            (record or _default_record)(kb)
        except Exception as exc:  # noqa: BLE001 -- the space is freed; a ledger hiccup is logged, not raised
            print(f"[cold offload] couldn't record in the disk ledger: {exc}", file=sys.stderr)
    _log(out, log_path or cs.OUTPUT_PATH)
    _write_status(out)
    return out


def run_offload_locked(**kw) -> dict | None:
    """The CLI's entry: single flight with the daily cleanup sweep (same lock). None when the sweep is running."""
    cs.LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(cs.LOCK_PATH, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return None
        return run_offload(**kw)


def print_result(out: dict) -> None:
    dry = out.get("dry_run")
    w, b, s = out["worktrees"], out["build_output"], out["simulators"]
    gb = lambda n: f"{(n or 0) / 1e9:.2f} GB"  # noqa: E731
    print(f"df free now: {gb(out['df_free_before'])}")
    print("hand-made worktrees " + ("that would move to the cold drive and be removed:" if dry else "moved and removed:"))
    for m in w.get("would_move" if dry else "moved", []):
        print(f"  {m['path']}: {gb(m['bytes'])} of output ({m['reason']})")
    print("hand-made worktrees kept:")
    for k in w.get("kept", []):
        print(f"  {k['path']}: {k['reason']}")
    if w.get("stopped"):
        print(f"  (skipped: {w['stopped']})")
    print("build output " + ("that would be deleted:" if dry else "deleted:"))
    for c in b["would_remove" if dry else "removed"]:
        print(f"  {c['path']}: ~{gb(c['bytes'])}, idle {c['idle_days']:.0f} days")
    print("build output kept:")
    for k in b["kept"]:
        print(f"  {k['path']}: {k['reason']}")
    print("simulators " + ("that would be erased:" if dry else "erased:"))
    for e in s["would_erase" if dry else "erased"]:
        print(f"  {e['name']} ({e['udid']}): ~{gb(e['bytes'])}")
    print("simulators kept:")
    for k in s["kept"]:
        print(f"  {k['name']}: {k['reason']}")
    est = (sum(m["bytes"] for m in w.get("would_move" if dry else "moved", []))
           + sum(c["bytes"] for c in b["would_remove" if dry else "removed"])
           + sum(e["bytes"] for e in s["would_erase" if dry else "erased"]))
    if dry:
        print(f"would free about {gb(est)} (estimate from block counts; the worktrees' source adds a little; "
              f"df after a real run is the measure)")
    else:
        print(f"df free after: {gb(out['df_free_after'])} ({(out['df_freed_bytes'] or 0) / 1e9:+.2f} GB)")
