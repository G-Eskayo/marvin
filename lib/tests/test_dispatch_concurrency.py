"""dispatch_concurrency: the parallel-dispatch settings and the guard rails (ADR 0052, ticket #194).
Also tests task record tracking, reaping, and dispatch-state summary updates (AC 0193)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dispatch_concurrency as dc  # noqa: E402

ON = {**dc.DEFAULTS, "parallel": True}


def ok_readers(**over):
    r = dict(slots_in_use=lambda m: 0, disk_free_gb=lambda m: 100, github_budget_pct=lambda: 90,
             breaker_tripped=lambda: [], missing_tools=lambda m: [])
    r.update(over)
    return r


# --- settings ---

def test_defaults_are_off_one_per_project_mini_two_macbook_one():
    assert dc.DEFAULTS["parallel"] is False and dc.DEFAULTS["max_per_project"] == 1
    assert dc.DEFAULTS["machine_slots"] == {"mac-mini-1": 2, "macbook-pro-1": 1}


def test_missing_or_broken_file_falls_back_to_the_defaults(tmp_path):
    assert dc.load(tmp_path / "nope.json") == dc.DEFAULTS
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert dc.load(bad) == dc.DEFAULTS


def test_invalid_values_fall_back_field_by_field_not_wholesale(tmp_path):
    p = tmp_path / "d.json"
    p.write_text(json.dumps({"parallel": True, "max_total": -3, "max_per_project": "x", "machine_slots": {"mac-mini-1": 4}}))
    s = dc.load(p)
    assert s["parallel"] is True and s["max_total"] == dc.DEFAULTS["max_total"] and s["max_per_project"] == 1
    assert s["machine_slots"]["mac-mini-1"] == 4 and s["machine_slots"]["macbook-pro-1"] == 1


def test_validate_names_each_problem_and_save_refuses_invalid(tmp_path):
    assert dc.validate({**ON, "max_total": 0})[1] == ["max_total must be a whole number from 1 to 8"]
    assert dc.validate({**ON, "max_per_project": 99})[1] == ["max_per_project must be a whole number from 1 to 8"]
    assert dc.validate({**ON, "wip_cap": 0})[1] == ["wip_cap must be a whole number from 1 to 8"]
    with pytest.raises(ValueError, match="max_total"):
        dc.save({**ON, "max_total": 0}, tmp_path / "d.json")
    assert not (tmp_path / "d.json").exists()


def test_wip_cap_defaults_to_5_and_validates_as_whole_number():
    assert dc.DEFAULTS["wip_cap"] == 5
    assert dc.validate({**ON, "wip_cap": 3})[0]["wip_cap"] == 3
    _, problems = dc.validate({**ON, "wip_cap": -1})
    assert any("wip_cap" in p for p in problems)
    _, problems = dc.validate({**ON, "wip_cap": "x"})
    assert any("wip_cap" in p for p in problems)


def test_save_then_load_round_trips(tmp_path):
    p = tmp_path / "d.json"
    dc.save({**ON, "max_total": 3}, p)
    assert dc.load(p)["max_total"] == 3 and dc.load(p)["parallel"] is True


# --- merge-on-set ---

def test_merge_non_dict_patch_returns_copy_of_base():
    """Non-dict patch argument returns a copy of base, unchanged."""
    base = {"a": 1, "b": {"c": 2}}
    assert dc._merge(base, None) == base and dc._merge(base, None) is not base
    assert dc._merge(base, 123) == base and dc._merge(base, "str") == base


def test_merge_skips_none_values_at_top_level():
    """None values in patch don't overwrite base fields."""
    base = {"parallel": True, "max_total": 5}
    patch = {"parallel": None, "max_total": 3}
    result = dc._merge(base, patch)
    assert result["parallel"] is True and result["max_total"] == 3


