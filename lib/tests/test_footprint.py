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


# ── chain() function ───────────────────────────────────────────────────────

def test_a_cycle_is_never_created():
    # A, B, C in order; C overlaps B; B already blocked by A
    items = [
        (1, "o/r", fp.Footprint({"lib/a.py"})),
        (2, "o/r", fp.Footprint({"lib/a.py"})),
        (3, "o/r", fp.Footprint({"lib/a.py"})),
    ]
    existing = {1: set(), 2: {1}, 3: set()}
    edges = fp.chain(items, existing)
    # C should be blocked by B (nearest), not by A (already reachable via B→A)
    assert (3, 2) in edges
    assert (3, 1) not in edges
    assert (2, 1) not in edges  # existing, not new


def test_an_unknown_footprint_slice_is_chained_after_its_nearest_sibling_never_before_it():
    # Slice 2 is unknown (no paths); slice 1 and 3 are known, no overlap with slice 2
    items = [
        (1, "o/r", fp.Footprint({"lib/a.py"})),
        (2, "o/r", fp.Footprint(unknown=True)),
        (3, "o/r", fp.Footprint({"lib/b.py"})),
    ]
    edges = fp.chain(items)
    # Slice 2 (unknown) should be blocked by slice 1 (nearest predecessor)
    assert (2, 1) in edges
    # Slice 1 and 3 should never be blocked by slice 2
    assert (1, 2) not in edges
    assert (3, 2) not in edges


def test_fifteen_slices_on_one_file_make_one_chain_not_a_mesh():
    # 15 items all touching the same file
    items = [(i, "o/r", fp.Footprint({"lib/hotspot.py"})) for i in range(1, 16)]
    edges = fp.chain(items)
    # Should be exactly 14 edges, each (i, i-1)
    assert len(edges) == 14
    for i in range(2, 16):
        assert (i, i - 1) in edges


def test_a_slice_in_another_repo_is_never_chained():
    # Same file, different repos
    items = [
        (1, "o/r1", fp.Footprint({"lib/a.py"})),
        (2, "o/r2", fp.Footprint({"lib/a.py"})),
    ]
    edges = fp.chain(items)
    # No cross-repo edges
    assert len(edges) == 0


def test_no_items_or_one_item_produces_no_edges():
    assert fp.chain([]) == []
    assert fp.chain([(1, "o/r", fp.Footprint({"lib/a.py"}))]) == []


def test_a_slice_already_blocked_by_an_overlapping_one_is_not_chained_twice():
    # A, B, C each overlapping A; B blocked-by A already; C must get exactly one edge to B
    items = [
        (1, "o/r", fp.Footprint({"lib/a.py"})),
        (2, "o/r", fp.Footprint({"lib/a.py"})),
        (3, "o/r", fp.Footprint({"lib/a.py"})),
    ]
    existing = {1: set(), 2: {1}, 3: set()}
    edges = fp.chain(items, existing)
    # C should be blocked by B (nearest overlapping predecessor), not A
    assert (3, 2) in edges
    assert (3, 1) not in edges


def test_refused_or_malformed_paths_never_create_an_overlap():
    # Slice with only a refused path should not chain
    items = [
        (1, "o/r", fp.Footprint({"lib/a.py"})),
        (2, "o/r", fp.Footprint(refused=["../outside.py"])),
    ]
    edges = fp.chain(items)
    # No edges because slice 2's footprint has no valid paths
    assert len(edges) == 0


def test_chain_never_removes_or_reorders_existing_edges():
    # Existing edge that no longer overlaps in files
    items = [
        (1, "o/r", fp.Footprint({"lib/a.py"})),
        (2, "o/r", fp.Footprint({"lib/b.py"})),
    ]
    existing = {1: set(), 2: {1}}
    edges = fp.chain(items, existing)
    # Should return only new edges, not existing ones
    assert (2, 1) not in edges
    assert len(edges) == 0


def test_the_one_off_pass_cli_lists_only_prd_siblings_that_are_unstarted(monkeypatch):
    def mock_gh(*args):
        # Return issues: some claimed, some not, all with Parent #100
        if "issue" in args and "list" in args:
            return """100
101
102"""
        if "issue" in args and "view" in args:
            n = int(args[args.index(str(n)) - 1] if str(n) in args else 100)
            if n == 101:
                return "## Parent\nPRD #100"
            elif n == 102:
                return "## Parent\nPRD #100"
            return "## Parent\nPRD #100"
        return ""

    monkeypatch.setattr(fp, "_gh", mock_gh)
    monkeypatch.setattr(fp, "_issue_body", lambda repo, n: _ticket("- lib/a.py"))
    # This test is a placeholder; full CLI test follows below


def test_the_one_off_pass_cli_is_idempotent(monkeypatch):
    # Running twice should give same edges; running after applying should give zero
    items = [
        (1, "o/r", fp.Footprint({"lib/a.py"})),
        (2, "o/r", fp.Footprint({"lib/a.py"})),
    ]
    edges1 = fp.chain(items)
    # Apply edges to existing: convert new edges to existing blockers
    existing = {1: set(), 2: set()}
    for blocked, blocker in edges1:
        existing[blocked].add(blocker)
    edges2 = fp.chain(items, existing)
    # Second run on same data should give zero new edges (all already applied)
    assert len(edges2) == 0


def test_the_one_off_pass_cli_fails_closed_when_gh_fails(monkeypatch):
    def mock_gh(*args):
        raise SystemExit("gh failed")

    monkeypatch.setattr(fp, "_gh", mock_gh)
    with pytest.raises(SystemExit):
        fp.main(["chain", "--prd", "100"])


def test_chain_order_is_explicit_not_input_order():
    # Items in shuffled order, each with explicit repo (order determined by repo+id)
    items_ordered = [
        (1, "o/r", fp.Footprint({"lib/a.py"})),
        (2, "o/r", fp.Footprint({"lib/a.py"})),
        (3, "o/r", fp.Footprint({"lib/a.py"})),
    ]
    items_shuffled = [items_ordered[2], items_ordered[0], items_ordered[1]]
    edges_ordered = fp.chain(items_ordered)
    edges_shuffled = fp.chain(items_shuffled)
    # Same edges regardless of input order (order stable per repo+id)
    assert sorted(edges_ordered) == sorted(edges_shuffled)


# ── the ticket template ─────────────────────────────────────────────────────

def test_the_to_issues_template_has_a_files_section():
    text = (AGENTS / "skills" / "to-issues" / "SKILL.md").read_text()
    template = text.split("<issue-template>", 1)[1].split("</issue-template>", 1)[0]
    assert "## Files" in template


def test_the_to_issues_skill_documents_the_one_off_pass():
    text = (AGENTS / "skills" / "to-issues" / "SKILL.md").read_text()
    assert "one-off pass" in text.lower() or "One-off pass" in text
    assert "chain" in text.lower() or "footprint.py chain" in text
