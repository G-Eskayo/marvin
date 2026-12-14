#!/usr/bin/env python3
"""
Tests for category_pass.py — detects when multiple nodes share a category
but have no direct synapse between them (implicit coupling, undeclared dependencies).
"""
import json
from pathlib import Path
import sys
import tempfile

# Import the module under test
sys.path.insert(0, str(Path(__file__).parent))
from category_pass import (
    walk_nodes,
    group_by_category,
    is_related,
    find_gaps,
    to_inbox_item,
)


def build_synthetic_tree():
    """Minimal tree fixture with hierarchy and categories."""
    return {
        "id": "MARVIN",
        "cat": "root",
        "desc": "Root system",
        "children": [
            {
                "id": "Skills",
                "cat": "module",
                "desc": "Skill layer",
                "children": [
                    {
                        "id": "qa-agent",
                        "cat": "skill",
                        "desc": "Q&A skill",
                    },
                    {
                        "id": "creative",
                        "cat": "skill",
                        "desc": "Creative skill",
                    },
                    {
                        "id": "research",
                        "cat": "skill",
                        "desc": "Research skill",
                    },
                ],
            },
            {
                "id": "Utils",
                "cat": "module",
                "desc": "Utility layer",
                "children": [
                    {
                        "id": "logger",
                        "cat": "util",
                        "desc": "Logging utility",
                    },
                    {
                        "id": "cache",
                        "cat": "util",
                        "desc": "Caching utility",
                    },
                ],
            },
        ],
    }


def test_walk_nodes_empty_tree():
    """Empty tree produces no nodes."""
    tree = {"id": "root", "cat": "root", "children": []}
    nodes, parent_of = walk_nodes(tree)
    assert nodes == [{"id": "root", "cat": "root", "parent": None}]
    assert parent_of == {"root": None}


def test_walk_nodes_flatten_nested():
    """Nested structure is flattened into {id, cat, parent} records."""
    tree = build_synthetic_tree()
    nodes, parent_of = walk_nodes(tree)

    # Should have MARVIN + Skills + Utils + 3 skills + 2 utils = 8 nodes
    assert len(nodes) == 8

    # Check root
    marvin = [n for n in nodes if n["id"] == "MARVIN"][0]
    assert marvin["cat"] == "root"
    assert marvin["parent"] is None

    # Check a skill has parent
    qa = [n for n in nodes if n["id"] == "qa-agent"][0]
    assert qa["cat"] == "skill"
    assert qa["parent"] == "Skills"

    # Verify parent_of includes all nodes with id
    assert "MARVIN" in parent_of
    assert "Skills" in parent_of
    assert "qa-agent" in parent_of


def test_walk_nodes_skip_missing_id_or_cat():
    """Nodes missing id or cat are skipped from output but tracked in parent_of."""
    tree = {
        "id": "root",
        "cat": "root",
        "children": [
            {"id": "child1", "cat": "type1"},  # OK
            {"id": "child2"},  # Missing cat, skip from output but in parent_of
            {"cat": "type2"},  # Missing id, skip entirely
        ],
    }
    nodes, parent_of = walk_nodes(tree)
    ids = [n["id"] for n in nodes]
    assert ids == ["root", "child1"]
    # child2 is in parent_of even though it's not in nodes (no cat)
    assert "child2" in parent_of
    assert parent_of["child2"] == "root"


def test_group_by_category_basic():
    """Group nodes by category."""
    nodes = [
        {"id": "qa-agent", "cat": "skill", "parent": "Skills"},
        {"id": "creative", "cat": "skill", "parent": "Skills"},
        {"id": "research", "cat": "skill", "parent": "Skills"},
        {"id": "logger", "cat": "util", "parent": "Utils"},
    ]
    groups = group_by_category(nodes)

    assert set(groups["skill"]) == {"qa-agent", "creative", "research"}
    assert groups["util"] == ["logger"]