def test_merge_skips_none_values_in_nested_sections():
    """None values nested inside sections don't overwrite base fields."""
    base = {
        "machine_slots": {"mac-mini-1": 2, "macbook-pro-1": 1},
        "box_builds": {"slots": 1, "memory_mb": 6144},
    }
    patch = {
        "machine_slots": {"mac-mini-1": None, "macbook-pro-1": 3},
        "box_builds": {"slots": 0, "memory_mb": None},
    }
    result = dc._merge(base, patch)
    assert result["machine_slots"]["mac-mini-1"] == 2  # None skipped, not overwritten
    assert result["machine_slots"]["macbook-pro-1"] == 3
    assert result["box_builds"]["slots"] == 0
    assert result["box_builds"]["memory_mb"] == 6144  # None skipped


def test_merge_nested_sections_merge_per_key_only_when_patch_is_dict():
    """Nested sections merge per-key when patch value is a dict; otherwise pass through raw."""
    base = {
        "machine_slots": {"mac-mini-1": 2, "macbook-pro-1": 1},
        "credit_slots": {"mac-mini-1": 0},
    }
    patch = {
        "machine_slots": {"mac-mini-1": 3},  # dict: merge per-key
        "credit_slots": ["not", "a", "dict"],  # not dict: pass through raw
    }
    result = dc._merge(base, patch)
    assert result["machine_slots"] == {"mac-mini-1": 3, "macbook-pro-1": 1}
    assert result["credit_slots"] == ["not", "a", "dict"]


def test_save_rejects_non_dict_settings_immediately():
    """Calling save() with non-dict settings raises ValueError without reading or writing."""
    with pytest.raises(ValueError, match="settings must be an object"):
        dc.save(None)
    with pytest.raises(ValueError, match="settings must be an object"):
        dc.save([1, 2])
    with pytest.raises(ValueError, match="settings must be an object"):
        dc.save("string")


def test_save_merges_onto_current_config_and_preserves_unmentioned_fields(tmp_path):
    """save() merges patch onto current config: fields not in patch stay as they were."""
    p = tmp_path / "d.json"
    dc.save({
        **ON,
        "max_total": 5,
        "box_builds": {"slots": 1},
        "machine_slots": {"mac-mini-1": 2, "macbook-pro-1": 2},
    }, p)
    # Partial update: only max_total and machine_slots.mac-mini-1 changed
    dc.save({"max_total": 3, "machine_slots": {"mac-mini-1": 1}}, p)
    result = dc.load(p)
    assert result["max_total"] == 3
    assert result["machine_slots"]["mac-mini-1"] == 1
    assert result["machine_slots"]["macbook-pro-1"] == 2  # unchanged from prior save
    assert result["parallel"] is True  # unchanged


def test_save_starts_from_defaults_when_file_missing(tmp_path):
    """save() with missing file starts from DEFAULTS, merges patch, then writes."""
    p = tmp_path / "nope.json"
    dc.save({"parallel": True, "max_total": 4}, p)
    result = dc.load(p)
    assert result["parallel"] is True
    assert result["max_total"] == 4
    assert result["machine_slots"] == dc.DEFAULTS["machine_slots"]


def test_save_starts_from_defaults_when_file_unreadable(tmp_path):
    """save() with unreadable file starts from DEFAULTS, merges patch, then writes."""
    p = tmp_path / "bad.json"
    p.write_text("{not json}")
    dc.save({"parallel": True}, p)
    result = dc.load(p)
    assert result["parallel"] is True


def test_save_validates_merged_result_and_rejects_invalid():
    """Merged result must pass validation; invalid values are rejected (nothing written)."""
    with pytest.raises(ValueError, match="max_total"):
        dc.save({"max_total": 0})


def test_validate_rejects_non_dict_machine_slots():
    """machine_slots present, non-null, non-dict is reported as a problem."""
    clean, problems = dc.validate({"machine_slots": "not a dict"})
    assert "machine_slots must be an object" in problems


