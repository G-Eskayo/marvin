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


# ── compute_chains ─────────────────────────────────────────────────────────

def test_compute_chains_groups_tickets_by_overlap():
    """Tickets sharing files are grouped and chained to their predecessor."""
    t1 = {"footprint": fp.Footprint({"lib/a.py"})}
    t2 = {"footprint": fp.Footprint({"lib/a.py"})}  # Overlaps t1
    t3 = {"footprint": fp.Footprint({"lib/b.py"})}  # No overlap

    tickets = {"o/r#1": t1, "o/r#2": t2, "o/r#3": t3}
    chains = fp.compute_chains(tickets, {}, [])

    assert any(dep == 2 and blocker == 1 for dep, blocker in chains["proposed"])
    assert not any(3 in edge for edge in chains["proposed"])  # #3 doesn't overlap


def test_compute_chains_handles_unknown_footprints_conservatively():
    """Unknown footprints are assumed to overlap with everything in the component."""
    t1 = {"footprint": fp.Footprint({"lib/a.py"})}
    t2 = {"footprint": fp.Footprint(unknown=True)}  # Unknown
    t3 = {"footprint": fp.Footprint({"lib/c.py"})}  # No overlap with t1

    tickets = {"o/r#1": t1, "o/r#2": t2, "o/r#3": t3}
    chains = fp.compute_chains(tickets, {}, [])

    # t2 (unknown) should be grouped with both t1 and t3
    proposed_edges = [(d, b) for d, b in chains["proposed"]]
    assert any(dep == 2 and blocker == 1 for dep, blocker in proposed_edges)
    assert any(dep == 3 for dep, blocker in proposed_edges)


def test_compute_chains_avoids_cycles():
    """Proposed edges don't create cycles with existing blockers."""
    # Scenario: 1←2←3 exists; we have a new overlapping ticket 4 that would chain.
    # If 4 is numbered between 1 and 2, the chain would be 2←1, then 4←3.
    # But if existing has 3←2, we can't propose 1←3 (would create 2←1←3, but 3←2 already).
    t1 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "o/r"}
    t2 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "o/r"}
    t3 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "o/r"}

    tickets = {"o/r#1": t1, "o/r#2": t2, "o/r#3": t3}
    # Existing: 2 blocked by 1, 3 blocked by 2 (chain 1→2→3)
    existing = {"o/r#2": {1}, "o/r#3": {2}}

    chains = fp.compute_chains(tickets, existing, [])
    proposed = chains["proposed"]

    # With existing 1→2→3, the nearest-predecessor chain should propose:
    # 2←1 (already exists, skip), 3←2 (already exists, skip)
    # So proposed should be empty
    assert proposed == []


def test_compute_chains_ignores_cross_repo_simple():
    """Different repos don't block each other even with identical paths."""
    t1 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "r1/e"}
    t2 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "r2/e"}

    tickets = {"r1/e#1": t1, "r2/e#2": t2}
    chains = fp.compute_chains(tickets, {}, [])

    # Same file path in different repos: should NOT propose a blocking edge
    assert not any(1 in edge or 2 in edge for edge in chains["proposed"])


def test_has_parent_ref_finds_parent_section():
    """_has_parent_ref detects parent references in the body."""
    body_with_parent = """## Task
x

## Parent
See #42

## Files
- lib/a.py
"""
    assert fp._has_parent_ref(body_with_parent, 42)
    assert not fp._has_parent_ref(body_with_parent, 43)


def test_has_parent_ref_ignores_missing_parent_section():
    assert not fp._has_parent_ref("## Files\n- lib/a.py", 42)


# ── the ticket template ─────────────────────────────────────────────────────

def test_the_to_issues_template_has_a_files_section():
    text = (AGENTS / "skills" / "to-issues" / "SKILL.md").read_text()
    template = text.split("<issue-template>", 1)[1].split("</issue-template>", 1)[0]
    assert "## Files" in template


def test_compute_chains_builds_nearest_predecessor_chain_not_star():
    """Nearest-predecessor chain (2←1, 3←2) not star (all←1)."""
    t1 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "o/r"}
    t2 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "o/r"}
    t3 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "o/r"}
    t4 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "o/r"}

    tickets = {"o/r#1": t1, "o/r#2": t2, "o/r#3": t3, "o/r#4": t4}
    chains = fp.compute_chains(tickets, {}, [])
    proposed = chains["proposed"]

    # Should propose: 2←1, 3←2, 4←3
    assert (2, 1) in proposed
    assert (3, 2) in proposed
    assert (4, 3) in proposed
    # Should NOT propose: 3←1, 4←1, 4←2 (those would be a star)
    assert (3, 1) not in proposed
    assert (4, 1) not in proposed
    assert (4, 2) not in proposed


def test_compute_chains_returns_json_serializable_existing():
    """Existing blockers in returned dict are lists, not sets."""
    t1 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "o/r"}
    t2 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "o/r"}

    tickets = {"o/r#1": t1, "o/r#2": t2}
    existing = {"o/r#2": {1}}

    chains = fp.compute_chains(tickets, existing, [])

    # Should be JSON-serializable (no sets)
    result_json = json.dumps(chains)
    assert result_json  # Doesn't raise TypeError
    parsed = json.loads(result_json)
    assert parsed["existing"]["o/r#2"] == [1]


def test_apply_blocker_replaces_none_template_text(monkeypatch):
    """_apply_blocker replaces 'None - can start immediately' with the first blocker."""
    body_before = """## Task
Test task

## Blocked by
None - can start immediately

## Acceptance criteria
- [ ] done
"""

    def mock_issue_body(repo, n):
        return body_before

    captured_new_body = []
    def mock_edit_body(repo, n, body):
        captured_new_body.append(body)

    monkeypatch.setattr(fp, "_issue_body", mock_issue_body)
    monkeypatch.setattr(fp, "_gh_issue_edit_body", mock_edit_body)

    fp._apply_blocker("o/r", 5, 3)

    new_body = captured_new_body[0]
    # Should replace "None - can start immediately" with "- #3"
    assert "- #3" in new_body
    assert "None - can start immediately" not in new_body


def test_compute_chains_ignores_cross_repo_with_unknown_footprints():
    """Cross-repo tickets with unknown footprints don't get forced into same component."""
    t1 = {"footprint": fp.Footprint(unknown=True), "repo": "r1/e"}
    t2 = {"footprint": fp.Footprint(unknown=True), "repo": "r2/e"}

    tickets = {"r1/e#1": t1, "r2/e#2": t2}
    chains = fp.compute_chains(tickets, {}, [])

    # Different repos, so should not propose blocking even with unknown footprints
    assert not any(1 in edge or 2 in edge for edge in chains["proposed"])


def test_compute_chains_draft_mode_json_serializable():
    """compute_chains output is JSON serializable for draft mode (no sets)."""
    t1 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "o/r"}
    t2 = {"footprint": fp.Footprint({"lib/a.py"}), "repo": "o/r"}

    tickets = {"o/r#1": t1, "o/r#2": t2}
    existing = {}

    chains = fp.compute_chains(tickets, existing, [])

    # Should be JSON-serializable
    result_json = json.dumps(chains)
    parsed = json.loads(result_json)
    assert "proposed" in parsed
    assert "existing" in parsed
    # existing should be empty dict (no sets)
    assert parsed["existing"] == {}
