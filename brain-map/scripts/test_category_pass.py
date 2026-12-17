#!/usr/bin/env python3
"""
Tests for category_pass.py — detects when multiple nodes touch the same
category but have no direct synapse between each other, with capped selection
and seeded exploration.
"""
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock, patch

# Import the module under test
sys.path.insert(0, str(Path(__file__).parent))
from category_pass import (
    find_gaps,
    select_for_run,
    extract_words,
    to_inbox_item,
)

# Import lib modules
lib_path = Path(__file__).resolve().parents[2] / "lib"
sys.path.insert(0, str(lib_path))
import inbox


def build_synthetic_tree():
    """Minimal tree fixture with categories."""
    return {
        "id": "MARVIN",
        "cat": "root",
        "desc": "Memory, routing, and skills layer",
        "children": [
            {
                "id": "skill-1",
                "cat": "skill",
                "desc": "First skill to test",
                "children": [],
            },
            {
                "id": "skill-2",
                "cat": "skill",
                "desc": "Second skill to test",
                "children": [],
            },
            {
                "id": "skill-3",
                "cat": "skill",
                "desc": "Third skill",
                "children": [],
            },
            {
                "id": "infra-1",
                "cat": "infra",
                "desc": "Infrastructure component",
                "children": [],
            },
            {
                "id": "infra-2",
                "cat": "infra",
                "desc": "Another infrastructure",
                "children": [],
            },
        ],
    }


def test_extract_words():
    """Verify word extraction ignores short tokens and normalizes."""
    words = extract_words("MyNode-Helper_123")
    assert len(words) > 0
    assert all(len(w) >= 3 for w in words)
    assert all(w.islower() for w in words)


def test_round_robin_small_category_not_starved():
    """Small categories get picks even with larger ones present."""
    findings = []
    # 406 project pairs
    for i in range(406):
        findings.append({
            "kind": "category-match",
            "cat": "project",
            "node_a": f"project-{i}-a",
            "node_b": f"project-{i}-b",
            "desc_a": f"project description {i}",
            "desc_b": f"project description {i}",
            "reason": "same category",
        })
    # 10 infra pairs
    for i in range(10):
        findings.append({
            "kind": "category-match",
            "cat": "infra",
            "node_a": f"infra-{i}-a",
            "node_b": f"infra-{i}-b",
            "desc_a": "infra description",
            "desc_b": "infra description",
            "reason": "same category",
        })

    selected = select_for_run(findings, existing_keys=set(), cap=25, random_slots=3, seed=42)

    assert len(selected) == 25
    # Verify both categories are represented in the selected set
    cats = {f["cat"] for f in selected}
    assert "project" in cats
    assert "infra" in cats


def test_fixed_seed_is_deterministic():
    """Same inputs + same seed produces identical selections."""
    findings = []
    for i in range(100):
        findings.append({
            "kind": "category-match",
            "cat": "skill" if i % 2 == 0 else "agent",
            "node_a": f"node-{i}-a",
            "node_b": f"node-{i}-b",
            "desc_a": f"node {i} a description",
            "desc_b": f"node {i} b description",
            "reason": "same category",
        })

    selected1 = select_for_run(findings, existing_keys=set(), cap=25, random_slots=3, seed=42)
    selected2 = select_for_run(findings, existing_keys=set(), cap=25, random_slots=3, seed=42)

    assert len(selected1) == len(selected2) == 25
    # Exactly same items (by node_a, node_b, cat)
    keys1 = {(f["node_a"], f["node_b"], f["cat"]) for f in selected1}
    keys2 = {(f["node_a"], f["node_b"], f["cat"]) for f in selected2}
    assert keys1 == keys2


