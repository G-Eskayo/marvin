"""The cold drive mover (marvin#1437, storage plan step 3): copy -> verify -> delete onto MARVIN-Cold, a location
catalog, scrub and reconcile. Every test uses a temp folder as the drive: the real drive is never touched (conftest
also blanks cold_drive.load_config, so drive_root() can't find it). Each test tries to break it (plan section 5).
    ~/.agents/venv/bin/python -m pytest lib/tests/test_cold_drive_mover.py -v
"""
from __future__ import annotations

import errno
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import cold_store as cs
import locations

pytest.importorskip("zstandard", reason="setup.sh installs it; the mover packs tar.zst inside the venv Python")


def _drive(tmp_path, **kw) -> cs.Drive:
    root = tmp_path / "MARVIN-Cold"
    root.mkdir(exist_ok=True)
    args = dict(root=root, machine="mac-mini-1", catalog_path=tmp_path / "storage" / "locations.mac-mini-1.sqlite",
                local_min_free_bytes=0,
                min_free_bytes=0, in_use=lambda p: [], say=lambda m: None)
    args.update(kw)
    return cs.Drive(**args)


def _tree(folder: Path) -> dict:
    out = {}
    for p in sorted(folder.rglob("*")):
        rel = str(p.relative_to(folder))
        if p.is_symlink():
            out[rel] = ("link", os.readlink(p))
        elif p.is_file():
            out[rel] = ("file", p.read_bytes())
    return out


@pytest.fixture
def wt(tmp_path):
    """A worktree-shaped folder with build output worth moving: unicode and spaces, a link inside, a link outside."""
    w = tmp_path / "work tree ü"
    (w / "build" / "Debug é").mkdir(parents=True)
    (w / "build" / "Debug é" / "app bin").write_bytes(os.urandom(100_000))
    (w / "build" / "Debug é" / "log.txt").write_text("compiled ✓\n" * 500)
    os.symlink("app bin", w / "build" / "Debug é" / "latest")
    (w / "node_modules" / "left pad").mkdir(parents=True)
    (w / "node_modules" / "left pad" / "index.js").write_text("module.exports = 1\n")
    (w / "src.py").write_text("print('source stays')\n")
    outside = tmp_path / "outside target"
    outside.mkdir()
    (outside / "precious.txt").write_text("not ours")
    os.symlink(str(outside), w / "build" / "escape")
    return w


# ---- copy -> verify -> delete ---------------------------------------------------------------------------------

def test_pack_moves_only_the_named_paths_and_restore_brings_them_back_byte_for_byte(tmp_path, wt):
    d = _drive(tmp_path)
    before = _tree(wt)
    rec = d.pack(wt, ["build", "node_modules"], item_id="worktree:marvin-902", kind="worktree",
                 project="marvin", ticket="902")
    assert not (wt / "build").exists() and not (wt / "node_modules").exists()
    assert (wt / "src.py").exists()
    archive = d.root / rec["location"]
    assert archive.is_file() and archive.name.endswith(".tar.zst")
    assert rec["form"] == "tar.zst" and rec["tier"] == "hdd" and rec["size_stored"] == archive.stat().st_size
    assert rec["size_raw"] > rec["size_stored"] > 0
    got = d.restore("worktree:marvin-902")
    assert got == wt
    assert _tree(wt) == before


def test_a_link_out_of_the_worktree_is_stored_as_a_link_and_its_target_is_never_touched(tmp_path, wt):
    d = _drive(tmp_path)
    d.pack(wt, ["build"], item_id="worktree:x", kind="worktree")
    assert (tmp_path / "outside target" / "precious.txt").read_text() == "not ours"
    d.restore("worktree:x")
    assert (wt / "build" / "escape").is_symlink()
    assert os.readlink(wt / "build" / "escape") == str(tmp_path / "outside target")


def test_catalog_is_written_on_this_machine_and_on_the_drive(tmp_path, wt):
    d = _drive(tmp_path)
    d.pack(wt, ["build"], item_id="worktree:a", kind="worktree", project="marvin", ticket="1")
    local = locations.Catalog(d.catalog_path).get("worktree:a")
    on_drive = locations.Catalog(d.root / ".marvin" / "locations.sqlite").get("worktree:a")
    assert local == on_drive
    for field in ("id", "kind", "project", "ticket", "tier", "location", "form", "size_raw", "size_stored",
                  "checksum", "replacement_cost", "source_of_truth", "last_used", "pinned"):
        assert field in local
    assert local["checksum"].startswith("sha256:")