def test_group_by_category_empty():
    """Empty node list produces empty groups."""
    groups = group_by_category([])
    assert groups == {}


def test_is_related_ancestor_forward():
    """A is an ancestor of B (upward parent chain)."""
    parent_of = {"qa-agent": "Skills", "Skills": "MARVIN", "MARVIN": None}
    assert is_related("MARVIN", "qa-agent", parent_of) is True


def test_is_related_ancestor_backward():
    """B is an ancestor of A (reverse direction)."""
    parent_of = {"qa-agent": "Skills", "Skills": "MARVIN", "MARVIN": None}
    assert is_related("qa-agent", "MARVIN", parent_of) is True


def test_is_related_no_ancestor():
    """Neither is an ancestor of the other."""
    parent_of = {
        "qa-agent": "Skills",
        "creative": "Skills",
        "logger": "Utils",
        "Skills": "MARVIN",
        "Utils": "MARVIN",
        "MARVIN": None,
    }
    assert is_related("qa-agent", "logger", parent_of) is False


def test_is_related_sibling():
    """Siblings are not related (neither is ancestor of the other)."""
    parent_of = {
        "qa-agent": "Skills",
        "creative": "Skills",
        "Skills": "MARVIN",
        "MARVIN": None,
    }
    assert is_related("qa-agent", "creative", parent_of) is False


def test_find_gaps_no_edges_same_category():
    """Nodes in same category with no edges produce gaps."""
    tree = build_synthetic_tree()
    synapses = [
        # qa-agent touches qa-knowledge
        {"a": "qa-agent", "b": "qa-knowledge", "label": "test", "type": "hook"},
        # creative is in same 'skill' category but no edge to qa-agent
        {"a": "creative", "b": "research-feed", "label": "test", "type": "hook"},
    ]

    gaps = find_gaps(tree, synapses)

    # qa-agent, creative, research are all 'skill' category with no edges between them
    # C(3,2) = 3 skill pairs + C(2,2) = 1 util pair + C(2,2) = 1 module pair
    skill_gaps = [g for g in gaps if g.get("cat") == "skill"]
    util_gaps = [g for g in gaps if g.get("cat") == "util"]

    # Exact set of skill pairs
    skill_pairs = {(g["node_a"], g["node_b"]) for g in skill_gaps}
    skill_pairs_norm = {(a, b) if a < b else (b, a) for a, b in skill_pairs}
    expected_skill = {
        ("creative", "qa-agent"),
        ("creative", "research"),
        ("qa-agent", "research"),
    }
    assert skill_pairs_norm == expected_skill, f"Expected skill pairs {expected_skill}, got {skill_pairs_norm}"

    # Exactly one util pair: (cache, logger)
    util_pair = {(g["node_a"], g["node_b"]) for g in util_gaps}
    util_pair_norm = {(a, b) if a < b else (b, a) for a, b in util_pair}
    assert util_pair_norm == {("cache", "logger")}


def test_find_gaps_skip_ancestor_pairs():
    """Pairs where one is ancestor of the other are skipped, even if same category."""
    # Create a tree with nested util nodes (same category, ancestor relationship)
    tree = {
        "id": "Utils",
        "cat": "util",
        "children": [
            {
                "id": "cache",
                "cat": "util",
                "children": [
                    {
                        "id": "cache-persist",
                        "cat": "util",
                    }
                ],
            },
            {
                "id": "logger",
                "cat": "util",
            },
        ],
    }
    synapses = []  # No edges at all

    gaps = find_gaps(tree, synapses)

    # (Utils, cache-persist) should NOT be a gap because Utils is ancestor of cache-persist
    # even though both are in 'util' category
    pair_tuples = {(g["node_a"], g["node_b"]) for g in gaps}
    pair_tuples_norm = {(a, b) if a < b else (b, a) for a, b in pair_tuples}

    utils_cache_persist = tuple(sorted(["Utils", "cache-persist"]))
    assert utils_cache_persist not in pair_tuples_norm, "Ancestor pairs in same category should be skipped"

    # But (cache, logger) should still be a gap (siblings, same category, no edge)
    cache_logger = tuple(sorted(["cache", "logger"]))
    assert cache_logger in pair_tuples_norm, "Sibling pairs without edges should not be skipped"