def test_validate_rejects_non_dict_credit_slots_and_guards():
    """credit_slots and guards present, non-null, non-dict are reported as problems."""
    clean, problems = dc.validate({
        "credit_slots": 123,
        "guards": ["not", "a", "dict"],
    })
    assert "credit_slots must be an object" in problems
    assert "guards must be an object" in problems


def test_shipped_config_survives_partial_update_preserving_other_nested_fields(tmp_path):
    """Regression: the incident was that save({"max_total": 5, "machine_slots": {...}}) lost
    parallel, box_builds.slots, and other fields. This test uses the real shipped config as
    fixture input and simulates the exact partial call, verifying all existing nested fields survive."""
    import json
    from pathlib import Path
    real_config = json.loads((Path(__file__).resolve().parents[2] / "config" / "dispatch.json").read_text())

    # Save the real config to a temp file
    p = tmp_path / "dispatch.json"
    p.write_text(json.dumps(real_config) + "\n")

    # Simulate the exact partial update that broke it: change max_total and machine_slots only
    partial = {
        "max_total": 5,
        "machine_slots": {
            "mac-mini-1": 2,
            "macbook-pro-1": 2,
        },
    }
    result = dc.save(partial, p)

    # Verify critical fields survived the update
    assert result["parallel"] == real_config["parallel"]  # from original
    assert result["max_per_project"] == real_config["max_per_project"]  # from original
    assert result["max_total"] == 5  # from patch
    assert result["machine_slots"]["mac-mini-1"] == 2  # from patch
    assert result["machine_slots"]["macbook-pro-1"] == 2  # from patch
    assert result["box_builds"]["slots"] == real_config["box_builds"]["slots"]  # from original, NOT reset to 0
    assert result["credit_slots"]["mac-mini-1"] == real_config["credit_slots"]["mac-mini-1"]  # from original
    assert result["guards"]["min_disk_gb"] == real_config["guards"]["min_disk_gb"]  # from original


def test_save_with_invalid_existing_config_starts_from_defaults_and_merges(tmp_path):
    """save() with invalid existing config starts from DEFAULTS (not an error), merges patch, validates."""
    p = tmp_path / "d.json"
    p.write_text(json.dumps({
        "parallel": "not a bool",
        "max_total": -1,
        "machine_slots": "broken",
    }))
    # Merge onto the broken config, starting from defaults because it's invalid
    dc.save({"parallel": True, "max_total": 3}, p)
    result = dc.load(p)
    assert result["parallel"] is True
    assert result["max_total"] == 3
    # machine_slots reverted to defaults, not carried from invalid config
    assert result["machine_slots"] == dc.DEFAULTS["machine_slots"]


def test_merge_adds_new_nested_keys_not_in_base():
    """Merge can add new keys to a nested section not in base."""
    base = {"machine_slots": {"mac-mini-1": 2}}
    patch = {"machine_slots": {"new-machine": 1}}
    result = dc._merge(base, patch)
    assert result["machine_slots"]["mac-mini-1"] == 2
    assert result["machine_slots"]["new-machine"] == 1


# --- limits ---

def test_off_means_exactly_one_per_machine_whatever_else_says():
    off = {**dc.DEFAULTS, "max_total": 8}
    assert dc.effective_limit(off, "mac-mini-1") == 1 and dc.effective_limit(off, "macbook-pro-1") == 1


def test_on_is_the_smaller_of_machine_slots_and_max_total():
    assert dc.effective_limit({**ON, "max_total": 5}, "mac-mini-1") == 2
    assert dc.effective_limit({**ON, "max_total": 1}, "mac-mini-1") == 1
    assert dc.effective_limit(ON, "macbook-pro-1") == 1


def test_a_machine_nobody_listed_gets_one_slot():
    assert dc.effective_limit(ON, "node-3") == 1


# --- machine_slots 0: paused machine ─ tests 1–6 ───────────────────────

