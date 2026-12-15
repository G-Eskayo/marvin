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


def test_the_cli_plan_reads_json_and_computes_chains(capsys, monkeypatch):
    """Test plan subcommand: reads JSON slices, computes edges via chain_edges."""
    import io
    plan_input = [
        {"files": "- lib/a.py", "repo": "o/r"},
        {"files": "- lib/a.py", "repo": "o/r"},
        {"files": "- lib/b.py", "repo": "o/r"},
    ]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(plan_input)))
    fp.main(["plan", "--repo", "o/r"])
    out = json.loads(capsys.readouterr().out)
    # Slices 0 and 1 overlap, so 1 is blocked by 0
    assert {"blocked": 1, "blocker": 0, "shared": ["lib/a.py"]} in out["edges"]
    # Slice 2 doesn't overlap with anything
    assert len(out["edges"]) == 1
    # All slices have footprints
    assert len(out["slices"]) == 3


# ── the ticket template ─────────────────────────────────────────────────────

def test_the_to_issues_template_has_a_files_section():
    text = (AGENTS / "skills" / "to-issues" / "SKILL.md").read_text()
    template = text.split("<issue-template>", 1)[1].split("</issue-template>", 1)[0]
    assert "## Files" in template


def test_the_to_issues_skill_mentions_footprint_plan_check():
    text = (AGENTS / "skills" / "to-issues" / "SKILL.md").read_text()
    # Step 4 (or around step 3-4 area) should mention running the footprint plan check
    assert "footprint.py plan" in text or "footprint plan" in text.lower()


# ── chain_edges (connected components for planning) ──────────────────────────

def test_chain_edges_returns_blocked_by_blocker_pairs_in_plan_order():
    """A overlaps B → (B, A)."""
    a = fp.Footprint({"lib/a.py"})
    b = fp.Footprint({"lib/a.py"})
    edges = fp.chain_edges([a, b])
    assert edges == [(1, 0)]


def test_chain_edges_no_overlap_no_edges():
    """A and B don't overlap → no edges."""
    a = fp.Footprint({"lib/a.py"})
    b = fp.Footprint({"lib/b.py"})
    edges = fp.chain_edges([a, b])
    assert edges == []


def test_chain_edges_respects_the_ignore_list():
    """A and B both touch package-lock.json but nothing else → no edges."""
    a = fp.Footprint({"package-lock.json"})
    b = fp.Footprint({"package-lock.json"})
    edges = fp.chain_edges([a, b])
    assert edges == []


def test_chain_edges_15_slices_all_on_one_file_make_14_edges_linear():
    """15 slices, all touching a single file → one linear chain (14 edges), not 105."""
    slices = [fp.Footprint({f"lib/x.py"}) for _ in range(15)]
    edges = fp.chain_edges(slices)
    assert len(edges) == 14
    # Each slice is blocked by exactly one predecessor
    blocked_set = {b for b, _ in edges}
    assert len(blocked_set) == 14  # All but the first are blocked
    # It's a linear chain: each blocker is also someone's blocked
    blocker_set = {k for _, k in edges}
    assert blocked_set == set(range(1, 15))  # slices 1-14 are blocked
    assert blocker_set == set(range(0, 14))  # slices 0-13 are blockers


def test_chain_edges_ignores_unknown_footprints_as_blockers():
    """An unknown-footprint slice is never a blocker, only blocked."""
    a = fp.Footprint({"lib/a.py"})
    unknown = fp.Footprint(unknown=True)
    b = fp.Footprint({"lib/a.py"})
    edges = fp.chain_edges([a, unknown, b])
    # a and b overlap, forming component [0, 2] with tail 2
    # b is blocked by a (overlapping with a)
    # unknown is blocked by the component tail (b, index 2)
    assert (2, 0) in edges  # b blocked by a
    assert (1, 2) in edges  # unknown blocked by component tail (b is tail of [a, b])
    # unknown is never a blocker
    assert not any(k == 1 for _, k in edges)


def test_chain_edges_multiple_components_independent():
    """Two separate overlapping pairs produce two independent chains."""
    # Component 1: a, b (both touch lib/a.py)
    a = fp.Footprint({"lib/a.py"})
    b = fp.Footprint({"lib/a.py"})
    # Independent stuff
    c = fp.Footprint({"lib/c.py"})
    # Component 2: d, e (both touch lib/d.py)
    d = fp.Footprint({"lib/d.py"})
    e = fp.Footprint({"lib/d.py"})
    edges = fp.chain_edges([a, b, c, d, e])
    # Expected: b blocked by a, e blocked by d, c alone (independent)
    assert (1, 0) in edges  # b blocked by a
    assert (4, 3) in edges  # e blocked by d
    assert len(edges) == 2


def test_chain_edges_respects_existing_edges_and_guards_cycles():
    """An existing edge is not duplicated; a cycle is not created."""
    a = fp.Footprint({"lib/a.py"})
    b = fp.Footprint({"lib/a.py"})
    # b is already blocked by a (existing edge)
    existing = {1: {0}}
    edges = fp.chain_edges([a, b], existing=existing)
    # No new edges (b already blocked by a)
    assert edges == []


def test_chain_edges_every_component_tail_blocks_unknown():
    """Each unknown is blocked by the tail of every component with >= 1 member."""
    a = fp.Footprint({"lib/a.py"})
    b = fp.Footprint({"lib/a.py"})
    u1 = fp.Footprint(unknown=True)
    c = fp.Footprint({"lib/c.py"})
    d = fp.Footprint({"lib/c.py"})
    u2 = fp.Footprint(unknown=True)
    edges = fp.chain_edges([a, b, u1, c, d, u2])
    # Component 1: a, b → tail is b (index 1)
    # Component 2: c, d → tail is d (index 4)
    # u1 (index 2) blocked by both tails: b (index 1) and d (index 4)
    # u2 (index 5) blocked by both tails: b (index 1) and d (index 4)
    assert (2, 1) in edges  # u1 blocked by b
    assert (2, 4) in edges  # u1 blocked by d
    assert (5, 1) in edges  # u2 blocked by b
    assert (5, 4) in edges  # u2 blocked by d
    assert (1, 0) in edges  # b blocked by a
    assert (4, 3) in edges  # d blocked by c


def test_chain_edges_glob_matches_literal_path():
    """A glob `lib/*.py` overlaps with literal `lib/a.py` → edge created."""
    glob = fp.Footprint({"lib/*.py"})
    literal = fp.Footprint({"lib/a.py"})
    edges = fp.chain_edges([glob, literal])
    assert (1, 0) in edges


def test_chain_edges_plan_all_unknown_no_edges():
    """A plan where every Files section is placeholder prose (all unknown) → zero edges."""
    u1 = fp.Footprint(unknown=True)
    u2 = fp.Footprint(unknown=True)
    u3 = fp.Footprint(unknown=True)
    edges = fp.chain_edges([u1, u2, u3])
    # No components (no known footprints), so unknowns aren't chained
    assert edges == []


def test_chain_edges_glob_matching_everything_is_unknown_still_no_overlap():
    """A slice with `**` resolves unknown; it's not used for overlap but may be blocked."""
    # This tests the guarantee from #1677 carries through chain_edges
    everything = fp.Footprint(unknown=True, paths={"*"})  # has paths but unknown=True
    specific = fp.Footprint({"lib/a.py"})
    edges = fp.chain_edges([everything, specific])
    # 'everything' is unknown, so it's not used to find overlaps. But specific forms a component,
    # so 'everything' gets blocked by the component tail (specific, index 1)
    assert edges == [(0, 1)]  # everything blocked by specific
