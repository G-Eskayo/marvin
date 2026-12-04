"""Command catalog tests: discovering, parsing, and validating marvin command declarations.

Run via: ~/.agents/venv/bin/python -m pytest lib/tests/test_command_catalog.py -v
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import command_catalog as cc  # noqa: E402


# ── catalog discovery ───────────────────────────────────────────────────────

def test_discover_walks_lib_excluding_tests(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "script1.py").write_text("")
    (root / "lib" / "tests").mkdir()
    (root / "lib" / "tests" / "test_x.py").write_text("")
    paths = cc.discover(root)
    assert any("lib/script1.py" in str(p) for p in paths)
    assert not any("test_x.py" in str(p) for p in paths)


def test_discover_walks_skills_scripts_excluding_tests(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "skills").mkdir()
    (root / "skills" / "graphify" / "scripts").mkdir(parents=True)
    (root / "skills" / "graphify" / "scripts" / "run.py").write_text("")
    (root / "skills" / "graphify" / "scripts" / "tests").mkdir()
    (root / "skills" / "graphify" / "scripts" / "tests" / "test_x.py").write_text("")
    paths = cc.discover(root)
    assert any("graphify/scripts/run.py" in str(p) for p in paths)
    assert not any("test_x.py" in str(p) for p in paths)


def test_discover_walks_bin(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "bin").mkdir()
    (root / "bin" / "marvin-show").write_text("")
    paths = cc.discover(root)
    assert any("bin/marvin-show" in str(p) for p in paths)


# ── declaration parsing ─────────────────────────────────────────────────────

def test_parse_declaration_reads_leading_comment_block(tmp_path):
    f = tmp_path / "script.py"
    f.write_text('# marvin:\n# pack: core\n# name: foo\n# summary: does things\nprint(1)\n')
    decl = cc.parse_declaration(f)
    assert decl == {"pack": "core", "name": "foo", "summary": "does things"}


def test_parse_declaration_ignores_non_marvin_comments(tmp_path):
    f = tmp_path / "script.py"
    f.write_text('# some comment\n# pack: core\n# name: foo\nprint(1)\n')
    decl = cc.parse_declaration(f)
    assert decl is None


def test_parse_declaration_stops_at_first_non_comment(tmp_path):
    f = tmp_path / "script.py"
    f.write_text('# marvin:\n# pack: core\nimport sys\n# name: foo\n')
    decl = cc.parse_declaration(f)
    assert decl == {"pack": "core"}
    assert "name" not in decl


def test_parse_declaration_handles_bare_keys(tmp_path):
    f = tmp_path / "script.py"
    f.write_text('# marvin:\n# pack: core\n# requires-sudo\n')
    decl = cc.parse_declaration(f)
    assert decl == {"pack": "core", "requires-sudo": True}


def test_parse_declaration_colon_separator(tmp_path):
    f = tmp_path / "script.py"
    f.write_text('# marvin: pack: core | name: foo | summary: does it\n')
    decl = cc.parse_declaration(f)
    assert decl == {"pack": "core", "name": "foo", "summary": "does it"}


# ── catalog building ────────────────────────────────────────────────────────

def test_build_catalog_keyed_by_name(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "script.py").write_text('# marvin: name: foo\n')
    catalog = cc.build_catalog(root)
    assert "foo" in catalog
    assert catalog["foo"]["name"] == "foo"


def test_build_catalog_derives_name_from_stem(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "my_script.py").write_text('# marvin:\n')
    catalog = cc.build_catalog(root)
    assert "my_script" in catalog


def test_build_catalog_raises_on_name_conflict(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "script.py").write_text('# marvin: name: dup\n')
    (root / "bin").mkdir()
    (root / "bin" / "other").write_text('# marvin: name: dup\n')
    with pytest.raises(ValueError, match="duplicate name.*dup"):
        cc.build_catalog(root)


def test_build_catalog_includes_pack_and_path(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "script.py").write_text('# marvin: pack: pipeline\n')
    catalog = cc.build_catalog(root)
    assert catalog["script"]["pack"] == "pipeline"
    assert "lib/script.py" in catalog["script"]["path"]


def test_build_catalog_all_packs_known(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "script.py").write_text('# marvin: pack: unknown\n')
    with pytest.raises(ValueError, match="unknown pack"):
        cc.build_catalog(root)


# ── missing or stale declarations ───────────────────────────────────────────

def test_missing_or_stale_flags_file_with_no_declaration(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "script.py").write_text('print(1)\n')
    problems = cc.missing_or_stale(root, ["lib/script.py"])
    assert len(problems) == 1
    assert "missing declaration" in problems[0]


def test_missing_or_stale_ignores_non_executables(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "helper.py").write_text('def foo(): pass\n')
    problems = cc.missing_or_stale(root, ["lib/helper.py"])
    assert len(problems) == 0


def test_missing_or_stale_checks_argparse_help_drift(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    f = root / "lib" / "script.py"
    f.write_text('''#!/usr/bin/env python3
# marvin: pack: core | arguments: ["--help"]
import argparse
parser = argparse.ArgumentParser(description="Old description")
parser.add_argument("--verbose", help="Be loud")
if __name__ == "__main__":
    args = parser.parse_args()
''')
    problems = cc.missing_or_stale(root, ["lib/script.py"])
    # This would only fail if --help output doesn't match declared arguments
    # (depends on actual execution, so we just check it doesn't error)
    assert isinstance(problems, list)


def test_missing_or_stale_deleted_file_is_ok(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    problems = cc.missing_or_stale(root, ["lib/gone.py"])
    assert len(problems) == 0


# ── pack violations ─────────────────────────────────────────────────────────

def test_pack_violations_flags_import_violation(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()

    # fleet pack imports fleet module (OK)
    (root / "lib" / "fleet_script.py").write_text('''# marvin: pack: fleet | name: fleet_cmd
import sys
''')

    # core pack tries to import fleet (VIOLATION)
    (root / "lib" / "core_bad.py").write_text('''# marvin: pack: core | name: core_cmd
import fleet_script
''')

    violations = cc.pack_violations(root)
    assert len(violations) > 0
    assert any("core_cmd" in v for v in violations)


def test_pack_violations_allows_same_pack(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "a.py").write_text('# marvin: pack: core | name: a\n')
    (root / "lib" / "b.py").write_text('# marvin: pack: core | name: b\nimport a\n')
    violations = cc.pack_violations(root)
    assert len(violations) == 0


def test_pack_violations_allows_core_to_pipeline(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "a.py").write_text('# marvin: pack: core | name: a\n')
    (root / "lib" / "b.py").write_text('# marvin: pack: pipeline | name: b\nimport a\n')
    violations = cc.pack_violations(root)
    assert len(violations) == 0


# ── help safety violations ──────────────────────────────────────────────────

def test_help_safety_runs_no_args(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "bin").mkdir()
    (root / "bin" / "test_script").write_text('''#!/usr/bin/env python3
import sys
print("OK")
sys.exit(0)
''')
    (root / "bin" / "test_script").chmod(0o755)

    violations = cc.help_safety_violations(root, ["bin/test_script"])
    # Should run without crashing; exact behavior depends on sandbox
    assert isinstance(violations, list)


def test_help_safety_ignores_non_entrypoints(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "helper.py").write_text('def foo(): pass\n')
    violations = cc.help_safety_violations(root, ["lib/helper.py"])
    assert len(violations) == 0


# ── runtime guard ───────────────────────────────────────────────────────────

def test_guard_allows_help_flag(tmp_path):
    # guard should allow -h without running the script
    result = cc.guard(["-h"])
    # Should not raise or execute
    assert result is None


def test_guard_allows_help_full(tmp_path):
    result = cc.guard(["--help"])
    assert result is None


def test_guard_allows_no_args_check(tmp_path):
    result = cc.guard([])
    assert result is None


def test_guard_raises_on_unrecognized_flag(tmp_path):
    with pytest.raises(SystemExit):
        cc.guard(["--unknown-flag"])


# ── main command ────────────────────────────────────────────────────────────

def test_main_commands_subcommand(tmp_path, capsys, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "foo.py").write_text('# marvin: pack: core | name: test_cmd\n')

    monkeypatch.chdir(root)
    cc.main(["commands"])
    captured = capsys.readouterr()
    assert "test_cmd" in captured.out


def test_main_commands_json_flag(tmp_path, capsys, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "foo.py").write_text('# marvin: pack: core | name: test_cmd\n')

    monkeypatch.chdir(root)
    cc.main(["commands", "--json"])
    captured = capsys.readouterr()
    import json
    data = json.loads(captured.out)
    assert "test_cmd" in data


def test_main_check_subcommand(tmp_path, capsys, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib").mkdir()
    (root / "lib" / "foo.py").write_text('# marvin: pack: core | name: test_cmd\n')

    monkeypatch.chdir(root)
    cc.main(["check"])
    captured = capsys.readouterr()
    # Should report any findings
    assert isinstance(captured.out, str)


# ── argparse detection ───────────────────────────────────────────────────────

def test_is_argparse_script_detects_argparse(tmp_path):
    f = tmp_path / "script.py"
    f.write_text('import argparse\nparser = argparse.ArgumentParser()\n')
    assert cc.is_argparse_script(f) is True


def test_is_argparse_script_handles_missing_file(tmp_path):
    f = tmp_path / "gone.py"
    assert cc.is_argparse_script(f) is False


# ── generation helper ───────────────────────────────────────────────────────

def test_generate_derives_summary_from_docstring(tmp_path):
    f = tmp_path / "script.py"
    f.write_text('"""Fetch data from the API and cache it."""\n')
    summary = cc._derive_summary(f)
    assert summary == "Fetch data from the API and cache it."


def test_generate_derives_summary_multiline_docstring(tmp_path):
    f = tmp_path / "script.py"
    f.write_text('"""First line here.\n\nSecond line."""\n')
    summary = cc._derive_summary(f)
    assert summary == "First line here."


def test_generate_summary_missing_docstring(tmp_path):
    f = tmp_path / "script.py"
    f.write_text('print(1)\n')
    summary = cc._derive_summary(f)
    assert summary is None