def test_validate_accepts_zero_for_machine_slots():
    """machine_slots can be 0 to explicitly pause a machine."""
    clean, problems = dc.validate({**ON, "machine_slots": {"mac-mini-1": 0}})
    assert not problems
    assert clean["machine_slots"]["mac-mini-1"] == 0


def test_validate_rejects_negative_for_machine_slots():
    clean, problems = dc.validate({**ON, "machine_slots": {"mac-mini-1": -1}})
    assert "machine_slots.mac-mini-1" in problems[0]
    assert clean["machine_slots"]["mac-mini-1"] == dc.DEFAULTS["machine_slots"]["mac-mini-1"]


def test_effective_limit_returns_zero_for_explicitly_paused_machine_on():
    """When parallel is on and a machine's slots are set to 0, effective_limit returns 0 (paused)."""
    settings = {**ON, "machine_slots": {"mac-mini-1": 0, "macbook-pro-1": 1}}
    assert dc.effective_limit(settings, "mac-mini-1") == 0
    assert dc.effective_limit(settings, "macbook-pro-1") == 1


def test_effective_limit_returns_zero_before_max_floor():
    """Zero is returned as-is, not bumped to 1 by the max(1, ...) floor."""
    settings = {**ON, "machine_slots": {"paused-node": 0}}
    assert dc.effective_limit(settings, "paused-node") == 0


def test_paused_machine_refuses_with_paused_reason():
    """can_start_another refuses a paused machine with a specific 'paused' reason."""
    settings = {**ON, "machine_slots": {"mac-mini-1": 0}}
    ok, why = dc.can_start_another("mac-mini-1", settings, **ok_readers(slots_in_use=lambda m: 0))
    assert not ok
    assert why == "mac-mini-1 is paused (config/dispatch.json machine_slots)"


def test_save_preserves_zero_in_machine_slots(tmp_path):
    """Saving a config with machine_slots: {machine: 0} preserves the zero."""
    p = tmp_path / "d.json"
    dc.save({**ON, "machine_slots": {"mac-mini-1": 0, "macbook-pro-1": 2}}, p)
    result = dc.load(p)
    assert result["machine_slots"]["mac-mini-1"] == 0
    assert result["machine_slots"]["macbook-pro-1"] == 2


# --- guard rails ---

def test_starts_when_a_slot_is_free_and_every_guard_passes():
    assert dc.can_start_another("mac-mini-1", ON, **ok_readers()) == (True, None)


def test_refuses_when_the_machine_is_full():
    ok, why = dc.can_start_another("mac-mini-1", ON, **ok_readers(slots_in_use=lambda m: 2))
    assert not ok and why == "mac-mini-1 is full: 2 of 2 slots in use"


def test_off_still_allows_exactly_one_and_ignores_guards():
    off = dc.DEFAULTS
    assert dc.can_start_another("mac-mini-1", off, **ok_readers(disk_free_gb=lambda m: 1)) == (True, None)
    ok, why = dc.can_start_another("mac-mini-1", off, **ok_readers(slots_in_use=lambda m: 1))
    assert not ok and "1 of 1" in why


def test_low_disk_names_the_numbers():
    ok, why = dc.can_start_another("mac-mini-1", ON, **ok_readers(disk_free_gb=lambda m: 9, slots_in_use=lambda m: 1))
    assert not ok and why == "disk 9 GB free on mac-mini-1, minimum 15"


def test_low_github_budget_names_the_numbers():
    ok, why = dc.can_start_another("mac-mini-1", ON, **ok_readers(github_budget_pct=lambda: 12, slots_in_use=lambda m: 1))
    assert not ok and why == "GitHub request budget 12% left, minimum 20%"


def test_a_tripped_circuit_breaker_pauses_new_starts():
    trip = [{"project": "o/clarity", "signature": "xcode missing"}]
    ok, why = dc.can_start_another("mac-mini-1", ON, **ok_readers(breaker_tripped=lambda: trip, slots_in_use=lambda m: 1))
    assert not ok and "circuit breaker" in why and "clarity" in why