# ---- misuse cases ---------------------------------------------------------------------------------------------

class _Unplug(io.RawIOBase):
    """A file on the drive that vanishes after `after` bytes, the way an unplugged USB disk does."""
    def __init__(self, real, after):
        self.real, self.left = real, after

    def writable(self):
        return True

    error = errno.ENXIO

    def write(self, b):
        b = bytes(b)
        if len(b) > self.left:              # the cable goes partway through this write
            self.real.write(b[:max(self.left, 0)])
            self.left = 0
            raise OSError(self.error, os.strerror(self.error))
        n = self.real.write(b)
        self.left -= n
        return n

    def flush(self):
        if not self.real.closed:
            self.real.flush()

    def fileno(self):
        return self.real.fileno()

    def close(self):
        self.real.close()
        super().close()


def test_drive_unplugged_mid_copy_leaves_the_original_whole(tmp_path, wt):
    before = _tree(wt)
    d = _drive(tmp_path, opener=lambda p, m: _Unplug(open(p, m), after=4096))
    with pytest.raises(cs.ColdError) as e:
        d.pack(wt, ["build", "node_modules"], item_id="worktree:u", kind="worktree")
    assert e.value.code in (cs.UNREACHABLE, cs.COPY_STOPPED)
    assert _tree(wt) == before
    assert locations.Catalog(d.catalog_path).get("worktree:u") is None
    assert not list(d.root.rglob("*.tar.zst"))


def test_drive_not_connected_refuses_before_touching_anything(tmp_path, wt):
    before = _tree(wt)
    d = _drive(tmp_path)
    d.root = tmp_path / "not mounted"
    with pytest.raises(cs.ColdError) as e:
        d.pack(wt, ["build"], item_id="worktree:n", kind="worktree")
    assert e.value.code == cs.UNREACHABLE
    assert _tree(wt) == before


def test_drive_full_is_refused_before_a_byte_is_written(tmp_path, wt):
    before = _tree(wt)
    d = _drive(tmp_path, free=lambda p: 10_000, min_free_bytes=0)
    with pytest.raises(cs.ColdError) as e:
        d.pack(wt, ["build"], item_id="worktree:f", kind="worktree")
    assert e.value.code == cs.NO_SPACE
    assert _tree(wt) == before
    assert not [p for p in d.root.rglob("*") if p.is_file()]


def test_drive_filling_up_mid_write_keeps_the_original_and_cleans_the_partial(tmp_path, wt):
    class Full(_Unplug):
        error = errno.ENOSPC
    before = _tree(wt)
    d = _drive(tmp_path, opener=lambda p, m: Full(open(p, m), after=2048))
    with pytest.raises(cs.ColdError) as e:
        d.pack(wt, ["build"], item_id="worktree:f2", kind="worktree")
    assert e.value.code == cs.NO_SPACE
    assert _tree(wt) == before
    assert not [p for p in d.root.rglob("*") if p.is_file() and ".marvin" not in p.parts]


def test_a_corrupted_archive_is_caught_by_the_checksum_and_nothing_is_deleted(tmp_path, wt):
    class Rot(_Unplug):
        """Bytes reach the disk with one bit flipped: silent corruption."""
        def write(self, b):
            b = bytearray(b)
            if len(b) > 100 and not getattr(self, "done", False):
                b[50] ^= 0x01
                self.done = True
            return self.real.write(bytes(b))
    before = _tree(wt)
    d = _drive(tmp_path, opener=lambda p, m: Rot(open(p, m), after=10**9))
    with pytest.raises(cs.ColdError) as e:
        d.pack(wt, ["build"], item_id="worktree:c", kind="worktree")
    assert e.value.code == cs.VERIFY_FAILED
    assert _tree(wt) == before
    assert not list(d.root.rglob("*.tar.zst")) and not list(d.root.rglob("*.partial"))