def test_different_seed_only_changes_random_slots():
    """Different seeds only change the random slots, not the round-robin portion."""
    findings = []
    for i in range(100):
        findings.append({
            "kind": "category-match",
            "cat": "skill" if i % 2 == 0 else "agent",
            "node_a": f"node-{i}-a",
            "node_b": f"node-{i}-b",
            "desc_a": f"node {i} a description",
            "desc_b": f"node {i} b description",
            "reason": "same category",
        })

    selected1 = select_for_run(findings, existing_keys=set(), cap=25, random_slots=3, seed=42)
    selected2 = select_for_run(findings, existing_keys=set(), cap=25, random_slots=3, seed=99)

    # Deterministic portion (first 22 items) should be identical
    det_keys1 = {(f["node_a"], f["node_b"], f["cat"]) for f in selected1[:22]}
    det_keys2 = {(f["node_a"], f["node_b"], f["cat"]) for f in selected2[:22]}
    assert det_keys1 == det_keys2

    # Random portions (last 3) may differ
    rand_keys1 = {(f["node_a"], f["node_b"], f["cat"]) for f in selected1[22:]}
    rand_keys2 = {(f["node_a"], f["node_b"], f["cat"]) for f in selected2[22:]}
    # They might be the same by chance, but we can't assert they differ


def test_dismissed_pair_never_repicked():
    """Existing keys are excluded from candidate pool."""
    findings = [
        {
            "kind": "category-match",
            "cat": "skill",
            "node_a": "skill-1",
            "node_b": "skill-2",
            "desc_a": "skill 1 desc",
            "desc_b": "skill 2 desc",
            "reason": "same category",
        },
        {
            "kind": "category-match",
            "cat": "skill",
            "node_a": "skill-2",
            "node_b": "skill-3",
            "desc_a": "skill 2 desc",
            "desc_b": "skill 3 desc",
            "reason": "same category",
        },
        {
            "kind": "category-match",
            "cat": "skill",
            "node_a": "skill-3",
            "node_b": "skill-4",
            "desc_a": "skill 3 desc",
            "desc_b": "skill 4 desc",
            "reason": "same category",
        },
    ]

    # Create the key for the first pair
    item1 = to_inbox_item(findings[0])
    existing_key = item1["key"]
    existing_keys = {existing_key}

    selected = select_for_run(findings, existing_keys=existing_keys, cap=25, random_slots=3, seed=42)

    # The first pair should never appear
    selected_keys = {(f["node_a"], f["node_b"]) for f in selected}
    assert ("skill-1", "skill-2") not in selected_keys


def test_fewer_than_cap_returns_all_no_crash():
    """10 total candidates, cap 25 → all 10 returned."""
    findings = []
    for i in range(10):
        findings.append({
            "kind": "category-match",
            "cat": "skill",
            "node_a": f"node-{i}-a",
            "node_b": f"node-{i}-b",
            "desc_a": f"node {i} a description",
            "desc_b": f"node {i} b description",
            "reason": "same category",
        })

    selected = select_for_run(findings, existing_keys=set(), cap=25, random_slots=3, seed=42)

    assert len(selected) == 10  # All returned, not trying to force 3 random slots


def test_within_category_ranked_by_shared_words():
    """More candidates than the cap, so ranking really runs: the pair sharing the most words comes first even though
    its names sort last, and ties fall back to name order."""
    filler = [
        {"kind": "category-match", "cat": "skill", "node_a": f"n{i:02d}a", "node_b": f"m{i:02d}b",
         "desc_a": f"alpha{i:02d}", "desc_b": f"beta{i:02d}", "reason": "same category"}
        for i in range(10)
    ]
    best = {"kind": "category-match", "cat": "skill", "node_a": "zz-left", "node_b": "zz-right",
            "desc_a": "brain map gaps report", "desc_b": "brain map gaps report", "reason": "same category"}
    selected = select_for_run(filler + [best], existing_keys=set(), cap=3, random_slots=0, seed=42)
    assert [(f["node_a"], f["node_b"]) for f in selected] == [
        ("zz-left", "zz-right"), ("n00a", "m00b"), ("n01a", "m01b")]


def test_empty_candidate_pool():
    """Zero gaps after filtering → returns []."""
    findings = []
    selected = select_for_run(findings, existing_keys=set(), cap=25, random_slots=3, seed=42)

    assert selected == []