def test_missing_required_tools_name_them():
    ok, why = dc.can_start_another("macbook-pro-1", ON, **ok_readers(missing_tools=lambda m: ["xcodebuild", "swift"]))
    assert not ok and why == "macbook-pro-1 lacks tools the project needs: xcodebuild, swift"


def test_an_unreadable_guard_never_blocks_starting():
    boom = lambda *a: (_ for _ in ()).throw(RuntimeError("gh down"))
    assert dc.can_start_another("mac-mini-1", ON, **ok_readers(github_budget_pct=boom, disk_free_gb=lambda m: None)) == (True, None)


def test_cli_get_prints_settings_and_set_refuses_invalid(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(dc, "PATH", tmp_path / "d.json")
    assert dc._cli(["get"]) == 0 and json.loads(capsys.readouterr().out)["parallel"] is False
    assert dc._cli(["set", json.dumps({**ON, "max_total": 3})]) == 0
    assert dc.load()["max_total"] == 3
    assert dc._cli(["set", json.dumps({**ON, "max_total": 0})]) == 1
    assert "max_total" in capsys.readouterr().err and dc.load()["max_total"] == 3
    assert dc._cli(["set", "{not json"]) == 1


# --- task record tracking ---

def test_partition_alive_separates_alive_and_dead_processes():
    records = [
        {"task_id": "a", "pid": 1, "machine": "m1"},  # init, always alive
        {"task_id": "b", "pid": 999999, "machine": "m1"},  # very unlikely to exist
    ]
    def is_alive(pid):
        return pid == 1
    alive, dead = dc.partition_alive(records, is_alive)
    assert [r["task_id"] for r in alive] == ["a"]
    assert [r["task_id"] for r in dead] == ["b"]


def test_partition_alive_handles_missing_pid():
    records = [
        {"task_id": "a", "machine": "m1"},  # no pid key
        {"task_id": "b", "pid": None, "machine": "m1"},
    ]
    def is_alive(pid):
        return True  # should never be called
    alive, dead = dc.partition_alive(records, is_alive)
    assert not alive and len(dead) == 2


def test_read_task_records_globs_json_files_and_skips_malformed():
    tmp = Path(__import__("tempfile").mkdtemp())
    try:
        (tmp / "task1.json").write_text('{"task_id": "t1", "pid": 123}')
        (tmp / "task2.json").write_text('{"task_id": "t2", "pid": 456}')
        (tmp / "broken.json").write_text('{not json}')
        records = dc._read_task_records(tmp)
        assert len(records) == 2
        assert {r["task_id"] for r in records} == {"t1", "t2"}
    finally:
        import shutil
        shutil.rmtree(tmp)


def test_reap_unlinks_dead_record_files():
    tmp = Path(__import__("tempfile").mkdtemp())
    try:
        (tmp / "t1.json").write_text('{"task_id": "t1"}')
        (tmp / "t2.json").write_text('{"task_id": "t2"}')
        dead = [{"task_id": "t1"}, {"task_id": "t2"}]
        dc._reap(dead, tmp)
        assert not (tmp / "t1.json").exists()
        assert not (tmp / "t2.json").exists()
    finally:
        import shutil
        shutil.rmtree(tmp)


def test_slots_in_use_reads_and_reaps_dead_and_filters_by_machine():
    tmp = Path(__import__("tempfile").mkdtemp())
    try:
        records = [
            {"task_id": "a", "pid": 1, "machine": "m1"},
            {"task_id": "b", "pid": 999999, "machine": "m1"},
            {"task_id": "c", "pid": 1, "machine": "m2"},
        ]
        for r in records:
            (tmp / f"{r['task_id']}.json").write_text(json.dumps(r))

        def fake_is_alive(pid):
            return pid == 1

        alive = dc.slots_in_use("m1", is_alive=fake_is_alive, tasks_dir=tmp)
        assert [r["task_id"] for r in alive] == ["a"]

        assert not (tmp / "b.json").exists()  # reaped
        assert (tmp / "a.json").exists()
        assert (tmp / "c.json").exists()  # filtered out, not reaped
    finally:
        import shutil
        shutil.rmtree(tmp)


def test_refresh_dispatch_state_summary_busy_when_records_exist(tmp_path, monkeypatch):
    monkeypatch.setattr(dc, "DISPATCH_STATE_PATH", tmp_path / "state.json")
    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir()

    records = [
        {"task_id": "t1", "task": "task one", "started_at": "2026-10-07T10:00:00Z", "pid": 100},
        {"task_id": "t2", "task": "task two", "started_at": "2026-10-07T10:05:00Z", "pid": 100},
    ]
    for r in records:
        (tasks_dir / f"{r['task_id']}.json").write_text(json.dumps(r))

    def fake_is_alive(pid):
        return True  # all PIDs are alive for this test

    monkeypatch.setattr(dc, "_pid_alive", fake_is_alive)
    dc.refresh_dispatch_state_summary(tasks_dir)
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["busy"] is True
    assert state["task_id"] == "t1"  # earliest
    assert state["started_at"] == "2026-10-07T10:00:00Z"


def test_refresh_dispatch_state_summary_idle_when_no_records(tmp_path, monkeypatch):
    monkeypatch.setattr(dc, "DISPATCH_STATE_PATH", tmp_path / "state.json")
    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir()

    dc.refresh_dispatch_state_summary(tasks_dir)
    state = json.loads((tmp_path / "state.json").read_text())
    import stamped
    assert {k: v for k, v in state.items() if k not in stamped.STAMP_KEYS} == {"busy": False}
    assert state["tolerance_s"] == dc.DISPATCH_TOLERANCE_S and state["alive_at"]  # stamped (marvin#1223)


def test_the_shipped_dispatch_config_is_valid_and_turns_box_builds_on():
    """config/dispatch.json asked for 2 box slots while BOX_MAX_SLOTS is 1, so validate() dropped the value and the
    default 0 turned box builds off for weeks without anyone seeing it (found live 2026-11-12). Every field of the
    shipped file must survive validation."""
    import json
    from pathlib import Path
    raw = json.loads((Path(__file__).resolve().parents[2] / "config" / "dispatch.json").read_text())
    clean, problems = dc.validate(raw)
    assert problems == []
    assert dc.box_slots(clean) >= 1


# --- corrupt config recovery ---

def test_save_recovers_from_git_when_config_is_corrupt(tmp_path):
    """When the live config file is corrupt (not valid JSON), save() tries to recover the last good version from git.
    The repaired config merges the patch onto that recovered version (not DEFAULTS), the corrupt text is preserved
    in a timestamped backup, and on_repair callback fires with the backup path."""
    # Set up a tiny git repo with a good config committed
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    config_file = repo_root / "config" / "dispatch.json"
    config_file.parent.mkdir(parents=True)

    good_config = {**ON, "max_total": 5, "machine_slots": {"mac-mini-1": 2, "macbook-pro-1": 1}}
    config_file.write_text(json.dumps(good_config) + "\n")

    # Initialize git repo and commit the good config
    import subprocess
    subprocess.run(["git", "init"], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "add", "."], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_root, capture_output=True, check=True)

    # Corrupt the working copy
    config_file.write_text("{not json")

    # Mock run to use the repo
    def mock_run(*args, **kwargs):
        return subprocess.run(*args, cwd=repo_root, **kwargs)

    # Save with a patch, using the mocked run
    repairs = []
    def on_repair(backup_path):
        repairs.append(backup_path)

    import tempfile
    with tempfile.TemporaryDirectory() as tmpdir:
        monkeypatch = __import__("pytest").MonkeyPatch()
        monkeypatch.setattr(dc, "_REPO_ROOT", repo_root)
        result = dc.save({"max_total": 4}, config_file, run=mock_run, on_repair=on_repair)

    # The result should merge the patch onto the recovered good config
    assert result["max_total"] == 4
    assert result["parallel"] is True  # from the good config
    assert result["machine_slots"]["mac-mini-1"] == 2

    # A backup file should have been created
    assert len(repairs) == 1
    backup = repairs[0]
    assert backup.name.startswith("dispatch.json.corrupt-")
    assert backup.read_text() == "{not json"