def test_scrub_finds_an_archive_that_rotted_on_the_drive_later(tmp_path, wt):
    d = _drive(tmp_path)
    rec = d.pack(wt, ["build"], item_id="worktree:s", kind="worktree")
    d.pack(wt, ["node_modules"], item_id="worktree:s2", kind="worktree")
    p = d.root / rec["location"]
    raw = bytearray(p.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    p.write_bytes(bytes(raw))
    out = d.scrub()
    assert out["bad"] == ["worktree:s"] and out["ok"] == ["worktree:s2"]
    with pytest.raises(cs.ColdError) as e:
        d.restore("worktree:s")
    assert e.value.code == cs.VERIFY_FAILED


@pytest.mark.parametrize("secret", [".env", ".env.local", "config/id_rsa", "keys/server.pem"])
def test_secrets_are_never_moved(tmp_path, wt, secret):
    (wt / "build" / secret).parent.mkdir(parents=True, exist_ok=True)
    (wt / "build" / secret).write_text("TOKEN=hunter2")
    before = _tree(wt)
    d = _drive(tmp_path)
    with pytest.raises(cs.ColdError) as e:
        d.pack(wt, ["build"], item_id="worktree:sec", kind="worktree")
    assert e.value.code == cs.NOT_PARKED and "secret" in str(e.value)
    assert _tree(wt) == before
    assert not list(d.root.rglob("*.tar.zst"))


def test_an_open_file_handle_refuses_the_move(tmp_path, wt):
    before = _tree(wt)
    d = _drive(tmp_path, in_use=lambda p: ["Xcode 4242"])
    with pytest.raises(cs.ColdError) as e:
        d.pack(wt, ["build"], item_id="worktree:busy", kind="worktree")
    assert e.value.code == cs.BUSY
    assert _tree(wt) == before


def test_a_path_escaping_the_folder_is_refused(tmp_path, wt):
    d = _drive(tmp_path)
    for bad in ("../outside target", "/etc", "build/../../outside target"):
        with pytest.raises(cs.ColdError):
            d.pack(wt, [bad], item_id="worktree:esc", kind="worktree")
    assert (tmp_path / "outside target" / "precious.txt").exists()


def test_two_movers_at_once_the_second_is_refused(tmp_path, wt):
    first = _drive(tmp_path)
    second = _drive(tmp_path)
    before = _tree(wt)
    with first.mover_lock():
        with pytest.raises(cs.ColdError) as e:
            second.pack(wt, ["build"], item_id="worktree:two", kind="worktree")
    assert e.value.code == cs.BUSY
    assert _tree(wt) == before


def test_catalog_deleted_is_rebuilt_from_the_drive_and_restore_still_works(tmp_path, wt):
    d = _drive(tmp_path)
    before = _tree(wt)
    d.pack(wt, ["build", "node_modules"], item_id="worktree:lost", kind="worktree")
    d.catalog_path.unlink()
    out = d.reconcile()
    assert out["rebuilt"] == 1
    d.restore("worktree:lost")
    assert _tree(wt) == before


def test_power_loss_leaves_a_half_written_temp_file_that_reconcile_cleans(tmp_path, wt):
    d = _drive(tmp_path)
    half = d.root / "worktree" / "half" / "leftovers.tar.zst.partial"
    half.parent.mkdir(parents=True)
    half.write_bytes(b"\x28\xb5\x2f\xfd half")
    out = d.reconcile()
    assert not half.exists()
    assert out["temp_removed"] == ["worktree/half/leftovers.tar.zst.partial"]


def test_reconcile_marks_an_archive_someone_deleted_in_finder_as_missing(tmp_path, wt):
    d = _drive(tmp_path)
    rec = d.pack(wt, ["build"], item_id="worktree:gone", kind="worktree")
    (d.root / rec["location"]).unlink()
    out = d.reconcile()
    assert out["missing"] == ["worktree:gone"]
    assert locations.Catalog(d.catalog_path).get("worktree:gone")["tier"] == "missing"


def test_reconcile_lists_an_archive_with_no_record_and_never_deletes_it(tmp_path, wt):
    d = _drive(tmp_path)
    stray = d.root / "worktree" / "stray" / "leftovers.tar.zst"
    stray.parent.mkdir(parents=True)
    stray.write_bytes(b"not ours to judge")
    out = d.reconcile()
    assert out["orphans"] == ["worktree/stray/leftovers.tar.zst"] and stray.exists()


def test_the_same_item_packed_twice_is_refused_rather_than_overwritten(tmp_path, wt):
    d = _drive(tmp_path)
    d.pack(wt, ["build"], item_id="worktree:dup", kind="worktree")
    (wt / "build").mkdir()
    (wt / "build" / "new").write_text("x")
    with pytest.raises(cs.ColdError):
        d.pack(wt, ["build"], item_id="worktree:dup", kind="worktree")
    assert (wt / "build" / "new").exists()


def test_drive_root_is_none_in_tests_so_nothing_reaches_the_real_drive():
    assert cs.drive_root() is None


# ---- which worktrees move (cleanup_sweep.move_worktrees_to_cold) ------------------------------------------------

def _git(cwd, *args):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", str(origin), str(clone))
    _git(clone, "config", "user.email", "t@t")
    _git(clone, "config", "user.name", "t")
    (clone / ".gitignore").write_text("build/\n.env\n__pycache__/\n")
    (clone / "app.py").write_text("x = 1\n")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-qm", "init")
    _git(clone, "push", "-q", "origin", "main")
    _git(clone, "remote", "set-url", "origin", "https://github.com/G-Eskayo/marvin.git")
    _git(clone, "remote", "set-url", "--push", "origin", str(origin))
    return {"origin": origin, "clone": clone, "root": tmp_path / "worktrees", "tmp": tmp_path}


def _make_wt(repo, number, push=True, age_days=5):
    root = repo["root"]
    root.mkdir(exist_ok=True)
    path = root / f"pipeline-g-eskayo-marvin-{number}"
    branch = f"pipeline/g-eskayo/marvin#{number}"
    _git(repo["clone"], "worktree", "add", "-q", "-b", branch, str(path))
    (path / "feature.py").write_text(f"n = {number}\n")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", f"ticket {number}")
    if push:
        subprocess.run(["git", "push", "-q", str(repo["origin"]), f"HEAD:refs/heads/{branch}"], cwd=path, check=True,
                       capture_output=True)
        _git(path, "fetch", "-q", str(repo["origin"]), f"+refs/heads/*:refs/remotes/origin/*")
    (path / "build" / "Release").mkdir(parents=True)
    (path / "build" / "Release" / "big.o").write_bytes(os.urandom(50_000))
    old = time.time() - age_days * 86400
    os.utime(path, (old, old))
    return path


def _sweep(repo, drive, **kw):
    import cleanup_sweep
    removed, ledger = [], []
    states = kw.pop("states", {})
    args = dict(
        list_worktrees=lambda: cleanup_sweep._list_root(repo["root"], set()),
        pr_state=lambda r, b: states.get(b, "MERGED"),
        is_claimed=lambda r, n: False,
        running=lambda: set(),
        remove_worktree=lambda w: removed.append(Path(w["path"]).name) or True,
        log_path=repo["tmp"] / "sweep.md",
        ledger=lambda kb: ledger.append(kb),
        min_move_bytes=0,
    )
    args.update(kw)
    out = cleanup_sweep.move_worktrees_to_cold(drive, **args)
    return out, removed, ledger


def test_merged_clean_pushed_worktree_is_packed_then_removed(tmp_path, repo):
    p = _make_wt(repo, 902)
    d = _drive(tmp_path)
    out, removed, ledger = _sweep(repo, d)
    assert [m["name"] for m in out["moved"]] == [p.name]
    assert removed == [p.name]
    rec = locations.Catalog(d.catalog_path).get("worktree:G-Eskayo/marvin#902")
    assert rec and rec["ticket"] == "902" and rec["source_of_truth"].startswith("https://github.com/")
    assert ledger and ledger[0] > 0
    log = (repo["tmp"] / "sweep.md").read_text()
    assert "cold drive" in log.lower() and p.name in log


@pytest.mark.parametrize("why", ["open_pr", "dirty", "unpushed", "env", "in_use", "running", "claimed", "protected",
                                 "no_pr"])
def test_each_unsafe_worktree_is_refused_and_left_exactly_as_it_was(tmp_path, repo, why):
    p = _make_wt(repo, 903, push=(why != "unpushed"))
    kw = {}
    if why == "open_pr":
        kw["states"] = {"pipeline/g-eskayo/marvin#903": "OPEN"}
    if why == "no_pr":
        kw["states"] = {"pipeline/g-eskayo/marvin#903": None}
    if why == "dirty":
        (p / "feature.py").write_text("edited, not committed\n")
    if why == "env":
        (p / ".env").write_text("TOKEN=x")
    if why == "running":
        kw["running"] = lambda: {("G-Eskayo/marvin", 903)}
    if why == "claimed":
        kw["is_claimed"] = lambda r, n: True
    if why == "protected":
        kw["protected"] = {p.name}
    d = _drive(tmp_path, in_use=(lambda q: ["claude 99"]) if why == "in_use" else (lambda q: []))
    before = _tree(p)
    out, removed, _ = _sweep(repo, d, **kw)
    assert out["moved"] == [] and removed == []
    assert _tree(p) == before
    assert [k["name"] for k in out["kept"]] == [p.name]


def test_dry_run_lists_what_would_move_and_moves_nothing(tmp_path, repo):
    p = _make_wt(repo, 904)
    d = _drive(tmp_path)
    before = _tree(p)
    out, removed, ledger = _sweep(repo, d, dry_run=True)
    assert [m["name"] for m in out["would_move"]] == [p.name] and out["would_move"][0]["bytes"] >= 50_000
    assert out["moved"] == [] and removed == [] and ledger == []
    assert _tree(p) == before
    assert not list(d.root.rglob("*.tar.zst"))


def test_parked_policy_moves_only_ignored_output_of_an_idle_parked_attempt(tmp_path, repo):
    p = _make_wt(repo, 905)
    (p / "feature.py").write_text("uncommitted work, irreplaceable\n")
    old = time.time() - 5 * 86400
    os.utime(p, (old, old))
    d = _drive(tmp_path)
    out, removed, _ = _sweep(repo, d, policy="parked", states={"pipeline/g-eskayo/marvin#905": None})
    assert [m["name"] for m in out["moved"]] == [p.name]
    assert removed == []                                    # the worktree and its edits stay
    assert (p / "feature.py").read_text() == "uncommitted work, irreplaceable\n"
    assert not (p / "build").exists()
    assert json.loads((p / cs.MARKER_JSON).read_text())["id"] == "worktree:G-Eskayo/marvin#905"


def test_parked_policy_leaves_a_recent_attempt_alone(tmp_path, repo):
    p = _make_wt(repo, 906, age_days=1)
    d = _drive(tmp_path)
    out, removed, _ = _sweep(repo, d, policy="parked", states={"pipeline/g-eskayo/marvin#906": None})
    assert out["moved"] == [] and (p / "build").exists()


def test_a_github_outage_never_reads_as_merged(tmp_path, repo):
    p = _make_wt(repo, 907)
    d = _drive(tmp_path)

    def down(r, b):
        raise RuntimeError("gh: 502")
    out, removed, _ = _sweep(repo, d, pr_state=down)
    assert out["moved"] == [] and (p / "build").exists()


def test_a_worktree_with_no_git_record_is_never_moved(tmp_path, repo):
    repo["root"].mkdir(exist_ok=True)
    broken = repo["root"] / "pipeline-g-eskayo-marvin-283"
    (broken / "dashboard").mkdir(parents=True)
    (broken / ".git").write_text("gitdir: /nowhere\n")
    d = _drive(tmp_path)
    out, removed, _ = _sweep(repo, d)
    assert out["moved"] == [] and (broken / "dashboard").exists()


# ---- the disk ledger records what the mover freed ------------------------------------------------------------

def test_ledger_tally_adds_up_and_survives_the_daily_measure(tmp_path):
    import disk_ledger as dl
    from datetime import datetime, timezone
    led = tmp_path / "disk-ledger.jsonl"
    now = datetime(2026, 12, 1, 3, tzinfo=timezone.utc)
    dl.add_moved_to_cold(1000, device="mac-mini-1", now=now, path=led)
    dl.add_moved_to_cold(500, device="mac-mini-1", now=now, path=led)
    dl.append_entry({"apps": 1}, 10, 20, device="mac-mini-1", now=now, path=led)
    rows = [json.loads(line) for line in led.read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]["moved_to_cold_kb"] == 1500 and rows[0]["categories"] == {"apps": 1}


def test_cli_with_no_drive_says_so_and_exits_unreachable(capsys):
    assert cs.main(["drive", "move-worktrees", "--dry-run"]) == cs.UNREACHABLE
    assert "isn't connected" in capsys.readouterr().err


def test_a_worktree_with_almost_no_build_output_is_not_worth_a_move(tmp_path, repo):
    p = _make_wt(repo, 908)
    d = _drive(tmp_path)
    out, removed, _ = _sweep(repo, d, min_move_bytes=10**6)
    assert out["moved"] == [] and removed == [] and (p / "build").exists()
    assert "not worth a move" in out["kept"][0]["reason"]


def test_the_shipped_default_policy_is_finished_per_the_owners_decision():
    # Gil, 2026-12-01 (supersedes B on #1437): once a ticket's run ends its worktree leaves the Mini. GitHub keeps the
    # code, MARVIN-Cold keeps what only the Mini had; Approve and rework already fetch from GitHub.
    import cold_store
    assert (cold_store.load_config().get("drive") or {}).get("worktree_policy") == "finished"


# ---- finished policy: a run that has ended gives its worktree up (Gil, 2026-12-01) ------------------------------

def _no_github(*a, **k):
    raise AssertionError("the finished policy must not ask GitHub anything")


def test_finished_moves_a_worktree_with_an_open_pr_and_asks_github_nothing(tmp_path, repo):
    p = _make_wt(repo, 920, age_days=0)
    d = _drive(tmp_path)
    out, removed, _ = _sweep(repo, d, policy="finished", pr_state=_no_github, is_claimed=_no_github)
    assert [m["name"] for m in out["moved"]] == [p.name] and removed == [p.name]
    assert locations.Catalog(d.catalog_path).get("worktree:G-Eskayo/marvin#920")


def test_finished_backs_up_leftover_edits_before_removing(tmp_path, repo):
    p = _make_wt(repo, 921, age_days=0)
    (p / "feature.py").write_text("edited after the PR, never committed\n")
    backed = []
    d = _drive(tmp_path)
    out, removed, _ = _sweep(repo, d, policy="finished", backup=lambda w: backed.append(Path(w["path"]).name) or ("backup/x", ""))
    assert backed == [p.name] and removed == [p.name]


def test_finished_keeps_the_worktree_untouched_when_the_backup_fails(tmp_path, repo):
    p = _make_wt(repo, 922, push=False)
    d = _drive(tmp_path)
    before = _tree(p)
    out, removed, _ = _sweep(repo, d, policy="finished", backup=lambda w: (None, "test backup failed"))
    assert out["moved"] == [] and removed == [] and _tree(p) == before
    assert "couldn't be backed up" in out["kept"][0]["reason"]


def test_finished_does_not_back_up_a_clean_pushed_worktree(tmp_path, repo):
    _make_wt(repo, 923)
    d = _drive(tmp_path)
    out, removed, _ = _sweep(repo, d, policy="finished", backup=lambda w: pytest.fail("nothing to back up"))
    assert len(removed) == 1


@pytest.mark.parametrize("why", ["running", "in_use", "protected", "env"])
def test_finished_still_never_touches_a_running_busy_protected_or_secret_worktree(tmp_path, repo, why):
    p = _make_wt(repo, 924)
    kw = {"policy": "finished", "backup": lambda w: ("backup/x", "")}
    if why == "running":
        kw["running"] = lambda: {("G-Eskayo/marvin", 924)}
    if why == "protected":
        kw["protected"] = {p.name}
    if why == "env":
        (p / ".env").write_text("TOKEN=x")
    d = _drive(tmp_path, in_use=(lambda q: ["claude 99"]) if why == "in_use" else (lambda q: []))
    out, removed, _ = _sweep(repo, d, **kw)
    assert out["moved"] == [] and removed == [] and (p / "build").exists()


def test_finished_removes_a_worktree_with_no_build_output_too(tmp_path, repo):
    p = _make_wt(repo, 925)
    import shutil
    shutil.rmtree(p / "build")
    d = _drive(tmp_path)
    out, removed, _ = _sweep(repo, d, policy="finished", min_move_bytes=10**9)
    assert removed == [p.name]


def test_only_limits_the_move_to_the_named_worktree(tmp_path, repo):
    a, b = _make_wt(repo, 926), _make_wt(repo, 927)
    d = _drive(tmp_path)
    out, removed, _ = _sweep(repo, d, policy="finished", only={str(b)})
    assert removed == [b.name] and (a / "build").exists()


def test_finished_dry_run_moves_and_removes_nothing(tmp_path, repo):
    p = _make_wt(repo, 928)
    d = _drive(tmp_path)
    before = _tree(p)
    out, removed, _ = _sweep(repo, d, policy="finished", dry_run=True, backup=lambda w: pytest.fail("dry run"))
    assert [m["name"] for m in out["would_move"]] == [p.name] and removed == [] and _tree(p) == before


def test_cli_accepts_the_finished_policy(capsys):
    assert cs.main(["drive", "move-worktrees", "--dry-run", "--policy", "finished"]) == cs.UNREACHABLE


def test_run_as_a_script_the_cli_and_the_mover_share_one_cold_store(tmp_path):
    # `python lib/cold_store.py` (what bin/marvin-cold runs) loaded the file twice, as __main__ and as cold_store, so
    # cleanup_sweep's `except cold_store.ColdError` missed the CLI's ColdError and one busy worktree aborted the whole
    # move (2026-12-01, worktree 1201). The script now runs main() from the imported module.
    lib = Path(cs.__file__).resolve().parent
    r = subprocess.run([sys.executable, "-c", f"""
import runpy, sys
sys.path.insert(0, {str(lib)!r})
import cold_store
seen = []
cold_store.main = lambda argv=None: seen.append('module') or 0
try:
    runpy.run_path({str(lib / 'cold_store.py')!r}, run_name='__main__')
except SystemExit:
    pass
print(seen)
"""], capture_output=True, text=True)
    assert r.stdout.strip() == "['module']", r.stderr


# ---- Drive.ensure (main) through the locked restore and drive docs (#1457) -------------------------------------
# Main added Drive.ensure, which calls restore(); #1457 moved restore's work under the mover lock and made it refresh
# the drive's _WHERE-THINGS-ARE.md. These pin the merged behaviour so neither side's intent is lost.

def test_drive_ensure_brings_a_parked_folder_back_and_refreshes_the_drive_doc(tmp_path, wt):
    d = _drive(tmp_path)
    before = _tree(wt)
    d.pack(wt, ["build", "node_modules"], item_id="clone:x", kind="clone", marker=True)
    assert (wt / cs.MARKER_JSON).is_file()
    (d.root / "_WHERE-THINGS-ARE.md").unlink(missing_ok=True)
    assert d.ensure(wt) == wt
    assert _tree(wt) == before                       # every byte back, the marker gone
    assert locations.Catalog(d.catalog_path).get("clone:x")["tier"] == "ssd"
    assert (d.root / "_WHERE-THINGS-ARE.md").is_file()


def test_drive_ensure_while_another_mover_runs_is_refused_and_changes_nothing(tmp_path, wt):
    d = _drive(tmp_path)
    d.pack(wt, ["build"], item_id="clone:y", kind="clone", marker=True)
    with d.mover_lock():
        with pytest.raises(cs.ColdError) as e:
            d.ensure(wt)
    assert e.value.code == cs.BUSY
    assert (wt / cs.MARKER_JSON).is_file() and not (wt / "build").exists()
    assert locations.Catalog(d.catalog_path).get("clone:y")["tier"] == "hdd"


def test_drive_cli_keeps_both_pin_and_ensure(tmp_path, monkeypatch, capsys):
    calls = []

    class Fake:
        def set_pinned(self, item_id, pinned):
            calls.append(("pin", item_id, pinned))
            return {"id": item_id, "pinned": int(pinned)}

        def ensure(self, path):
            calls.append(("ensure", path))
            return path

    monkeypatch.setattr(cs, "default_drive", lambda: Fake())
    assert cs.main(["drive", "pin", "a"]) == 0
    assert cs.main(["drive", "unpin", "a"]) == 0
    assert cs.main(["drive", "ensure", str(tmp_path)]) == 0
    assert calls == [("pin", "a", True), ("pin", "a", False), ("ensure", tmp_path)]
    assert str(tmp_path) in capsys.readouterr().out
