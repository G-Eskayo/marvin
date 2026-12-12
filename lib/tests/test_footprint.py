"""Footprint (marvin#1677): which files a ticket expects to change, which files a PR changes, and whether two overlap.
    ~/.agents/venv/bin/python -m pytest lib/tests/test_footprint.py -v
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import footprint as fp

AGENTS = Path(__file__).resolve().parents[2]
IGNORE = json.loads((AGENTS / "config" / "footprint-ignore.json").read_text())


def _ticket(files_section: str | None, extra: str = "") -> str:
    body = "## Task and purpose\n- **Task:** x\n\n## What to build\nstuff in `lib/other.py`\n"
    if files_section is not None:
        body += f"\n## Files\n{files_section}\n"
    return body + "\n## Acceptance criteria\n- [ ] y\n" + extra


# ── the shared ignore list ──────────────────────────────────────────────────

@pytest.mark.parametrize("path", IGNORE["examples"]["ignored"])
def test_the_shared_list_ignores_regenerated_and_stamped_files(path):
    assert fp.is_ignored(path)


@pytest.mark.parametrize("path", IGNORE["examples"]["kept"])
def test_the_shared_list_keeps_real_files(path):
    assert not fp.is_ignored(path)


# ── a ticket's expected files ───────────────────────────────────────────────

def test_a_files_section_gives_the_paths_and_globs():
    f = fp.ticket_footprint(_ticket("- lib/footprint.py (new)\n- `lib/tests/test_footprint.py`\n- config/wezterm/ (new modules)\n- dashboard/test/*.test.js"))
    assert f.paths == {"lib/footprint.py", "lib/tests/test_footprint.py", "config/wezterm/", "dashboard/test/*.test.js"}
    assert not f.unknown


def test_only_the_files_section_counts_not_paths_mentioned_elsewhere():
    assert "lib/other.py" not in fp.ticket_footprint(_ticket("- lib/a.py")).paths


@pytest.mark.parametrize("section", [None, "", "the scan and the workshop feed", "TBD"])
def test_no_section_an_empty_one_or_prose_is_unknown_not_empty(section):
    f = fp.ticket_footprint(_ticket(section))
    assert f.unknown and f.paths == set()


@pytest.mark.parametrize("glob", ["**", "*", "**/*", "/"])
def test_a_glob_matching_everything_is_flagged_unknown_never_overlapping_silently(glob):
    f = fp.ticket_footprint(_ticket(f"- lib/a.py\n- {glob}"))
    assert f.unknown and "lib/a.py" in f.paths and glob not in f.paths
    assert fp.overlap(f, fp.Footprint({"dashboard/x.js"})) == []


@pytest.mark.parametrize("bad", ["/etc/passwd", "../outside.py", "lib/../../etc/x", "~/secret"])
def test_absolute_or_escaping_paths_are_refused(bad):
    f = fp.ticket_footprint(_ticket(f"- lib/a.py\n- {bad}"))
    assert f.paths == {"lib/a.py"} and bad in f.refused


def test_a_backticked_path_with_spaces_is_kept_whole():
    assert "docs/My Notes/a.md" in fp.ticket_footprint(_ticket("- `docs/My Notes/a.md`")).paths


def test_lead_dot_slash_and_line_numbers_are_normalised():
    assert fp.ticket_footprint(_ticket("- ./lib/a.py:12-40")).paths == {"lib/a.py"}


def test_a_design_doc_adds_the_files_it_names():
    doc = "Reuses `lib/wezterm_cli.py:199-211` and `marvin_session._live_chats()`; edits `lib/marvin_session.py`."
    f = fp.ticket_footprint(_ticket("- lib/a.py"), design_doc=doc)
    assert f.paths == {"lib/a.py", "lib/wezterm_cli.py", "lib/marvin_session.py"}


def test_a_design_doc_fills_in_a_ticket_with_no_files_section():
    f = fp.ticket_footprint(_ticket(None), design_doc="Changes `lib/b.py`.")
    assert f.paths == {"lib/b.py"} and not f.unknown


def test_the_files_section_ends_at_the_next_heading():
    body = "## Files\n- lib/a.py\n## Docs\n- lib/not_this.py\n"
    assert fp.ticket_footprint(body).paths == {"lib/a.py"}


# ── a PR's actual files ─────────────────────────────────────────────────────

def test_a_pr_footprint_from_cached_pr_data():
    pr = {"files": [{"path": "lib/a.py"}, {"path": "lib/b.py"}]}
    assert fp.pr_footprint(pr).paths == {"lib/a.py", "lib/b.py"}


def test_a_pr_with_no_cached_files_and_no_clone_is_unknown():
    f = fp.pr_footprint({"number": 3})
    assert f.unknown


def test_a_huge_pr_is_handled():
    f = fp.pr_footprint({"files": [{"path": f"lib/m{i}.py"} for i in range(500)]})
    assert len(f.paths) == 500


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q", "-b", "main"); git(r, "config", "user.email", "t@t"); git(r, "config", "user.name", "t")
    (r / "old.py").write_text("x\n"); (r / "keep.py").write_text("k\n"); (r / "gone.py").write_text("g\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "base")
    git(r, "checkout", "-qb", "pr")
    git(r, "mv", "old.py", "new.py"); git(r, "rm", "-q", "gone.py"); (r / "keep.py").write_text("k2\n")
    git(r, "commit", "-qam", "pr")
    git(r, "checkout", "-q", "main"); (r / "main_only.py").write_text("m\n"); git(r, "add", "-A"); git(r, "commit", "-qm", "main moves")
    return r


def test_a_pr_footprint_from_git_counts_both_sides_of_a_rename_and_deletions(repo):
    f = fp.git_footprint(repo, "main", "pr")
    assert f.paths == {"old.py", "new.py", "gone.py", "keep.py"}  # never main_only.py: only the PR's own changes


def test_cache_and_git_agree(repo):
    names = sorted(fp.git_footprint(repo, "main", "pr").paths)
    assert fp.pr_footprint({"files": [{"path": n} for n in names]}).paths == fp.git_footprint(repo, "main", "pr").paths


def test_git_failing_is_unknown_not_empty(tmp_path):
    assert fp.git_footprint(tmp_path, "main", "nope").unknown


# ── overlap ─────────────────────────────────────────────────────────────────

def test_overlap_is_the_shared_paths():
    assert fp.overlap(fp.Footprint({"lib/a.py", "lib/b.py"}), fp.Footprint({"lib/b.py", "lib/c.py"})) == ["lib/b.py"]


def test_a_lockfile_or_version_stamp_alone_is_no_overlap():
    a = fp.Footprint({"package-lock.json", "VERSION", "lib/a.py"})
    b = fp.Footprint({"package-lock.json", "VERSION", "lib/b.py"})
    assert fp.overlap(a, b) == []


def test_the_projects_own_generated_paths_are_left_out_too():
    a, b = fp.Footprint({"out/gen.txt"}), fp.Footprint({"out/gen.txt"})
    assert fp.overlap(a, b, rules=[{"path": "out"}]) == []


def test_a_folder_overlaps_the_files_under_it():
    assert fp.overlap(fp.Footprint({"config/wezterm/"}), fp.Footprint({"config/wezterm/marvin.lua"})) == ["config/wezterm/marvin.lua"]


def test_a_glob_overlaps_what_it_matches_and_not_what_it_doesnt():
    g = fp.Footprint({"dashboard/test/*.test.js"})
    assert fp.overlap(g, fp.Footprint({"dashboard/test/ci_status.test.js"})) == ["dashboard/test/ci_status.test.js"]
    assert fp.overlap(g, fp.Footprint({"dashboard/src/x.jsx"})) == []


def test_two_globs_overlap_when_one_could_match_the_others_files():
    assert fp.overlap(fp.Footprint({"lib/*.py"}), fp.Footprint({"lib/tests/*.py"})) != []
    assert fp.overlap(fp.Footprint({"lib/*.py"}), fp.Footprint({"dashboard/*.js"})) == []


def test_overlap_is_symmetric():
    a, b = fp.Footprint({"config/wezterm/", "lib/x.py"}), fp.Footprint({"config/wezterm/a.lua", "lib/x.py"})
    assert fp.overlap(a, b) == fp.overlap(b, a)


# ── CLI ─────────────────────────────────────────────────────────────────────

def test_the_cli_prints_json_for_overlap(capsys, monkeypatch):
    monkeypatch.setattr(fp, "_issue_body", lambda repo, n: _ticket("- lib/a.py\n- lib/b.py"))
    monkeypatch.setattr(fp, "_pr_files", lambda repo, n: ["lib/b.py", "package-lock.json"])
    fp.main(["overlap", "ticket:5", "pr:9", "--repo", "o/r"])
    out = json.loads(capsys.readouterr().out)
    assert out["overlap"] == ["lib/b.py"] and out["a"]["unknown"] is False


def test_the_cli_prints_json_for_one_ticket(capsys, monkeypatch):
    monkeypatch.setattr(fp, "_issue_body", lambda repo, n: _ticket(None))
    fp.main(["ticket", "5", "--repo", "o/r"])
    out = json.loads(capsys.readouterr().out)
    assert out == {"paths": [], "unknown": True, "refused": []}


def test_the_cli_refuses_a_bad_ref(capsys):
    with pytest.raises(SystemExit):
        fp.main(["overlap", "ticket:x", "pr:9"])


# ── the ticket template ─────────────────────────────────────────────────────

def test_the_to_issues_template_has_a_files_section():
    text = (AGENTS / "skills" / "to-issues" / "SKILL.md").read_text()
    template = text.split("<issue-template>", 1)[1].split("</issue-template>", 1)[0]
    assert "## Files" in template


# ── chain_plan: merging overlapping same-repo items ──────────────────────────

def test_chain_plan_returns_no_edges_for_a_single_item():
    items = [(1, "o/r", fp.Footprint({"lib/a.py"}))]
    edges = fp.chain_plan(items)
    assert edges == []


def test_chain_plan_merges_overlapping_same_repo_items():
    items = [
        (1, "o/r", fp.Footprint({"lib/a.py"})),
        (2, "o/r", fp.Footprint({"lib/a.py", "lib/b.py"})),
    ]
    edges = fp.chain_plan(items)
    assert len(edges) == 1
    assert edges[0]["id"] == 2
    assert edges[0]["blocked_by"] == 1
    assert "lib/a.py" in edges[0]["shared_paths"]


def test_chain_plan_does_not_merge_different_repos():
    items = [
        (1, "o/r1", fp.Footprint({"lib/a.py"})),
        (2, "o/r2", fp.Footprint({"lib/a.py"})),
    ]
    edges = fp.chain_plan(items)
    assert edges == []


def test_chain_plan_chains_three_overlapping_items():
    items = [
        (1, "o/r", fp.Footprint({"lib/a.py"})),
        (2, "o/r", fp.Footprint({"lib/a.py", "lib/b.py"})),
        (3, "o/r", fp.Footprint({"lib/b.py", "lib/c.py"})),
    ]
    edges = fp.chain_plan(items)
    assert len(edges) == 2
    assert edges[0]["id"] == 2
    assert edges[0]["blocked_by"] == 1
    assert edges[1]["id"] == 3
    assert edges[1]["blocked_by"] == 2


def test_chain_plan_ignores_already_connected_edges():
    items = [
        (1, "o/r", fp.Footprint({"lib/a.py"})),
        (2, "o/r", fp.Footprint({"lib/a.py"})),
    ]
    existing_edges = {(1, 2)}
    edges = fp.chain_plan(items, existing_edges=existing_edges)
    assert edges == []


def test_chain_plan_respects_per_cluster_tail_pointer():
    items = [
        (1, "o/r", fp.Footprint({"lib/a.py"})),
        (2, "o/r", fp.Footprint({"lib/a.py"})),
        (3, "o/r", fp.Footprint({"lib/a.py"})),
    ]
    edges = fp.chain_plan(items)
    # Should form a chain: 1 -> 2 -> 3, not all pointing to 1
    assert edges[0]["id"] == 2
    assert edges[0]["blocked_by"] == 1
    assert edges[1]["id"] == 3
    assert edges[1]["blocked_by"] == 2


def test_chain_plan_handles_unknown_footprints():
    items = [
        (1, "o/r", fp.Footprint(unknown=True)),
        (2, "o/r", fp.Footprint({"lib/a.py"})),
    ]
    edges = fp.chain_plan(items)
    # Items with unknown footprints merge with everything
    assert len(edges) == 1


def test_chain_plan_respects_generated_paths_rules():
    items = [
        (1, "o/r", fp.Footprint({"out/gen.txt"})),
        (2, "o/r", fp.Footprint({"out/gen.txt"})),
    ]
    rules = [{"path": "out"}]
    edges = fp.chain_plan(items, rules=rules)
    # Generated paths are ignored, so no overlap
    assert edges == []


# ── _insert_blocked_by: editing issue body ──────────────────────────────────

def test_insert_blocked_by_creates_section_when_missing():
    body = "## Task\n\nSome task.\n"
    result = fp._insert_blocked_by(body, "5", "shared: lib/a.py")
    assert "## Blocked by" in result
    assert "#5" in result
    assert "shared: lib/a.py" in result


def test_insert_blocked_by_appends_to_existing_section():
    body = "## Task\n\nSome task.\n\n## Blocked by\n\n- #3 (reason 1)\n"
    result = fp._insert_blocked_by(body, "5", "shared: lib/a.py")
    assert "#3" in result
    assert "#5" in result
    assert "shared: lib/a.py" in result


def test_insert_blocked_by_replaces_none_placeholder():
    body = "## Task\n\nSome task.\n\n## Blocked by\n\nNone - can start immediately\n"
    result = fp._insert_blocked_by(body, "5", "shared: lib/a.py")
    assert "#5" in result
    assert "None - can start" not in result


def test_insert_blocked_by_does_not_duplicate_existing_ref():
    body = "## Blocked by\n\n- #5\n"
    result = fp._insert_blocked_by(body, "5", "shared: lib/a.py")
    # Should not add #5 twice
    count = result.count("#5")
    assert count == 1


# ── plan stdin mode ─────────────────────────────────────────────────────────

def test_plan_stdin_reads_json_array(capsys, monkeypatch):
    monkeypatch.setattr(fp, "_paths_from_lines", lambda text: ({"lib/a.py"}, [], False))
    input_data = json.dumps([
        {"id": 1, "repo": "o/r", "files_section": "- lib/a.py\n- lib/b.py"},
        {"id": 2, "repo": "o/r", "files_section": "- lib/b.py\n- lib/c.py"},
    ])
    fp.main(["plan", "stdin", "--repo", "o/r"], input_lines=input_data.splitlines())
    out = json.loads(capsys.readouterr().out)
    assert "edges" in out
    assert len(out["edges"]) >= 1


def test_plan_prd_lists_siblings(capsys, monkeypatch):
    siblings_data = [
        {"number": 11, "title": "Child 1", "body": "## Blocked by\n\nNone"},
        {"number": 12, "title": "Child 2", "body": "## Blocked by\n\n- #11"},
    ]
    monkeypatch.setattr(fp, "_prd_siblings", lambda repo, n: siblings_data)
    monkeypatch.setattr(fp, "_issue_body", lambda repo, n: f"## Files\n\n- lib/file{n}.py")
    fp.main(["plan", "--prd", "1676", "--repo", "o/r"])
    out = json.loads(capsys.readouterr().out)
    assert "prd_number" in out
    assert out["prd_number"] == 1676
    assert "edges" in out


def test_plan_prd_apply_edits_issues(capsys, monkeypatch):
    siblings_data = [
        {"number": 11, "title": "Child 1", "body": "## Blocked by\n\nNone"},
    ]
    monkeypatch.setattr(fp, "_prd_siblings", lambda repo, n: siblings_data)
    monkeypatch.setattr(fp, "_issue_body", lambda repo, n: f"## Files\n\n- lib/file{n}.py")
    monkeypatch.setattr(fp, "_issue_edit", lambda repo, n, body: None)
    fp.main(["plan", "--prd", "1676", "--apply", "--repo", "o/r"])
    # Should complete without error when --apply is used