def test_save_falls_back_to_defaults_when_git_has_no_good_copy(tmp_path):
    """When the live config is corrupt and git has no good copy (file not committed), behavior is unchanged:
    merge onto DEFAULTS, no backup, on_repair not called."""
    config_file = tmp_path / "dispatch.json"
    config_file.write_text("{not json")

    repairs = []
    def on_repair(backup_path):
        repairs.append(backup_path)

    # git.py with no commits or the file not in git
    def mock_run(*args, **kwargs):
        raise subprocess.CalledProcessError(128, "git")

    result = dc.save({"max_total": 4}, config_file, run=mock_run, on_repair=on_repair)

    # Should fall back to defaults
    assert result["max_total"] == 4
    assert result["machine_slots"] == dc.DEFAULTS["machine_slots"]
    assert len(repairs) == 0  # on_repair not called
    # No backup file created
    corrupt_files = list(tmp_path.glob("*.corrupt-*"))
    assert len(corrupt_files) == 0


def test_save_falls_back_to_defaults_when_git_itself_fails(tmp_path):
    """When git command fails (repo missing, detached HEAD, etc.), recovery doesn't crash: defaults, no backup."""
    config_file = tmp_path / "dispatch.json"
    config_file.write_text("{not json")

    repairs = []
    def on_repair(backup_path):
        repairs.append(backup_path)

    # Mock run that fails
    def mock_run(*args, **kwargs):
        raise Exception("git not found")

    result = dc.save({"max_total": 4}, config_file, run=mock_run, on_repair=on_repair)

    assert result["max_total"] == 4
    assert result["machine_slots"] == dc.DEFAULTS["machine_slots"]
    assert len(repairs) == 0
    corrupt_files = list(tmp_path.glob("*.corrupt-*"))
    assert len(corrupt_files) == 0


