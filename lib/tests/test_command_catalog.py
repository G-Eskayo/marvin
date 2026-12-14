"""Command catalog (marvin#1196): find marvin's commands and read their `# marvin:` declarations, without running them.

Every fixture repo is under tmp_path. Nothing here runs a catalogued script: the catalog reads files, never executes
them (the run-every-script --help check was taken out of this ticket; it needs a real sandbox first).
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import command_catalog as cc  # noqa: E402


def _repo(tmp_path, files: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    root.mkdir(exist_ok=True)
    return root


# ── discovery ───────────────────────────────────────────────────────────────

def test_discover_finds_lib_skill_scripts_and_bin_but_no_tests(tmp_path):
    root = _repo(tmp_path, {
        "lib/a.py": "", "lib/tests/test_a.py": "", "lib/notes.txt": "",
        "skills/s/scripts/run.py": "", "skills/s/scripts/tests/test_run.py": "",
        "bin/marvin-x": "#!/bin/bash\n",
    })
    rels = sorted(str(p.relative_to(root)) for p in cc.discover(root))
    assert rels == ["bin/marvin-x", "lib/a.py", "skills/s/scripts/run.py"]


# ── parsing ─────────────────────────────────────────────────────────────────

def test_a_one_line_declaration_after_a_shebang(tmp_path):
    root = _repo(tmp_path, {"lib/a.py": "#!/usr/bin/env python3\n# marvin: pack: core | name: aa | summary: Does A\nimport sys\n"})
    assert cc.parse_declaration(root / "lib/a.py") == {"pack": "core", "name": "aa", "summary": "Does A"}


def test_continuation_lines_and_typed_values(tmp_path):
    root = _repo(tmp_path, {"lib/a.py": (
        "# marvin: pack: fleet\n# requires-sudo\n# side-effects: false\n# arguments: [\"--dry-run\"]\nx = 1\n")})
    d = cc.parse_declaration(root / "lib/a.py")
    assert d == {"pack": "fleet", "requires-sudo": True, "side-effects": False, "arguments": ["--dry-run"]}
    assert d["side-effects"] is False  # never the truthy string "false"


def test_the_block_ends_at_the_first_comment_that_is_not_a_known_key(tmp_path):
    root = _repo(tmp_path, {"lib/a.py": "# marvin: pack: core\n# TODO: fix this\n# A plain sentence.\n# side-effects: false\n"})
    assert cc.parse_declaration(root / "lib/a.py") == {"pack": "core"}


def test_marvin_inside_another_word_is_not_a_declaration(tmp_path):
    root = _repo(tmp_path, {
        "bin/marvin-commands": "#!/bin/bash\n# marvin-commands: show the catalog\nexec x\n",
        "lib/b.py": "# see marvin: docs\nimport os\n",
    })
    assert cc.parse_declaration(root / "bin/marvin-commands") is None
    assert cc.parse_declaration(root / "lib/b.py") is None


def test_a_declaration_after_code_is_ignored(tmp_path):
    root = _repo(tmp_path, {"lib/a.py": "import os\n# marvin: pack: core\n"})
    assert cc.parse_declaration(root / "lib/a.py") is None


def test_an_unreadable_file_has_no_declaration(tmp_path):
    assert cc.parse_declaration(tmp_path / "missing.py") is None


# ── the catalog ─────────────────────────────────────────────────────────────

def test_undeclared_files_are_listed_but_not_put_in_a_pack(tmp_path):
    root = _repo(tmp_path, {"lib/plain.py": '"""Plain helper."""\n'})
    entry = cc.build_catalog(root)["plain"]
    assert entry["pack"] is None and entry["declared"] is False
    assert entry["summary"] == "Plain helper."
    assert entry["side-effects"] is True and entry["requires-sudo"] is False  # the safe defaults


def test_a_declared_name_and_pack_are_used(tmp_path):
    root = _repo(tmp_path, {"lib/a.py": "# marvin: pack: research | name: dig | summary: Digs\n"})
    cat = cc.build_catalog(root)
    assert cat["dig"]["pack"] == "research" and cat["dig"]["path"] == "lib/a.py" and cat["dig"]["declared"] is True


def test_the_same_stem_in_two_places_keeps_both_under_their_paths(tmp_path):
    root = _repo(tmp_path, {"skills/a/scripts/run.py": "", "skills/b/scripts/run.py": "", "lib/solo.py": ""})
    cat = cc.build_catalog(root)  # never raises on a collision
    assert "run" not in cat
    assert cat["skills/a/scripts/run"]["path"] == "skills/a/scripts/run.py"
    assert cat["skills/b/scripts/run"]["path"] == "skills/b/scripts/run.py"
    assert "solo" in cat


def test_the_real_repo_builds_a_catalog(tmp_path):
    cat = cc.build_catalog(ROOT)
    assert cat["command_catalog"]["path"] == "lib/command_catalog.py"
    assert len(cat) > 100


# ── problems: unknown packs, declared-name clashes, pack imports ────────────

def test_problems_name_an_unknown_pack_and_a_declared_name_clash(tmp_path):
    root = _repo(tmp_path, {
        "lib/a.py": "# marvin: pack: galaxy\n",
        "lib/b.py": "# marvin: pack: core | name: same\n",
        "lib/c.py": "# marvin: pack: core | name: same\n",
    })
    probs = cc.problems(root)
    assert any("lib/a.py" in p and "galaxy" in p for p in probs)
    assert any("same" in p and "lib/b.py" in p and "lib/c.py" in p for p in probs)


def test_a_lower_pack_importing_a_higher_one_is_a_problem(tmp_path):
    root = _repo(tmp_path, {
        "lib/base.py": "# marvin: pack: core\nimport jobs\n",
        "lib/jobs.py": "# marvin: pack: career\n",
    })
    assert cc.pack_violations(root) == ["lib/base.py: core pack imports career pack module 'jobs'"]


def test_from_imports_count_too(tmp_path):
    root = _repo(tmp_path, {
        "lib/base.py": "# marvin: pack: core\nfrom jobs import x\n",
        "lib/jobs.py": "# marvin: pack: fleet\n",
    })
    assert cc.pack_violations(root) == ["lib/base.py: core pack imports fleet pack module 'jobs'"]


def test_same_pack_upward_and_undeclared_imports_are_fine(tmp_path):
    root = _repo(tmp_path, {
        "lib/a.py": "# marvin: pack: pipeline\nimport b, c, d\n",
        "lib/b.py": "# marvin: pack: pipeline\n",
        "lib/c.py": "# marvin: pack: core\n",
        "lib/d.py": "",  # undeclared: no pack, nothing to say yet
    })
    assert cc.pack_violations(root) == []


# ── guard: --help and stray arguments never reach the real work ─────────────

def test_guard_prints_usage_and_exits_0_on_help(capsys):
    for flag in ("-h", "--help"):
        with pytest.raises(SystemExit) as e:
            cc.guard([flag], "usage: thing")
        assert e.value.code == 0
        assert "usage: thing" in capsys.readouterr().out


def test_guard_exits_2_on_an_unknown_flag_anywhere(capsys):
    with pytest.raises(SystemExit) as e:
        cc.guard(["--ok", "--nope"], "usage: thing", flags=("--ok",))
    assert e.value.code == 2
    assert "--nope" in capsys.readouterr().err


def test_guard_exits_2_on_a_positional_argument_unless_allowed():
    with pytest.raises(SystemExit) as e:
        cc.guard(["extra"], "usage: thing")
    assert e.value.code == 2
    cc.guard(["extra"], "usage: thing", positional=True)  # returns: the script goes on


def test_guard_returns_for_no_arguments_and_known_flags():
    cc.guard([], "usage: thing")
    cc.guard(["--ok"], "usage: thing", flags=("--ok",))


# ── generate: static only, never runs the file ──────────────────────────────

def test_generate_reads_summary_and_arguments_without_running_the_file(tmp_path):
    marker = tmp_path / "ran"
    root = _repo(tmp_path, {"lib/tool.py": (
        '"""Tidy the outbox.\n\nMore words."""\nimport argparse\n'
        f'open({str(marker)!r}, "w").write("x")\n'
        'p = argparse.ArgumentParser()\np.add_argument("--dry-run", action="store_true")\np.add_argument("-v", "--verbose")\n')})
    fields = cc.generate(root / "lib/tool.py")
    assert fields == {"pack": "core", "summary": "Tidy the outbox.", "arguments": ["--dry-run", "-v", "--verbose"]}
    assert not marker.exists()


def test_generate_guesses_the_pack_from_the_path_and_flags_sudo(tmp_path):
    root = _repo(tmp_path, {"skills/s/scripts/x.py": "import subprocess\nsubprocess.run(['sudo', 'ls'])\n"})
    assert cc.generate(root / "skills/s/scripts/x.py") == {"pack": "pipeline", "requires-sudo": True}


def test_generate_line_round_trips_through_the_parser(tmp_path):
    root = _repo(tmp_path, {"lib/tool.py": '"""Tidy | the outbox."""\nimport argparse\nargparse.ArgumentParser().add_argument("--x")\n'})
    line = cc.declaration_line(cc.generate(root / "lib/tool.py"))
    (root / "lib/out.py").write_text(line + "\n")
    assert cc.parse_declaration(root / "lib/out.py") == {"pack": "core", "summary": "Tidy / the outbox.", "arguments": ["--x"]}


# ── the CLI ─────────────────────────────────────────────────────────────────

def test_no_arguments_lists_the_commands(tmp_path, capsys):
    root = _repo(tmp_path, {"lib/a.py": "# marvin: pack: core | summary: Does A\n"})
    assert cc.main(["--repo", str(root)]) == 0
    out = capsys.readouterr().out
    assert "a" in out and "core" in out and "lib/a.py" in out


def test_json_alone_prints_the_catalog(tmp_path, capsys):
    root = _repo(tmp_path, {"lib/a.py": "# marvin: pack: core\n"})
    assert cc.main(["--json", "--repo", str(root)]) == 0
    assert json.loads(capsys.readouterr().out)["a"]["pack"] == "core"


def test_main_with_an_empty_list_does_not_read_the_process_argv(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["pytest", "check", "--bogus"])
    monkeypatch.setattr(cc, "REPO", _repo(tmp_path, {"lib/a.py": ""}))
    assert cc.main([]) == 0
    assert "lib/a.py" in capsys.readouterr().out


def test_the_default_repo_is_this_checkout_whatever_the_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cc.REPO == ROOT
    assert "command_catalog" in cc.build_catalog(cc.REPO)


def test_check_reports_problems_with_exit_1(tmp_path, capsys):
    root = _repo(tmp_path, {"lib/a.py": "# marvin: pack: galaxy\n"})
    assert cc.main(["check", "--repo", str(root)]) == 1
    assert "galaxy" in capsys.readouterr().out


def test_check_passes_a_clean_repo(tmp_path, capsys):
    root = _repo(tmp_path, {"lib/a.py": "# marvin: pack: core\n", "lib/b.py": ""})
    assert cc.main(["check", "--repo", str(root)]) == 0


def test_help_and_unknown_commands(tmp_path, capsys):
    assert cc.main(["--help"]) == 0
    assert "marvin-commands" in capsys.readouterr().out
    assert cc.main(["frobnicate"]) == 2
    assert cc.main(["generate"]) == 2
    assert cc.main(["generate", str(tmp_path / "missing.py")]) == 2


def test_generate_prints_a_declaration_line(tmp_path, capsys):
    root = _repo(tmp_path, {"lib/a.py": '"""Does A."""\n'})
    assert cc.main(["generate", str(root / "lib/a.py")]) == 0
    assert capsys.readouterr().out.strip() == "# marvin: pack: core | summary: Does A."


def test_the_bin_wrapper_is_executable_and_runs_from_anywhere(tmp_path):
    wrapper = ROOT / "bin" / "marvin-commands"
    assert os.stat(wrapper).st_mode & stat.S_IXUSR
    r = subprocess.run([str(wrapper), "--json"], cwd=tmp_path, capture_output=True, text=True, timeout=60,
                       env={**os.environ, "MARVIN_PYTHON": sys.executable})
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["command_catalog"]["path"] == "lib/command_catalog.py"


def test_repo_before_the_command_keeps_the_command(tmp_path, capsys):
    root = _repo(tmp_path, {"lib/a.py": "# marvin: pack: core\n"})
    assert cc.main(["--repo", str(root), "check"]) == 0
    assert capsys.readouterr().out.strip() == "catalog is valid"


def test_check_says_valid_only_when_nothing_is_wrong(tmp_path, capsys):
    root = _repo(tmp_path, {"lib/a.py": "# marvin: pack: galaxy\n"})
    cc.main(["check", "--repo", str(root)])
    assert "catalog is valid" not in capsys.readouterr().out


def test_repo_without_a_folder_is_a_usage_error(capsys):
    assert cc.main(["--repo"]) == 2