def test_find_gaps_ancestor_through_uncategorized_node():
    """Ancestor pairs are detected even when chain goes through uncategorized nodes.

    This tests the fix for defect 1: ancestor chain must be preserved even when
    intermediate nodes lack a category.
    Example: G(cat X) → M(no cat) → C(cat X). Without the fix, is_related(G, C)
    would return False because the parent chain breaks at M.
    """
    tree = {
        "id": "root",
        "cat": "root",
        "children": [
            {
                "id": "grouped1",
                "cat": "type1",
                "children": [
                    {
                        "id": "uncategorized_middle",
                        # Missing cat - should not appear in output but chain continues
                        "children": [
                            {
                                "id": "grouped2",
                                "cat": "type1",
                            }
                        ],
                    }
                ],
            },
        ],
    }
    synapses = []  # No edges

    gaps = find_gaps(tree, synapses)

    # (grouped1, grouped2) should NOT be a gap because grouped1 is ancestor of grouped2
    # via uncategorized_middle
    pair_tuples = {(g["node_a"], g["node_b"]) for g in gaps}
    pair_tuples_norm = {(a, b) if a < b else (b, a) for a, b in pair_tuples}

    group_pair = tuple(sorted(["grouped1", "grouped2"]))
    assert group_pair not in pair_tuples_norm, "Ancestor pairs through uncategorized nodes should be skipped"


def test_find_gaps_with_one_direct_edge():
    """Pairs with direct edge are excluded."""
    tree = build_synthetic_tree()
    synapses = [
        # qa-agent and creative both in 'skill' category
        {"a": "qa-agent", "b": "qa-knowledge", "label": "test", "type": "hook"},
        {"a": "creative", "b": "qa-knowledge", "label": "test", "type": "hook"},
        # But they have a direct edge
        {"a": "qa-agent", "b": "creative", "label": "test", "type": "calls"},
    ]

    gaps = find_gaps(tree, synapses)

    # (qa-agent, creative) should NOT be in gaps because they have a direct edge
    pair_tuples = {(g["node_a"], g["node_b"]) for g in gaps}
    pair_tuples_norm = {(a, b) if a < b else (b, a) for a, b in pair_tuples}

    qa_creative = tuple(sorted(["qa-agent", "creative"]))
    assert qa_creative not in pair_tuples_norm, "Pairs with direct edges should be skipped"


def test_find_gaps_multi_category():
    """Pairs are deduplicated - no pair appears multiple times in results."""
    tree = build_synthetic_tree()
    synapses = []  # No edges; all same-category pairs without edges become gaps

    gaps = find_gaps(tree, synapses)

    # Collect all pairs and verify no duplicates
    pairs_seen: dict[tuple[str, str], str] = {}
    for g in gaps:
        pair = tuple(sorted([g["node_a"], g["node_b"]]))
        # Verify this pair hasn't been seen before
        assert pair not in pairs_seen, f"Pair {pair} appears multiple times in results!"
        pairs_seen[pair] = g["cat"]

    # Verify that (qa-agent, creative) appears exactly once (both in 'skill' category)
    qa_creative_pairs = [g for g in gaps if set([g["node_a"], g["node_b"]]) == {"qa-agent", "creative"}]
    assert len(qa_creative_pairs) == 1, "qa-agent and creative pair should appear exactly once"
    assert qa_creative_pairs[0]["cat"] == "skill"


def test_find_gaps_empty_tree():
    """Empty tree produces no gaps."""
    tree = {"id": "root", "cat": "root", "children": []}
    synapses = []
    gaps = find_gaps(tree, synapses)
    assert gaps == []