def test_malformed_existing_item_ignored_not_fatal(tmp_path, monkeypatch, capsys):
    """A corrupt file in the pile is reported and skipped by the real main(); the readable item still counts as
    already picked, so its pair isn't added twice."""
    import category_pass
    root = _use_temp_inbox(tmp_path, monkeypatch)
    _write_tree(tmp_path, monkeypatch, [("s1", "skill"), ("s2", "skill"), ("s3", "skill")])
    first = find_gaps(_flat_tree([("s1", "skill"), ("s2", "skill"), ("s3", "skill")]), [])[0]
    inbox.add_many("brain-map-gaps", [to_inbox_item(first)], root=root)
    (root / "brain-map-gaps" / "broken.json").write_text("{not json")
    assert inbox.list_items("brain-map-gaps", root=root)["problems"], "precondition: the pile has a bad file"

    category_pass.main()

    out = capsys.readouterr().out
    assert "Added this run: 2" in out
    assert "Unreadable pile files skipped: 1" in out
    keys = [i["key"] for i in inbox.list_items("brain-map-gaps", root=root)["items"]]
    assert len(keys) == len(set(keys)) == 3


def test_consecutive_runs_progress_through_backlog():
    """Second run excludes first run's keys."""
    findings = [
        {
            "kind": "category-match",
            "cat": "skill",
            "node_a": f"node-{i}-a",
            "node_b": f"node-{i}-b",
            "desc_a": f"node {i} a description",
            "desc_b": f"node {i} b description",
            "reason": "same category",
        }
        for i in range(50)
    ]

    # First run
    selected1 = select_for_run(findings, existing_keys=set(), cap=25, random_slots=3, seed=42)
    assert len(selected1) == 25

    # Build existing_keys from first run
    existing_keys1 = {to_inbox_item(f)["key"] for f in selected1}

    # Second run
    selected2 = select_for_run(findings, existing_keys=existing_keys1, cap=25, random_slots=3, seed=42)
    assert len(selected2) == 25

    # Verify they don't overlap (no common pairs)
    keys1 = {(f["node_a"], f["node_b"]) for f in selected1}
    keys2 = {(f["node_a"], f["node_b"]) for f in selected2}
    assert len(keys1 & keys2) == 0  # No intersection


def test_wrong_permissions_surfaces_cleanly(tmp_path, monkeypatch, capsys):
    """The inbox folder can't be written: main() prints one ERROR line and exits 1, with no traceback."""
    import os
    import pytest
    import category_pass
    if os.geteuid() == 0:
        pytest.skip("root ignores folder permissions")
    root = _use_temp_inbox(tmp_path, monkeypatch)
    _write_tree(tmp_path, monkeypatch, [("s1", "skill"), ("s2", "skill")])
    root.chmod(0o500)
    try:
        with pytest.raises(SystemExit) as exc:
            category_pass.main()
    finally:
        root.chmod(0o700)
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("ERROR:") and "Traceback" not in err



# --- Review fixes on PR #1783 (2026-12-17) ---

def _use_temp_inbox(tmp_path, monkeypatch):
    root = tmp_path / "inbox"
    root.mkdir()
    monkeypatch.setattr(inbox, "default_root", lambda: root)
    return root


def _write_tree(tmp_path, monkeypatch, nodes, synapses=()):
    import category_pass
    path = tmp_path / "tree-data.json"
    path.write_text(json.dumps({"tree": _flat_tree(nodes), "synapses": list(synapses)}))
    monkeypatch.setattr(category_pass, "TREE_DATA_PATH", path)


def test_remaining_ignores_pile_items_that_are_not_current_pairs(tmp_path, monkeypatch, capsys):
    """Stale keys from older maps or other passes must not be subtracted: 36 pairs, 5 already in the pile,
    25 added now, so 6 remain (the old formula gave -24)."""
    import category_pass
    root = _use_temp_inbox(tmp_path, monkeypatch)
    nodes = [(f"s{i}", "skill") for i in range(9)]  # C(9,2) = 36 pairs
    _write_tree(tmp_path, monkeypatch, nodes)
    current = [to_inbox_item(f) for f in find_gaps(_flat_tree(nodes), [])[:5]]
    stale = [{"title": f"old {i}", "source": "elsewhere", "key": f"shared-resource:{i:04d}"} for i in range(30)]
    inbox.add_many("brain-map-gaps", current + stale, root=root)

    category_pass.main()

    out = capsys.readouterr().out
    assert "Found 36 category-match gap(s)" in out
    assert "Added this run: 25" in out
    assert "Remaining for future runs: 6" in out