def test_save_falls_back_to_defaults_when_committed_copy_is_also_invalid(tmp_path):
    """When the live config is corrupt AND the committed copy is also invalid JSON, still falls back gracefully."""
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    config_file = repo_root / "config" / "dispatch.json"
    config_file.parent.mkdir(parents=True)

    # Commit invalid JSON
    config_file.write_text("{also invalid")
    import subprocess
    subprocess.run(["git", "init"], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "add", "."], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_root, capture_output=True, check=True)

    # Corrupt the working copy differently
    config_file.write_text("{not json")

    def mock_run(*args, **kwargs):
        return subprocess.run(*args, cwd=repo_root, **kwargs)

    repairs = []
    def on_repair(backup_path):
        repairs.append(backup_path)

    result = dc.save({"max_total": 4}, config_file, run=mock_run, on_repair=on_repair)

    # Should fall back to defaults
    assert result["max_total"] == 4
    assert result["machine_slots"] == dc.DEFAULTS["machine_slots"]
    assert len(repairs) == 0  # committed copy was also invalid


def test_save_leaves_valid_but_wrong_shaped_json_alone(tmp_path):
    """Valid JSON that's the wrong type (array instead of object) is handled per-field (existing behavior),
    not treated as a corruption that triggers recovery."""
    config_file = tmp_path / "dispatch.json"
    config_file.write_text(json.dumps([1, 2, 3]))  # valid JSON, wrong shape

    repairs = []
    def on_repair(backup_path):
        repairs.append(backup_path)

    result = dc.save({"max_total": 4}, config_file, on_repair=on_repair)

    # Should handle gracefully (existing load() behavior): falls back to defaults
    assert result["max_total"] == 4
    assert len(repairs) == 0  # not a JSONDecodeError, so no recovery
    # No backup file
    corrupt_files = list(tmp_path.glob("*.corrupt-*"))
    assert len(corrupt_files) == 0


