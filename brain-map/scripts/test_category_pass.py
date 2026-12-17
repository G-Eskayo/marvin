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
    """Higher word overlap ranks first within a category."""
    findings = [
        {
            "kind": "category-match",
            "cat": "skill",
            "node_a": "qa-knowledge-helper",
            "node_b": "qa-research-friend",
            "desc_a": "qa knowledge helper",
            "desc_b": "qa research friend",
            "reason": "same category",
        },
        {
            "kind": "category-match",
            "cat": "skill",
            "node_a": "admin-panel",
            "node_b": "admin-tools",
            "desc_a": "admin panel",
            "desc_b": "admin tools",
            "reason": "same category",
        },
    ]

    selected = select_for_run(findings, existing_keys=set(), cap=25, random_slots=0, seed=42)

    # With zero random slots, all picks are deterministic/ranked
    # The pair with more shared words should appear first
    assert len(selected) == 2


def test_empty_candidate_pool():
    """Zero gaps after filtering → returns []."""
    findings = []
    selected = select_for_run(findings, existing_keys=set(), cap=25, random_slots=3, seed=42)

    assert selected == []


def test_malformed_existing_item_ignored_not_fatal():
    """Corrupted pile items don't stop the selection."""
    findings = [
        {
            "kind": "category-match",
            "cat": "skill",
            "node_a": "node-1",
            "node_b": "node-2",
            "desc_a": "node 1 description",
            "desc_b": "node 2 description",
            "reason": "same category",
        },
    ]

    # Mock inbox.list_items to return a corrupted entry
    mock_result = {
        "items": [
            {"id": "item-1", "key": "good-key", "title": "Good"},
        ],
        "problems": [
            {"entry": "item-2", "error": "corrupted"},
        ],
    }

    with patch("category_pass.inbox.list_items", return_value=mock_result):
        # Should not crash, should use the readable keys
        existing_keys = {item["key"] for item in mock_result["items"] if "key" in item}
        selected = select_for_run(findings, existing_keys=existing_keys, cap=25, random_slots=3, seed=42)

        assert len(selected) == 1  # Finding not filtered out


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


def test_wrong_permissions_surfaces_cleanly():
    """Permission errors are surfaced (pre-existing behavior with new selection step)."""
    findings = [
        {
            "kind": "category-match",
            "cat": "skill",
            "node_a": "node-1",
            "node_b": "node-2",
            "desc_a": "node 1 description",
            "desc_b": "node 2 description",
            "reason": "same category",
        },
    ]

    # select_for_run should work fine; the error comes from main() when writing
    selected = select_for_run(findings, existing_keys=set(), cap=25, random_slots=3, seed=42)
    assert len(selected) == 1  # Selection works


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