def test_to_inbox_item_proper_format():
    """Convert finding to inbox item with all fields."""
    from category_pass import Finding

    finding: Finding = {
        "kind": "category-match",
        "cat": "skill",
        "node_a": "qa-agent",
        "node_b": "creative",
        "reason": "both in skill category but lack direct synapse",
    }

    item = to_inbox_item(finding)

    assert item["title"]
    assert item["body"] == "both in skill category but lack direct synapse"
    assert item["fields"]["kind"] == "category-match"
    assert item["fields"]["cat"] == "skill"
    assert item["fields"]["node_a"] == "qa-agent"
    assert item["fields"]["node_b"] == "creative"
    assert item["source"] == "brain-map/scripts/category_pass.py"
    assert item["key"].startswith("category-match:")


def test_to_inbox_item_key_deterministic():
    """Key should be deterministic from node pair."""
    from category_pass import Finding

    finding1: Finding = {
        "kind": "category-match",
        "cat": "skill",
        "node_a": "qa-agent",
        "node_b": "creative",
        "reason": "test",
    }
    finding2: Finding = {
        "kind": "category-match",
        "cat": "skill",
        "node_a": "creative",
        "node_b": "qa-agent",  # Reversed pair
        "reason": "test",
    }

    item1 = to_inbox_item(finding1)
    item2 = to_inbox_item(finding2)

    # Reversed pairs should have the same key (dedup)
    assert item1["key"] == item2["key"]


def test_find_gaps_cross_category_excluded():
    """Nodes in different categories are never paired together."""
    tree = build_synthetic_tree()
    synapses = []  # No edges

    gaps = find_gaps(tree, synapses)

    # Collect all pairs
    pairs = {(g["node_a"], g["node_b"]) for g in gaps}
    pairs_norm = {(a, b) if a < b else (b, a) for a, b in pairs}

    # Verify: qa-agent (skill) and logger (util) should never appear as a pair
    qa_logger = tuple(sorted(["qa-agent", "logger"]))
    assert qa_logger not in pairs_norm, "Cross-category pairs should never be found"

    # Verify: Skills (module) and qa-agent (skill) should never appear as a pair
    skills_qa = tuple(sorted(["Skills", "qa-agent"]))
    assert skills_qa not in pairs_norm, "Cross-category pairs should never be found"


def test_find_gaps_malformed_synapse():
    """Malformed synapses (missing 'a' or 'b') are handled gracefully."""
    tree = {
        "id": "root",
        "cat": "root",
        "children": [
            {"id": "node_a", "cat": "type1"},
            {"id": "node_b", "cat": "type1"},
        ],
    }
    synapses = [
        {"a": "node_a", "b": "node_b", "label": "valid"},  # Valid
        {"a": "node_a", "label": "missing_b"},  # Missing 'b'
        {"b": "node_b", "label": "missing_a"},  # Missing 'a'
        {"label": "missing_both"},  # Missing both
    ]

    # Should not raise, should handle gracefully
    gaps = find_gaps(tree, synapses)

    # (node_a, node_b) have direct edge, so no gap
    pair_tuples = {(g["node_a"], g["node_b"]) for g in gaps}
    pair_tuples_norm = {(a, b) if a < b else (b, a) for a, b in pair_tuples}
    node_pair = tuple(sorted(["node_a", "node_b"]))
    assert node_pair not in pair_tuples_norm


def test_find_gaps_large_input():
    """Verify C(n,2) counting on larger input."""
    # Create a tree with 5 nodes in same category
    tree = {
        "id": "root",
        "cat": "root",
        "children": [
            {"id": f"node{i}", "cat": "type1"} for i in range(5)
        ],
    }
    synapses = []

    gaps = find_gaps(tree, synapses)

    # C(5,2) = 10 pairs
    assert len(gaps) == 10, f"Expected 10 gaps for C(5,2), got {len(gaps)}"


