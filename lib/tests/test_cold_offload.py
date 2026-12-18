"""Cold drive offload (marvin#1789): the disk users the worktree mover (marvin#1437) didn't reach on the Mac mini.
Hand-made worktrees in ~/Developer, git-ignored build output in idle clones, idle simulators. Every test builds its
own repos in a temp folder and uses a temp folder as the drive; nothing reaches the real ~/Developer, simctl or drive.
Each test tries to break it: a live session's folder, an lsof failure, a tracked `.build`, a link out of the tree.
    ~/.agents/venv/bin/python -m pytest lib/tests/test_cold_offload.py -v
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

import cleanup_sweep
import cold_offload as co
import cold_store as cs
import disk_ledger

pytest.importorskip("zstandard", reason="setup.sh installs it; the mover packs tar.zst inside the venv Python")

DAY = 86400


def _git(cwd, *args):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _drive(tmp_path) -> cs.Drive:
    root = tmp_path / "MARVIN-Cold"
    root.mkdir(exist_ok=True)
    return cs.Drive(root=root, machine="mac-mini-1", catalog_path=tmp_path / "storage" / "loc.sqlite",
                    local_min_free_bytes=0, min_free_bytes=0, in_use=lambda p: [], say=lambda m: None)


def _tree(folder: Path) -> dict:
    out = {}
    for p in sorted(folder.rglob("*")):
        if ".git" in p.relative_to(folder).parts:
            continue
        rel = str(p.relative_to(folder))
        out[rel] = ("link", os.readlink(p)) if p.is_symlink() else ("file", p.read_bytes()) if p.is_file() else "dir"
    return out


def _age(path: Path, days: float):
    old = time.time() - days * DAY
    for dirpath, dirnames, filenames in os.walk(path):
        for n in dirnames + filenames:
            os.utime(os.path.join(dirpath, n), (old, old), follow_symlinks=False)
    os.utime(path, (old, old))


@pytest.fixture
def dev(tmp_path, monkeypatch):
    """A ~/Developer with one main clone (GitHub origin URL, a local bare repo to push to)."""
    home = tmp_path / "home"
    devdir = home / "Developer"
    devdir.mkdir(parents=True)
    monkeypatch.setattr(cleanup_sweep, "HOME", home)
    monkeypatch.setattr(cleanup_sweep, "WORKTREES_ROOT", home / ".agents-pipeline-worktrees", raising=False)
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    clone = devdir / "clarity-captions"
    _git(tmp_path, "clone", "-q", str(origin), str(clone))
    _git(clone, "config", "user.email", "t@t")
    _git(clone, "config", "user.name", "t")
    (clone / ".gitignore").write_text(".build/\nnode_modules/\nDerivedData/\nmodels/\n.env\n")
    (clone / "Packages" / "CaptionCore").mkdir(parents=True)
    (clone / "Packages" / "CaptionCore" / "Package.swift").write_text("// swift\n")
    (clone / "app.swift").write_text("let x = 1\n")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-qm", "init")
    _git(clone, "push", "-q", "origin", "main")
    _git(clone, "remote", "set-url", "origin", "https://github.com/G-Eskayo/clarity-captions.git")
    _git(clone, "remote", "set-url", "--push", "origin", str(origin))
    return {"home": home, "dev": devdir, "clone": clone, "origin": origin, "tmp": tmp_path}


def _hand_wt(dev, name, branch, push=True, build=True):
    path = dev["dev"] / name
    _git(dev["clone"], "worktree", "add", "-q", "-b", branch, str(path))
    (path / "feature.swift").write_text(f"// {name}\n")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", name)
    if push:
        subprocess.run(["git", "push", "-q", str(dev["origin"]), f"HEAD:refs/heads/{branch}"], cwd=path, check=True,
                       capture_output=True)
        _git(path, "fetch", "-q", str(dev["origin"]), "+refs/heads/*:refs/remotes/origin/*")
    if build:
        (path / ".build" / "debug").mkdir(parents=True)
        (path / ".build" / "debug" / "Caption.o").write_bytes(os.urandom(40_000))
    return path


def _move(dev, drive, opened=frozenset(), states=None, **kw):
    removed, ledger = [], []
    states = states or {}
    args = dict(
        roots=[dev["dev"]], opened=set(opened) if opened is not None else None,
        pr_state=lambda r, b: states.get(b, "MERGED"),
        remove_worktree=lambda w: removed.append(Path(w["path"]).name) or True,
        log_path=dev["tmp"] / "sweep.md", ledger=lambda kb: ledger.append(kb),
    )
    args.update(kw)
    return co.move_hand_worktrees(drive, **args), removed, ledger


# ---- 1. hand-made worktrees in ~/Developer -------------------------------------------------------------------

def test_merged_clean_pushed_hand_worktree_is_packed_then_removed(tmp_path, dev):
    p = _hand_wt(dev, "clarity-captions-273", "fix/273-minutes")
    d = _drive(tmp_path)
    out, removed, ledger = _move(dev, d)
    assert [m["name"] for m in out["moved"]] == [p.name]
    assert removed == [p.name]
    assert not (p / ".build").exists() and ledger and ledger[0] > 0
    rec = d.catalog.get("hand-worktree:G-Eskayo/clarity-captions:clarity-captions-273")
    assert rec and rec["kind"] == "worktree" and rec["source_of_truth"].endswith("/tree/fix/273-minutes")


def test_a_merged_hand_worktree_with_no_build_output_is_still_removed(tmp_path, dev):
    p = _hand_wt(dev, "cc-he-265", "fix/265-hebrew", build=False)
    out, removed, _ = _move(dev, _drive(tmp_path))
    assert removed == [p.name] and out["moved"][0]["bytes"] == 0


def test_the_main_checkout_is_never_listed_even_when_its_branch_pr_merged(tmp_path, dev):
    _git(dev["clone"], "checkout", "-q", "-b", "fix/1-main")
    out, removed, _ = _move(dev, _drive(tmp_path))
    assert removed == [] and out["moved"] == []
    assert all(k["path"] != str(dev["clone"]) for k in out["kept"])


@pytest.mark.parametrize("why", ["open_pr", "no_pr", "dirty", "untracked", "unpushed", "cwd", "open_file", "locked",
                                 "secret", "detached", "github_down"])
def test_each_unsafe_hand_worktree_is_left_exactly_as_it_was(tmp_path, dev, why):
    p = _hand_wt(dev, "clarity-captions-288", "fix/288-x", push=(why != "unpushed"))
    kw, opened = {}, set()
    if why == "open_pr":
        kw["states"] = {"fix/288-x": "OPEN"}
    if why == "no_pr":
        kw["states"] = {"fix/288-x": None}
    if why == "dirty":
        (p / "feature.swift").write_text("edited, not committed\n")
    if why == "untracked":
        (p / "notes.md").write_text("a person's notes\n")
    if why == "cwd":
        opened = {str(p.resolve())}
    if why == "open_file":
        opened = {str((p / ".build" / "debug" / "Caption.o").resolve())}
    if why == "locked":
        _git(dev["clone"], "worktree", "lock", str(p))
    if why == "secret":
        (p / ".env").write_text("TOKEN=x")
    if why == "detached":
        _git(p, "checkout", "-q", "--detach")
    if why == "github_down":
        def boom(r, b):
            raise RuntimeError("gh: API rate limit")
        kw["pr_state"] = boom
    before = _tree(p)
    out, removed, _ = _move(dev, _drive(tmp_path), opened=opened, **kw)
    assert out["moved"] == [] and removed == []
    assert _tree(p) == before
    assert [k["name"] for k in out["kept"]] == [p.name]


def test_lsof_failing_moves_nothing_rather_than_guessing_no_one_is_inside(tmp_path, dev):
    p = _hand_wt(dev, "clarity-captions-273", "fix/273-minutes")
    out, removed, _ = _move(dev, _drive(tmp_path), opened=None)
    assert removed == [] and out["moved"] == [] and (p / ".build").exists()
    assert "lsof" in out["kept"][0]["reason"]


def test_a_session_in_a_sibling_with_a_longer_name_does_not_protect_this_one(tmp_path, dev):
    p = _hand_wt(dev, "clarity-captions-273", "fix/273-a")
    sib = _hand_wt(dev, "clarity-captions-273-minutes", "fix/273-b")
    out, removed, _ = _move(dev, _drive(tmp_path), opened={str(sib.resolve())})
    assert removed == [p.name]
    assert {k["name"] for k in out["kept"]} == {sib.name}


def test_a_dirty_hand_worktree_is_never_backed_up_or_committed(tmp_path, dev, monkeypatch):
    p = _hand_wt(dev, "clarity-captions-288", "fix/288-x")
    (p / "feature.swift").write_text("half-done edit\n")
    monkeypatch.setattr(cleanup_sweep, "backup_worktree", lambda *a, **k: pytest.fail("hand worktree backed up"))
    head = _git(p, "rev-parse", "HEAD")
    _move(dev, _drive(tmp_path))
    assert _git(p, "rev-parse", "HEAD") == head and _git(p, "status", "--porcelain")


def test_pipeline_and_helper_worktrees_are_left_to_their_own_mover(tmp_path, dev):
    helper_root = dev["dev"] / "clarity-captions" / ".claude" / "worktrees"
    helper_root.mkdir(parents=True)
    _git(dev["clone"], "worktree", "add", "-q", "-b", "helper-1", str(helper_root / "agent-1"))
    listed = [w["path"] for w in co.list_hand_worktrees([dev["dev"]], set())]
    assert helper_root / "agent-1" not in listed


def test_a_symlink_in_developer_pointing_at_a_worktree_is_not_followed(tmp_path, dev):
    p = _hand_wt(dev, "real-wt", "fix/9-real")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    os.rename(p, elsewhere / "real-wt")
    _git(dev["clone"], "worktree", "repair", str(elsewhere / "real-wt"))
    os.symlink(elsewhere / "real-wt", dev["dev"] / "real-wt")
    assert co.list_hand_worktrees([dev["dev"]], set()) == []


def test_hand_worktree_dry_run_lists_and_moves_nothing(tmp_path, dev):
    p = _hand_wt(dev, "clarity-captions-273", "fix/273-minutes")
    d = _drive(tmp_path)
    before = _tree(p)
    out, removed, ledger = _move(dev, d, dry_run=True)
    assert [m["name"] for m in out["would_move"]] == [p.name] and out["moved"] == []
    assert removed == [] and ledger == [] and _tree(p) == before
    assert not list(d.root.rglob("*.tar.zst"))


# ---- 2. git-ignored build output in idle clones ----------------------------------------------------------------

def _build_dir(base: Path, rel: str, size=30_000, age_days=5) -> Path:
    b = base / rel
    (b / "debug").mkdir(parents=True)
    (b / "debug" / "obj.o").write_bytes(os.urandom(size))
    _age(b, age_days)
    return b


def _idle_git(clone: Path, days: float):
    gitdir = Path(_git(clone, "rev-parse", "--absolute-git-dir"))
    for n in ("HEAD", "ORIG_HEAD", "logs/HEAD"):
        if (gitdir / n).exists():
            old = time.time() - days * DAY
            os.utime(gitdir / n, (old, old))


def _build(dev, opened=frozenset(), dry_run=False, **kw):
    return co.drop_idle_build_output([dev["dev"]], opened=set(opened) if opened is not None else None,
                                     dry_run=dry_run, **kw)


def test_idle_ignored_build_output_is_deleted_and_source_stays(dev):
    b1 = _build_dir(dev["clone"], "Packages/CaptionCore/.build")
    b2 = _build_dir(dev["clone"], "node_modules")
    _idle_git(dev["clone"], 5)
    out = _build(dev)
    assert {Path(m["path"]) for m in out["removed"]} == {b1, b2}
    assert not b1.exists() and not b2.exists()
    assert (dev["clone"] / "Packages" / "CaptionCore" / "Package.swift").exists()
    assert out["freed_bytes"] >= 60_000


def test_build_output_dry_run_lists_and_deletes_nothing(dev):
    b = _build_dir(dev["clone"], ".build")
    _idle_git(dev["clone"], 5)
    out = _build(dev, dry_run=True)
    assert [Path(m["path"]) for m in out["would_remove"]] == [b] and out["removed"] == [] and b.exists()


@pytest.mark.parametrize("why", ["recent_build", "recent_commit", "open_file", "cwd_inside", "lsof_failed"])
def test_build_output_in_use_or_recent_is_kept(dev, why):
    b = _build_dir(dev["clone"], ".build")
    _idle_git(dev["clone"], 5)
    opened = set()
    if why == "recent_build":
        (b / "debug" / "deep" / "deeper").mkdir(parents=True)
        (b / "debug" / "deep" / "deeper" / "new.o").write_bytes(b"x")   # deep write; .build's own mtime unchanged
        _age_only(b, 5)
    if why == "recent_commit":
        (dev["clone"] / "app.swift").write_text("let x = 2\n")
        _git(dev["clone"], "commit", "-qam", "today")
    if why == "open_file":
        opened = {str((b / "debug" / "obj.o").resolve())}
    if why == "cwd_inside":
        opened = {str((b / "debug").resolve())}
    out = _build(dev, opened=None if why == "lsof_failed" else opened)
    assert out["removed"] == [] and b.exists()


def _age_only(path: Path, days: float):
    old = time.time() - days * DAY
    os.utime(path, (old, old))


def test_a_tracked_build_folder_is_never_deleted(dev):
    b = _build_dir(dev["clone"], "vendor/.build", age_days=0)
    (dev["clone"] / ".gitignore").write_text(".build/\n!vendor/.build/\n")
    _git(dev["clone"], "add", "-A")
    _git(dev["clone"], "commit", "-qm", "track vendored build")
    _age(b, 5)
    _idle_git(dev["clone"], 5)
    out = _build(dev)
    assert out["removed"] == [] and (b / "debug" / "obj.o").exists()


def test_an_ignored_folder_with_another_name_is_never_touched(dev):
    m = _build_dir(dev["clone"], "models")
    _idle_git(dev["clone"], 5)
    _build(dev)
    assert (m / "debug" / "obj.o").exists()


def test_a_node_modules_link_is_never_followed_and_its_target_survives(dev, tmp_path):
    shared = tmp_path / "shared-cache"
    shared.mkdir()
    (shared / "dep.js").write_text("module.exports = 1\n")
    os.symlink(shared, dev["clone"] / "node_modules")
    _idle_git(dev["clone"], 5)
    _build(dev)
    assert (shared / "dep.js").exists()


def test_build_output_in_a_hand_worktree_counts_too_and_pipeline_roots_do_not(dev):
    p = _hand_wt(dev, "cc-he-265", "fix/265", build=False)
    b = _build_dir(p, ".build")
    _idle_git(p, 5)
    helper_root = dev["dev"] / "clarity-captions" / ".claude" / "worktrees"
    helper_root.mkdir(parents=True)
    _git(dev["clone"], "worktree", "add", "-q", "-b", "helper-1", str(helper_root / "agent-1"))
    hb = _build_dir(helper_root / "agent-1", ".build")
    _idle_git(dev["clone"], 5)
    out = _build(dev)
    assert b in {Path(m["path"]) for m in out["removed"]} and hb.exists()


# ---- 3. idle simulators (costly tier: only when the disk is short) --------------------------------------------

NOW = time.time()


def _sim(name, state="Shutdown", booted_days=30, size=2 * 10**9, available=True):
    from datetime import datetime, timezone
    booted = None if booted_days is None else \
        datetime.fromtimestamp(NOW - booted_days * DAY, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"name": name, "udid": f"UDID-{name}", "state": state, "lastBootedAt": booted, "dataPathSize": size,
            "isAvailable": available}


def _sims(sims, low=True, dry_run=False, erase_ok=True):
    erased = []

    def erase(s):
        erased.append(s["name"])
        return erase_ok
    out = co.erase_idle_simulators(dry_run=dry_run, list_sims=lambda: sims, erase=erase, disk_low=lambda: low,
                                   now=NOW, idle_days=7, min_bytes=100 * 10**6)
    return out, erased


def test_idle_shut_down_simulators_are_erased_only_when_the_disk_is_short():
    sims = [_sim("iPhone 17"), _sim("iPad Pro", booted_days=None)]
    out, erased = _sims(sims, low=False)
    assert erased == [] and out["erased"] == [] and "room" in out["kept"][0]["reason"]
    out, erased = _sims(sims, low=True)
    assert erased == ["iPhone 17", "iPad Pro"] and out["freed_bytes"] == 4 * 10**9
    assert all("get it back" in e["how_back"] for e in out["erased"])


@pytest.mark.parametrize("sim", [_sim("booted", state="Booted"), _sim("booting", state="Booting"),
                                 _sim("recent", booted_days=1), _sim("tiny", size=5 * 10**6),
                                 _sim("broken runtime", available=False), _sim("no size", size=None)])
def test_a_booted_recent_tiny_or_unavailable_simulator_is_kept(sim):
    out, erased = _sims([sim])
    assert erased == [] and out["kept"][0]["name"] == sim["name"]


def test_simulator_dry_run_erases_nothing_and_a_failed_erase_is_reported():
    out, erased = _sims([_sim("a")], dry_run=True)
    assert erased == [] and [s["name"] for s in out["would_erase"]] == ["a"]
    out, erased = _sims([_sim("a")], erase_ok=False)
    assert out["erased"] == [] and out["freed_bytes"] == 0 and "erase failed" in out["kept"][0]["reason"]


# ---- the whole run: df, ledger, status, log ------------------------------------------------------------------

def test_run_offload_measures_free_space_with_df_and_records_categories(dev, tmp_path, monkeypatch):
    p = _hand_wt(dev, "clarity-captions-273", "fix/273-minutes")
    b = _build_dir(dev["clone"], ".build")
    _idle_git(dev["clone"], 5)
    frees = iter([10 * 10**9, 13 * 10**9])
    recorded = {}
    monkeypatch.setattr(co, "OFFLOAD_STATUS_PATH", tmp_path / "offload-status.json")
    out = co.run_offload(drive=_drive(tmp_path), roots=[dev["dev"]], opened=set(),
                         pr_state=lambda r, b_: "MERGED", remove_worktree=lambda w: True,
                         list_sims=lambda: [_sim("iPhone 17")], erase=lambda s: True, disk_low=lambda: True,
                         free_bytes=lambda: next(frees), ledger=lambda kb: None,
                         record=lambda cats: recorded.update(cats), log_path=tmp_path / "sweep.md")
    assert out["df_free_before"] == 10 * 10**9 and out["df_freed_bytes"] == 3 * 10**9
    assert not b.exists() and out["worktrees"]["moved"][0]["name"] == p.name
    assert set(recorded) == {"hand_worktrees", "build_output", "simulators"}
    status = json.loads((tmp_path / "offload-status.json").read_text())
    assert status["counts"] == {"hand_worktrees": 1, "build_output": 1, "simulators": 1}
    assert status["df_freed_bytes"] == 3 * 10**9
    log = (tmp_path / "sweep.md").read_text()
    assert "df" in log and "how to get it back" in log.lower()


def test_run_offload_dry_run_writes_no_status_no_ledger_and_needs_no_drive(dev, tmp_path, monkeypatch):
    _hand_wt(dev, "clarity-captions-273", "fix/273-minutes")
    monkeypatch.setattr(co, "OFFLOAD_STATUS_PATH", tmp_path / "offload-status.json")
    out = co.run_offload(dry_run=True, drive=None, roots=[dev["dev"]], opened=set(),
                         pr_state=lambda r, b_: "MERGED", list_sims=lambda: [], disk_low=lambda: True,
                         free_bytes=lambda: 1, record=lambda c: pytest.fail("ledger written in a dry run"),
                         log_path=tmp_path / "sweep.md")
    assert out["worktrees"]["would_move"] and not (tmp_path / "offload-status.json").exists()
    assert not (tmp_path / "sweep.md").exists()


def test_no_drive_skips_only_the_worktree_part(dev, tmp_path, monkeypatch):
    p = _hand_wt(dev, "clarity-captions-273", "fix/273-minutes")
    b = _build_dir(dev["clone"], ".build")
    _idle_git(dev["clone"], 5)
    monkeypatch.setattr(co, "OFFLOAD_STATUS_PATH", tmp_path / "offload-status.json")
    out = co.run_offload(drive=None, roots=[dev["dev"]], opened=set(), pr_state=lambda r, b_: "MERGED",
                         list_sims=lambda: [], disk_low=lambda: False, free_bytes=lambda: 1, record=lambda c: None,
                         log_path=tmp_path / "sweep.md")
    assert p.exists() and not b.exists() and "drive" in out["worktrees"]["stopped"]


def test_ledger_offloaded_tally_adds_up_per_category_and_survives_the_daily_measure(tmp_path):
    path = tmp_path / "ledger.jsonl"
    disk_ledger.add_offloaded({"build_output": 100, "simulators": 5}, device="m", path=path)
    disk_ledger.add_offloaded({"build_output": 50}, device="m", path=path)
    disk_ledger.append_entry({"models": 1}, 10, 20, device="m", path=path)
    row = json.loads(path.read_text().splitlines()[-1])
    assert row["offloaded_kb"] == {"build_output": 150, "simulators": 5}


def test_shipped_config_has_the_offload_defaults():
    cfg = co.offload_config()
    assert cfg["build_output_idle_days"] == 3
    assert set(cfg["build_dir_names"]) == {".build", "DerivedData", "node_modules"}
    assert cfg["hand_worktree_roots"] == ["~/Developer"]


def test_cli_offers_offload_with_a_dry_run(monkeypatch, capsys):
    seen = {}

    def fake(**kw):
        seen.update(kw)
        return {"worktrees": {"would_move": [], "moved": [], "kept": [], "stopped": None},
                "build_output": {"would_remove": [], "removed": [], "kept": [], "freed_bytes": 0},
                "simulators": {"would_erase": [], "erased": [], "kept": [], "freed_bytes": 0},
                "df_free_before": 5 * 10**9, "df_free_after": None, "df_freed_bytes": None, "dry_run": True}
    monkeypatch.setattr(co, "run_offload", fake)
    monkeypatch.setattr(cs, "default_drive", lambda: (_ for _ in ()).throw(cs.ColdError(cs.UNREACHABLE, "no drive")))
    assert cs.main(["drive", "offload", "--dry-run"]) == 0
    assert seen["dry_run"] is True and seen["drive"] is None
    assert "would" in capsys.readouterr().out


def test_daily_sweep_runs_the_offload_but_not_on_a_pull_only_node(monkeypatch):
    calls = []
    monkeypatch.setattr(co, "run_offload", lambda **kw: calls.append(kw) or {})
    for name in ("sweep_worktrees", "sweep_simulators", "thin_local_snapshots", "trim_pytest_temps",
                 "run_finished_mover", "run_clone_mover", "_write_log", "trim_aerial_videos"):
        monkeypatch.setattr(cleanup_sweep, name, lambda *a, **k: {"removed": [], "review": [], "ok": True,
                                                                     "before": 0, "detail": ""})
    cleanup_sweep.run_daily_sweep(pull_only=True, list_claimed_open_issues=lambda: [])
    assert calls == []
    cleanup_sweep.run_daily_sweep(pull_only=False, list_claimed_open_issues=lambda: [], release=lambda *a: None)
    assert len(calls) == 1


def test_health_cold_mover_card_counts_the_offload_categories(tmp_path, monkeypatch):
    import cold_drive
    import health_checks
    import machine_profile
    from datetime import datetime, timezone
    monkeypatch.setattr(cold_drive, "load_config", lambda *a, **k: {"host": "mac-mini-1"})
    monkeypatch.setattr(machine_profile, "registry_id", lambda: "mac-mini-1")
    monkeypatch.setattr(cleanup_sweep, "MOVER_STATUS_PATH", tmp_path / "mover-status.json")
    monkeypatch.setattr(co, "OFFLOAD_STATUS_PATH", tmp_path / "offload-status.json")
    now = datetime.now(timezone.utc).isoformat()
    (tmp_path / "mover-status.json").write_text(json.dumps({"timestamp": now, "moved": 2}))
    r = health_checks.check_cold_mover_backups()
    assert r["severity"] == "green" and "offload" not in r["detail"]
    (tmp_path / "offload-status.json").write_text(json.dumps({
        "timestamp": now, "counts": {"hand_worktrees": 3, "build_output": 2, "simulators": 1},
        "bytes": {"hand_worktrees": 10**9, "build_output": 4 * 10**9, "simulators": 6 * 10**9},
        "df_freed_bytes": 11 * 10**9, "stopped": None}))
    r = health_checks.check_cold_mover_backups()
    assert r["severity"] == "green"
    for want in ("3 hand-made worktree", "2 build folder", "1 simulator", "+11.0 GB"):
        assert want in r["detail"]


# ---- 4. Ollama: measured, not moved -----------------------------------------------------------------------------

def test_ollama_bench_reads_without_writing_and_estimates_from_measured_speed(tmp_path):
    import ollama_cold_bench as ob
    f = tmp_path / "blob"
    f.write_bytes(os.urandom(3 * 10**6))
    before = f.stat().st_mtime_ns
    r = ob.timed_read(f, 2 * 10**6)
    assert r["bytes"] == 2 * 10**6 and r["bytes_per_s"] > 0 and f.stat().st_mtime_ns == before
    rows = ob.estimate([("sha256-abc", 4 * 10**9)], internal_bps=2e9, drive_bps=2e8, spinup_s=3.0)
    assert rows[0]["internal_s"] == 2.0 and rows[0]["drive_s"] == 23.0
    (tmp_path / "models" / "blobs").mkdir(parents=True)
    (tmp_path / "models" / "blobs" / "small").write_bytes(b"x")
    assert ob.model_blobs(tmp_path / "models") == []
