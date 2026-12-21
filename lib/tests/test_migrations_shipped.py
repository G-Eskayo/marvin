"""The four shipped migrations, the after-sync hook that runs them, and the runner's edges (#1195).

Each migration runs against a sandbox: subprocess, the instance folder, the stages folder and the history store are
all faked, so nothing on this machine is installed, renamed or written.
    ~/.agents/venv/bin/python -m pytest lib/tests/test_migrations_shipped.py -v
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import migration_runner as mr  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def mig():
    return {m["id"]: m for m in mr.discover()}


# ── what each migration declares ────────────────────────────────────────────────────────────────────────────────

def test_every_shipped_migration_runs_after_a_pull_without_approval(mig):
    assert {k: v["safe"] for k, v in mig.items()} == {
        "0001_install_gh_gate": True, "0002_history_store_schema": True,
        "0003_ticket_stage_names": True, "0004_addon_legacy_grant": True}


def test_only_the_gh_gate_install_is_macos_only(mig):
    assert mig["0001_install_gh_gate"]["os"] == {"macos"}
    assert all(mig[k]["os"] is None for k in ("0002_history_store_schema", "0003_ticket_stage_names", "0004_addon_legacy_grant"))


# ── 0001: install the gh gate ───────────────────────────────────────────────────────────────────────────────────

def test_0001_runs_the_repos_install_script_with_bash_and_a_time_limit(mig, monkeypatch):
    seen = {}

    def fake_run(args, **kw):
        seen["args"], seen["kw"] = args, kw
        return subprocess.CompletedProcess(args, 0, b"", b"")
    monkeypatch.setattr(subprocess, "run", fake_run)
    mig["0001_install_gh_gate"]["execute"](None)
    assert seen["args"][0] == "/bin/bash"
    assert Path(seen["args"][1]).resolve() == (REPO / "bin" / "install-gh-gate.sh").resolve()
    assert seen["kw"]["timeout"] == 60 and seen["kw"]["capture_output"] is True


def test_0001_a_failed_install_is_a_failure_carrying_its_stderr(mig, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, 1, b"", b"no permission\n"))
    with pytest.raises(mr.MigrationError, match="installation failed: no permission$"):
        mig["0001_install_gh_gate"]["execute"](None)


def test_0001_a_hung_install_is_a_failure(mig, monkeypatch):
    def hang(args, **kw):
        raise subprocess.TimeoutExpired(args, kw.get("timeout"))
    monkeypatch.setattr(subprocess, "run", hang)
    with pytest.raises(mr.MigrationError, match="timed out"):
        mig["0001_install_gh_gate"]["execute"](None)


def test_0001_a_missing_install_script_is_a_failure_and_runs_nothing(mig, monkeypatch):
    ran = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: ran.append(a))
    real_exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda p: False if p.name == "install-gh-gate.sh" else real_exists(p))
    with pytest.raises(mr.MigrationError, match="install script not found"):
        mig["0001_install_gh_gate"]["execute"](None)
    assert ran == []


# ── 0002: the history store schema ──────────────────────────────────────────────────────────────────────────────

def test_0002_runs_the_history_store_migration_and_reports_its_failure(mig, monkeypatch):
    import history_store as hs
    calls = []
    monkeypatch.setattr(hs, "migrate", lambda *a, **k: calls.append(1) or {"ok": True})
    mig["0002_history_store_schema"]["execute"](None)
    assert calls == [1]

    def broken(*a, **k):
        raise hs.MigrationError("disk full")
    monkeypatch.setattr(hs, "migrate", broken)
    with pytest.raises(mr.MigrationError, match="history_store migration failed: disk full"):
        mig["0002_history_store_schema"]["execute"](None)


# ── 0003: ticket stage names ────────────────────────────────────────────────────────────────────────────────────

def test_0003_renames_an_old_stage_log_and_leaves_a_missing_folder_alone(mig, monkeypatch, tmp_path):
    import ticket_stages as ts
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "nope")
    mig["0003_ticket_stage_names"]["execute"](None)          # no folder: nothing to do, no error
    assert not (tmp_path / "nope").exists()

    d = tmp_path / "ticket-stages"
    d.mkdir()
    monkeypatch.setattr(ts, "STAGES_DIR", d)
    (d / "1234.json").write_text(json.dumps([{"ts": "2026-12-01T00:00:00Z", "stage": "build"}]))
    mig["0003_ticket_stage_names"]["execute"](None)
    names = sorted(p.name for p in d.iterdir())
    assert "1234.json" not in names and len(names) == 1
    assert json.loads((d / names[0]).read_text()) == [{"ts": "2026-12-01T00:00:00Z", "stage": "build"}]


def test_0003_an_unreadable_log_is_a_failure_and_is_kept(mig, monkeypatch, tmp_path):
    import ticket_stages as ts
    d = tmp_path / "ticket-stages"
    d.mkdir()
    monkeypatch.setattr(ts, "STAGES_DIR", d)
    (d / "1234.json").write_text("{not a list")
    with pytest.raises(mr.MigrationError, match="failed to migrate"):
        mig["0003_ticket_stage_names"]["execute"](None)
    assert (d / "1234.json").read_text() == "{not a list"


# ── 0004: legacy add-on grant ───────────────────────────────────────────────────────────────────────────────────

def _instance(monkeypatch, tmp_path):
    import instance as inst
    monkeypatch.setattr(inst, "instance_dir", lambda: tmp_path)
    return tmp_path / "instance.json"


def test_0004_no_instance_yet_is_skipped_not_failed(mig, monkeypatch, tmp_path):
    _instance(monkeypatch, tmp_path)
    with pytest.raises(mr.SkipMigration):
        mig["0004_addon_legacy_grant"]["execute"](None)


def test_0004_grants_missing_add_ons_and_keeps_an_explicit_no(mig, monkeypatch, tmp_path):
    import addon_migrate
    f = _instance(monkeypatch, tmp_path)
    first = sorted(addon_migrate.KNOWN_ADDONS)[0]
    f.write_text(json.dumps({"features": {first: False}, "name": "x"}))
    mig["0004_addon_legacy_grant"]["execute"](None)
    got = json.loads(f.read_text())
    assert got["features"][first] is False
    assert all(got["features"][a] is True for a in addon_migrate.KNOWN_ADDONS if a != first)
    assert got["name"] == "x" and f.read_text().endswith("\n")


def test_0004_an_already_granted_instance_is_not_rewritten(mig, monkeypatch, tmp_path):
    import addon_migrate
    f = _instance(monkeypatch, tmp_path)
    text = json.dumps({"features": {a: True for a in addon_migrate.KNOWN_ADDONS}})   # not the indented form it would write
    f.write_text(text)
    mig["0004_addon_legacy_grant"]["execute"](None)
    assert f.read_text() == text


def test_0004_a_broken_instance_json_is_a_failure_and_is_left_as_is(mig, monkeypatch, tmp_path):
    f = _instance(monkeypatch, tmp_path)
    f.write_text("{oops")
    with pytest.raises(mr.MigrationError, match="not valid JSON"):
        mig["0004_addon_legacy_grant"]["execute"](None)
    assert f.read_text() == "{oops"


# ── after a sync: run what is due, detached ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("action,which,runs", [
    ("pull", "engine", True), ("mirror", "engine", True), ("push", "engine", False), ("pull", "other", False)])
def test_after_sync_runs_migrations_only_after_pulling_the_engine(monkeypatch, tmp_path, action, which, runs):
    import code_sync
    spawned = []
    monkeypatch.setattr(code_sync, "DEFAULT_REPO", tmp_path / "engine")
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: spawned.append((args, kw)))
    code_sync.run_due_migrations_after_sync(action, tmp_path / ("engine" if which == "engine" else "elsewhere"))
    assert bool(spawned) is runs
    if runs:
        args, kw = spawned[0]
        assert args[1].endswith("migration_runner.py") and args[2:] == ["run"]
        assert kw["start_new_session"] is True and kw["stdout"] is subprocess.DEVNULL


def test_after_sync_a_runner_that_cannot_start_never_breaks_the_sync(monkeypatch, tmp_path):
    import code_sync
    monkeypatch.setattr(code_sync, "DEFAULT_REPO", tmp_path)

    def boom(*a, **k):
        raise OSError("no python")
    monkeypatch.setattr(subprocess, "Popen", boom)
    code_sync.run_due_migrations_after_sync("pull", tmp_path)       # no raise


# ── the runner's edges ──────────────────────────────────────────────────────────────────────────────────────────

def test_numbers_out_of_order_at_the_end_are_refused():
    mods = [{"id": i} for i in ("0001_a", "0002_b", "0002_c")]
    with pytest.raises(mr.InvalidMigrationError, match="not ascending"):
        mr._validate_discovery(mods)
    mr._validate_discovery([{"id": i} for i in ("0001_a", "0002_b", "0003_c")])


@pytest.mark.parametrize("system,expected", [("Darwin", "macos"), ("Linux", "linux"), ("FreeBSD", "freebsd")])
def test_current_os_names(monkeypatch, system, expected):
    import platform
    monkeypatch.setattr(platform, "system", lambda: system)
    assert mr._current_os() == expected


def test_cli_allow_without_an_id_is_a_usage_error(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["migration_runner.py", "run", "--allow"])
    with pytest.raises(SystemExit) as e:
        mr.main()
    assert e.value.code == 1 and "--allow requires an ID" in capsys.readouterr().err


def test_history_lists_every_field_of_each_recorded_migration(tmp_path):
    import history_store as hs
    c = hs.connect(tmp_path / "marvin.db")
    hs.record_migration(c, "0001_a", "applied", engine_commit="abc", source_hash="h1", detail="ok")
    got = hs.list_migrations(c)
    assert len(got) == 1
    row = got[0]
    assert (row["migration_id"], row["status"], row["engine_commit"], row["source_hash"], row["detail"]) == \
        ("0001_a", "applied", "abc", "h1", "ok")
    assert isinstance(row["applied_at"], float)
    c.close()


def test_moving_an_empty_stage_log_with_nothing_at_the_new_name_just_removes_it(tmp_path):
    import migrate_ticket_stages as mts
    src, dst = tmp_path / "1.json", tmp_path / "new.json"
    src.write_text("[]")
    mts.apply_move(src, dst)
    assert not src.exists() and not dst.exists()


def test_moving_an_empty_stage_log_onto_an_existing_one_keeps_its_events(tmp_path):
    import migrate_ticket_stages as mts
    src, dst = tmp_path / "1.json", tmp_path / "new.json"
    src.write_text("[]")
    dst.write_text(json.dumps([{"ts": "t1", "stage": "x"}]))
    mts.apply_move(src, dst)
    assert not src.exists() and json.loads(dst.read_text()) == [{"ts": "t1", "stage": "x"}]


def test_a_sync_hands_its_own_action_and_repo_to_the_migration_hook(monkeypatch, tmp_path):
    import code_sync
    import job_events
    import machine_profile
    seen = []
    monkeypatch.setattr(machine_profile, "pull_only", lambda: False)
    monkeypatch.setattr(job_events, "step", lambda *a, **k: None)
    monkeypatch.setattr(code_sync, "pull", lambda repo: None)
    monkeypatch.setattr(code_sync, "peer_care_after_sync", lambda *a: None)
    monkeypatch.setattr(code_sync, "run_due_migrations_after_sync", lambda action, repo: seen.append((action, repo)))
    monkeypatch.setattr(sys, "argv", ["code_sync.py", "pull", str(tmp_path)])
    code_sync.main()
    assert seen == [("pull", tmp_path)]


def test_out_of_order_names_the_two_migrations_involved():
    with pytest.raises(mr.InvalidMigrationError) as e:
        mr._validate_discovery([{"id": i} for i in ("0001_a", "0003_b", "0002_c")])
    assert "0003_b (=3) before 0002_c (=2)" in str(e.value)


def test_cli_run_prints_a_summary_unless_json_is_asked_for(monkeypatch, capsys):
    monkeypatch.setattr(mr, "run_due_migrations", lambda allow=None: {"applied": ["0001_a"], "skipped": [], "failed": []})
    monkeypatch.setattr(sys, "argv", ["migration_runner.py", "run"])
    mr.main()
    assert capsys.readouterr().out.startswith("Applied: ['0001_a']")
    monkeypatch.setattr(sys, "argv", ["migration_runner.py", "run", "--json"])
    mr.main()
    assert json.loads(capsys.readouterr().out)["applied"] == ["0001_a"]


def test_0004_writes_the_instance_with_sorted_keys(mig, monkeypatch, tmp_path):
    f = _instance(monkeypatch, tmp_path)
    f.write_text(json.dumps({"zeta": 1, "alpha": 2}))
    mig["0004_addon_legacy_grant"]["execute"](None)
    keys = list(json.loads(f.read_text()))
    assert keys == sorted(keys)


def test_moving_a_stage_log_that_is_already_gone_is_a_no_op(tmp_path):
    import migrate_ticket_stages as mts
    mts.apply_move(tmp_path / "1.json", tmp_path / "new.json")
    assert list(tmp_path.iterdir()) == []