def test_find_gaps_idempotency():
    """Running find_gaps twice on same input produces same result."""
    tree = build_synthetic_tree()
    synapses = [
        {"a": "qa-agent", "b": "qa-knowledge", "label": "test", "type": "hook"},
    ]

    gaps1 = find_gaps(tree, synapses)
    gaps2 = find_gaps(tree, synapses)

    # Convert to comparable form
    gaps1_tuples = {(g["node_a"], g["node_b"], g["cat"]) for g in gaps1}
    gaps2_tuples = {(g["node_a"], g["node_b"], g["cat"]) for g in gaps2}

    assert gaps1_tuples == gaps2_tuples, "find_gaps should be idempotent"


def test_to_inbox_item_deterministic_on_reversed_pair():
    """Key should be deterministic regardless of pair order in finding."""
    from category_pass import Finding

    # Create same finding with nodes in different order
    finding1: Finding = {
        "kind": "category-match",
        "cat": "skill",
        "node_a": "creative",
        "node_b": "qa-agent",
        "reason": "test",
    }
    finding2: Finding = {
        "kind": "category-match",
        "cat": "skill",
        "node_a": "qa-agent",
        "node_b": "creative",
        "reason": "test",
    }

    item1 = to_inbox_item(finding1)
    item2 = to_inbox_item(finding2)

    # Both should have the same key (nodes are sorted before hashing)
    assert item1["key"] == item2["key"]


def test_find_gaps_with_duplicate_synapses():
    """Duplicate synapses don't affect gap detection."""
    tree = {
        "id": "root",
        "cat": "root",
        "children": [
            {"id": "node_a", "cat": "type1"},
            {"id": "node_b", "cat": "type1"},
            {"id": "node_c", "cat": "type1"},
        ],
    }
    synapses = [
        {"a": "node_a", "b": "node_b", "label": "edge"},
        {"a": "node_a", "b": "node_b", "label": "edge"},  # Duplicate
    ]

    gaps = find_gaps(tree, synapses)

    # (node_a, node_b) have direct edge (even duplicated), so excluded
    # (node_a, node_c) and (node_b, node_c) should be gaps
    pair_tuples = {(g["node_a"], g["node_b"]) for g in gaps}
    pair_tuples_norm = {(a, b) if a < b else (b, a) for a, b in pair_tuples}

    assert len(pair_tuples_norm) == 2
    assert tuple(sorted(["node_a", "node_b"])) not in pair_tuples_norm


if __name__ == "__main__":
    # Run tests manually
    test_walk_nodes_empty_tree()
    print("✓ test_walk_nodes_empty_tree")

    test_walk_nodes_flatten_nested()
    print("✓ test_walk_nodes_flatten_nested")

    test_walk_nodes_skip_missing_id_or_cat()
    print("✓ test_walk_nodes_skip_missing_id_or_cat")

    test_group_by_category_basic()
    print("✓ test_group_by_category_basic")

    test_group_by_category_empty()
    print("✓ test_group_by_category_empty")

    test_is_related_ancestor_forward()
    print("✓ test_is_related_ancestor_forward")

    test_is_related_ancestor_backward()
    print("✓ test_is_related_ancestor_backward")

    test_is_related_no_ancestor()
    print("✓ test_is_related_no_ancestor")

    test_is_related_sibling()
    print("✓ test_is_related_sibling")

    test_find_gaps_no_edges_same_category()
    print("✓ test_find_gaps_no_edges_same_category")

    test_find_gaps_skip_ancestor_pairs()
    print("✓ test_find_gaps_skip_ancestor_pairs")

    test_find_gaps_ancestor_through_uncategorized_node()
    print("✓ test_find_gaps_ancestor_through_uncategorized_node")

    test_find_gaps_with_one_direct_edge()
    print("✓ test_find_gaps_with_one_direct_edge")

    test_find_gaps_multi_category()
    print("✓ test_find_gaps_multi_category")

    test_find_gaps_empty_tree()
    print("✓ test_find_gaps_empty_tree")

    test_to_inbox_item_proper_format()
    print("✓ test_to_inbox_item_proper_format")

    test_to_inbox_item_key_deterministic()
    print("✓ test_to_inbox_item_key_deterministic")

    test_find_gaps_cross_category_excluded()
    print("✓ test_find_gaps_cross_category_excluded")

    test_find_gaps_malformed_synapse()
    print("✓ test_find_gaps_malformed_synapse")

    test_find_gaps_large_input()
    print("✓ test_find_gaps_large_input")

    test_find_gaps_idempotency()
    print("✓ test_find_gaps_idempotency")

    test_to_inbox_item_deterministic_on_reversed_pair()
    print("✓ test_to_inbox_item_deterministic_on_reversed_pair")

    test_find_gaps_with_duplicate_synapses()
    print("✓ test_find_gaps_with_duplicate_synapses")

    print("\nAll 23 tests passed!")