def test_second_save_after_recovery_does_not_recreate_backup(tmp_path, monkeypatch):
    """After recovery + repair, a second save() with a different patch merges onto the repaired config,
    not onto defaults, and doesn't create a second backup."""
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    config_file = repo_root / "config" / "dispatch.json"
    config_file.parent.mkdir(parents=True)

    good_config = {**ON, "max_total": 5}
    config_file.write_text(json.dumps(good_config) + "\n")

    import subprocess
    subprocess.run(["git", "init"], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "add", "."], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_root, capture_output=True, check=True)

    config_file.write_text("{not json")

    monkeypatch.setattr(dc, "_REPO_ROOT", repo_root)

    def mock_run(*args, **kwargs):
        return subprocess.run(*args, cwd=repo_root, **kwargs)

    # First save (recovery)
    dc.save({"max_total": 4}, config_file, run=mock_run)

    backups_after_first = list(config_file.parent.glob("*.corrupt-*"))
    assert len(backups_after_first) == 1

    # Second save with different patch
    dc.save({"max_total": 3}, config_file, run=mock_run)

    # Still only one backup
    backups_after_second = list(config_file.parent.glob("*.corrupt-*"))
    assert len(backups_after_second) == 1

    # Second patch merged onto the repaired config
    result = dc.load(config_file)
    assert result["max_total"] == 3
    assert result["parallel"] is True


def test_last_good_from_git_returns_none_for_path_outside_repo(tmp_path, monkeypatch):
    """_last_good_from_git should not attempt git access for paths outside _REPO_ROOT."""
    target = tmp_path / "other" / "config.json"
    target.parent.mkdir(parents=True)
    target.write_text("{not json")

    call_log = []
    def mock_run(*args, **kwargs):
        call_log.append(args)
        raise Exception("should not call git")

    # _REPO_ROOT is not tmp_path, so no git call should happen
    repo_root = tmp_path / "real_repo"
    repo_root.mkdir()
    monkeypatch.setattr(dc, "_REPO_ROOT", repo_root)

    result = dc._last_good_from_git(target, run=mock_run)

    assert result is None
    assert len(call_log) == 0  # no git call


def test_backup_filenames_do_not_collide_within_same_second(tmp_path, monkeypatch):
    """Two repairs in rapid succession should produce distinct backup files (using microsecond timestamps)."""
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    config_file = repo_root / "config" / "dispatch.json"
    config_file.parent.mkdir(parents=True)

    good_config = {**ON, "max_total": 5}
    config_file.write_text(json.dumps(good_config) + "\n")

    import subprocess
    subprocess.run(["git", "init"], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "add", "."], cwd=repo_root, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_root, capture_output=True, check=True)

    monkeypatch.setattr(dc, "_REPO_ROOT", repo_root)

    def mock_run(*args, **kwargs):
        return subprocess.run(*args, cwd=repo_root, **kwargs)

    # First repair
    config_file.write_text("{not json1")
    dc.save({"max_total": 4}, config_file, run=mock_run)

    # Second repair in rapid succession
    config_file.write_text("{not json2")
    dc.save({"max_total": 3}, config_file, run=mock_run)

    backups = list(config_file.parent.glob("*.corrupt-*"))
    assert len(backups) == 2  # two distinct backups, not clobbered

    # Verify content differs
    contents = {b.read_text() for b in backups}
    assert "{not json1" in contents or "{not json2" in contents  # at least one of them