def test_remaining_reaches_zero_when_backlog_is_done(tmp_path, monkeypatch, capsys):
    import category_pass
    _use_temp_inbox(tmp_path, monkeypatch)
    _write_tree(tmp_path, monkeypatch, [(f"s{i}", "skill") for i in range(4)])  # 6 pairs, under the cap
    category_pass.main()
    assert "Remaining for future runs: 0" in capsys.readouterr().out
    category_pass.main()  # second run: nothing new, still 0, never negative
    out = capsys.readouterr().out
    assert "Added this run: 0" in out and "Remaining for future runs: 0" in out


def test_lib_path_points_at_this_repos_lib():
    import category_pass
    assert (category_pass.lib_path / "inbox.py").is_file()
    assert Path(category_pass.inbox.__file__).resolve().parent == category_pass.lib_path.resolve()


def test_container_and_its_child_are_not_a_gap():
    tree = {"id": "MARVIN", "cat": "root", "children": [
        {"id": "Memory", "cat": "memory", "children": [{"id": "qa-knowledge", "cat": "memory", "children": []}]}]}
    assert find_gaps(tree, []) == []


def test_ancestor_that_sorts_after_its_child_is_not_a_gap():
    """Pairs are sorted by name, so here the ancestor is node_b: the second ancestor check must catch it."""
    tree = {"id": "MARVIN", "cat": "root", "children": [
        {"id": "zeta", "cat": "x", "children": [{"id": "alpha", "cat": "x", "children": []}]}]}
    assert find_gaps(tree, []) == []


def test_siblings_under_a_container_are_a_gap():
    tree = {"id": "MARVIN", "cat": "root", "children": [
        {"id": "Memory", "cat": "memory", "children": [
            {"id": "m1", "cat": "memory", "children": []}, {"id": "m2", "cat": "memory", "children": []}]}]}
    assert [(f["node_a"], f["node_b"]) for f in find_gaps(tree, [])] == [("m1", "m2")]


def test_direct_edge_either_direction_is_not_a_gap():
    tree = _flat_tree([("s1", "skill"), ("s2", "skill"), ("s3", "skill")])
    found = find_gaps(tree, [{"a": "s2", "b": "s1"}])
    assert [(f["node_a"], f["node_b"]) for f in found] == [("s1", "s3"), ("s2", "s3")]



# --- Ported from PR #1744 (342cab90): main() failure paths 1783 didn't cover ---

import pytest  # noqa: E402


@pytest.mark.parametrize("content, message", [(None, "not found"), ("{oops", "invalid JSON"),
                                              ('{"tree": {}}', "missing required key")])
def test_a_missing_or_broken_tree_file_exits_one_with_a_message(tmp_path, monkeypatch, capsys, content, message):
    import category_pass
    path = tmp_path / "tree-data.json"
    if content is not None:
        path.write_text(content)
    monkeypatch.setattr(category_pass, "TREE_DATA_PATH", path)
    monkeypatch.setattr(inbox, "add_many", lambda *a, **k: pytest.fail("nothing should be written"))
    with pytest.raises(SystemExit) as e:
        category_pass.main()
    assert e.value.code == 1 and message in capsys.readouterr().err


def test_per_item_problems_are_reported_but_never_fatal(tmp_path, monkeypatch, capsys):
    import category_pass
    _use_temp_inbox(tmp_path, monkeypatch)
    _write_tree(tmp_path, monkeypatch, [("s1", "skill"), ("s2", "skill")])
    monkeypatch.setattr(inbox, "add_many", lambda pile, items, **k: {
        "added": 0, "already_there": 0, "problems": [{"entry": 0, "error": "title too long"}]})
    category_pass.main()  # no SystemExit: add_many's per-item problems don't fail the run
    out = capsys.readouterr().out
    assert "Problems: 1" in out and "Entry 0: title too long" in out