# ── main(): exit status follows the design (non-zero only on a top-level failure) ──

import pytest  # noqa: E402
import category_pass as cp  # noqa: E402

TREE = {"tree": {"id": "root", "children": [{"id": "x", "cat": "util"}, {"id": "y", "cat": "util"}]},
        "synapses": []}


@pytest.fixture
def tree_file(tmp_path, monkeypatch):
    path = tmp_path / "tree-data.json"
    path.write_text(json.dumps(TREE))
    monkeypatch.setattr(cp, "TREE_DATA_PATH", path)
    return path


def test_main_writes_the_gaps_and_exits_zero(tree_file, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(cp.inbox, "add_many", lambda pile, items: calls.append((pile, items)) or
                        {"added": len(items), "already_there": 0, "problems": []})
    cp.main()
    (pile, items), = calls
    assert pile == "brain-map-gaps" and [i["fields"]["node_a"] + i["fields"]["node_b"] for i in items] == ["xy"]
    out = capsys.readouterr().out
    assert "Found 1 category-match gap(s)" in out and "Added: 1" in out and "Problems" not in out


def test_per_item_problems_are_reported_but_never_fatal(tree_file, monkeypatch, capsys):
    monkeypatch.setattr(cp.inbox, "add_many", lambda pile, items: {
        "added": 0, "already_there": 0, "problems": [{"entry": 0, "error": "title too long"}]})
    cp.main()  # no SystemExit: add_many's per-item problems don't fail the run
    out = capsys.readouterr().out
    assert "Problems: 1" in out and "Entry 0: title too long" in out


@pytest.mark.parametrize("exc", [OSError("read-only"), None])
def test_a_top_level_inbox_failure_exits_one(tree_file, monkeypatch, capsys, exc):
    err = exc or cp.inbox.InboxError("pile is a symlink")

    def fail(pile, items):
        raise err
    monkeypatch.setattr(cp.inbox, "add_many", fail)
    with pytest.raises(SystemExit) as e:
        cp.main()
    assert e.value.code == 1
    assert f"ERROR: {err}" in capsys.readouterr().err


@pytest.mark.parametrize("content, message", [(None, "not found"), ("{oops", "invalid JSON"),
                                              ('{"tree": {}}', "missing required key")])
def test_a_missing_or_broken_tree_file_exits_one_with_a_message(tmp_path, monkeypatch, capsys, content, message):
    path = tmp_path / "tree-data.json"
    if content is not None:
        path.write_text(content)
    monkeypatch.setattr(cp, "TREE_DATA_PATH", path)
    monkeypatch.setattr(cp.inbox, "add_many", lambda *a: pytest.fail("nothing should be written"))
    with pytest.raises(SystemExit) as e:
        cp.main()
    assert e.value.code == 1 and message in capsys.readouterr().err