def test_an_inbox_error_on_write_exits_one(tmp_path, monkeypatch, capsys):
    import category_pass
    _use_temp_inbox(tmp_path, monkeypatch)
    _write_tree(tmp_path, monkeypatch, [("s1", "skill"), ("s2", "skill")])

    def fail(pile, items, **k):
        raise inbox.InboxError("pile is a symlink")
    monkeypatch.setattr(inbox, "add_many", fail)
    with pytest.raises(SystemExit) as e:
        category_pass.main()
    assert e.value.code == 1
    assert "ERROR: pile is a symlink" in capsys.readouterr().err


if __name__ == "__main__":
    # Run tests manually
    test_extract_words()
    print("✓ test_extract_words")

    test_round_robin_small_category_not_starved()
    print("✓ test_round_robin_small_category_not_starved")

    test_fixed_seed_is_deterministic()
    print("✓ test_fixed_seed_is_deterministic")

    test_different_seed_only_changes_random_slots()
    print("✓ test_different_seed_only_changes_random_slots")

    test_dismissed_pair_never_repicked()
    print("✓ test_dismissed_pair_never_repicked")

    test_fewer_than_cap_returns_all_no_crash()
    print("✓ test_fewer_than_cap_returns_all_no_crash")

    test_within_category_ranked_by_shared_words()
    print("✓ test_within_category_ranked_by_shared_words")

    test_empty_candidate_pool()
    print("✓ test_empty_candidate_pool")

    test_malformed_existing_item_ignored_not_fatal()
    print("✓ test_malformed_existing_item_ignored_not_fatal")

    test_consecutive_runs_progress_through_backlog()
    print("✓ test_consecutive_runs_progress_through_backlog")

    test_wrong_permissions_surfaces_cleanly()
    print("✓ test_wrong_permissions_surfaces_cleanly")

    print("\nAll tests passed!")


# --- Owner decision on PR #1744 (2026-12-17): drop the `agents` category ---
# Every live-derived agent gets cat="agents" (brain-map/generate.py), so a pair of agents only says
# "both are agents". The owner chose to leave those pairs out of the pile entirely.


def _flat_tree(nodes):
    return {
        "id": "MARVIN",
        "cat": "root",
        "children": [{"id": i, "cat": c, "desc": "", "children": []} for i, c in nodes],
    }


def test_agent_pairs_are_never_flagged():
    tree = _flat_tree([("auto-fix", "agents"), ("cleanup-sweep", "agents"), ("cron-health", "agents")])
    assert find_gaps(tree, []) == []


def test_other_categories_still_flagged_next_to_agents():
    tree = _flat_tree([
        ("auto-fix", "agents"), ("cleanup-sweep", "agents"),
        ("infra-1", "infra"), ("infra-2", "infra"),
    ])
    found = find_gaps(tree, [])
    assert [(f["node_a"], f["node_b"], f["cat"]) for f in found] == [("infra-1", "infra-2", "infra")]


def test_only_the_exact_agents_category_is_skipped():
    """Near-miss names are other categories and still count: the skip must not be a substring or prefix match."""
    tree = _flat_tree([
        ("a1", "agent"), ("a2", "agent"),
        ("b1", "agents-lab"), ("b2", "agents-lab"),
        ("c1", "Agents"), ("c2", "Agents"),
    ])
    cats = sorted(f["cat"] for f in find_gaps(tree, []))
    assert cats == ["Agents", "agent", "agents-lab"]


def test_a_full_run_never_picks_an_agent_pair():
    """More candidates than the cap, with agents the biggest category: the run still holds no agent pairs."""
    nodes = [(f"agent-{i:02d}", "agents") for i in range(20)]
    nodes += [(f"proj-{i:02d}", "projects") for i in range(8)]
    nodes += [(f"infra-{i:02d}", "infra") for i in range(6)]
    findings = find_gaps(_flat_tree(nodes), [])
    assert len(findings) == 28 + 15  # C(8,2) + C(6,2); C(20,2)=190 agent pairs gone
    selected = select_for_run(findings, existing_keys=set(), cap=25, random_slots=3, seed=7)
    assert len(selected) == 25
    assert all(f["cat"] != "agents" for f in selected)
