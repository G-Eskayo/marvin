"""Tests for tool_coverage.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_tool_coverage.py -v
"""
from __future__ import annotations
import ast
import json
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import tool_coverage as tc  # noqa: E402


# ── Test 11: Duplicate tool declarations merge ──

def test_declared_tools_merges_locations_for_same_tool(tmp_path):
    """When the same tool is declared in multiple files, locations are merged into one list."""
    test1 = tmp_path / "test_a.py"
    test1.write_text("""
import pytest
@pytest.mark.requires_tool("rg")
def test_something(): pass
""")

    test2 = tmp_path / "test_b.py"
    test2.write_text("""
import pytest
@pytest.mark.requires_tool("rg")
def test_another(): pass
""")

    declared = tc.declared_tools(tmp_path)

    assert "rg" in declared
    assert len(declared["rg"]) == 2
    assert any("test_a.py" in loc for loc in declared["rg"])
    assert any("test_b.py" in loc for loc in declared["rg"])


# ── Test 12: Unreachable machine marked with "known": False ──

def test_everywhere_marks_unreachable_machine_as_unknown(monkeypatch, tmp_path):
    """When SSH to a remote machine times out, that machine is returned with known=False."""
    def failing_remote(host):
        return None  # Simulate SSH timeout/failure

    monkeypatch.setattr(tc, "_macs", lambda: [{"id": "unreachable"}])
    result = tc.everywhere(macs=["unreachable"], remote=failing_remote)

    unreachable = [m for m in result if m["machine"] == "unreachable"]
    assert len(unreachable) == 1
    assert unreachable[0]["known"] is False
    assert "error" in unreachable[0]


# ── Test 13: Malformed declarations don't crash ──

def test_declared_tools_handles_empty_decorator_gracefully(tmp_path):
    """An @pytest.mark.requires_tool() with no args is skipped, not a crash."""
    test_file = tmp_path / "test_malformed.py"
    test_file.write_text("""
import pytest
@pytest.mark.requires_tool()
def test_broken(): pass

@pytest.mark.requires_tool("good_tool")
def test_good(): pass
""")

    declared = tc.declared_tools(tmp_path)

    # Should have the good one, not crash on the bad one
    assert "good_tool" in declared
    # The broken one is skipped, so no None or error entry
    assert None not in declared


def test_declared_tools_handles_huge_repo_efficiently(tmp_path, monkeypatch):
    """Scanning hundreds of test files completes within reason (no hanging)."""
    # Create many test files
    for i in range(50):
        test_file = tmp_path / f"test_{i}.py"
        test_file.write_text(f"""
import pytest
@pytest.mark.requires_tool("tool_{i % 5}")
def test_{i}(): pass
""")

    import time
    start = time.time()
    declared = tc.declared_tools(tmp_path)
    elapsed = time.time() - start

    # Should complete in under 5 seconds (even on slow machines)
    assert elapsed < 5.0
    # Should have discovered the tools
    assert len(declared) > 0


# ── Test 14: Indirection resolution ──

def test_declared_tools_resolves_named_bindings(tmp_path):
    """needs_node = pytest.mark.requires_tool("node") bound to a name, applied as @needs_node decorator."""
    test_file = tmp_path / "test_indirect.py"
    test_file.write_text("""
import pytest
needs_node = pytest.mark.requires_tool("node")

@needs_node
def test_with_node(): pass
""")

    declared = tc.declared_tools(tmp_path)

    assert "node" in declared
    assert any("test_indirect.py" in loc for loc in declared["node"])


# ── Test 15: Dependency failures don't crash ──

def test_local_handles_shutil_which_error_gracefully(monkeypatch, tmp_path):
    """If shutil.which fails for a tool, it's reported as 'found': False, not a crash."""
    def failing_which(tool):
        raise OSError("simulated error")

    monkeypatch.setattr("shutil.which", failing_which)

    declared = {"rg": ["test_a.py:1"], "node": ["test_b.py:2"]}
    result = tc.local(declared)

    # Should not crash, should report all tools as not found
    assert "rg" in result["tools"]
    assert result["tools"]["rg"]["found"] is False
    assert "node" in result["tools"]
    assert result["tools"]["node"]["found"] is False


def test_everywhere_continues_after_remote_json_parse_error(monkeypatch):
    """If a remote machine returns malformed JSON, that machine is marked unknown, others unaffected."""
    def mock_remote(host):
        if host == "broken":
            return "not valid json {{"
        return json.dumps({"machine": host, "tools": {"rg": {"found": True}}})

    monkeypatch.setattr(tc, "_macs", lambda: [{"id": "good"}, {"id": "broken"}])
    result = tc.everywhere(macs=["good", "broken"], remote=mock_remote)

    broken_machines = [m for m in result if m["machine"] == "broken"]
    assert len(broken_machines) == 1
    assert broken_machines[0]["known"] is False

    # Good machine is still there
    good_machines = [m for m in result if m["machine"] == "good"]
    assert len(good_machines) == 1


# ── Test 16: Typo in marker name doesn't get matched ──

def test_declared_tools_ignores_misspelled_marker_name(tmp_path):
    """@pytest.mark.require_tool (no 's') doesn't match @pytest.mark.requires_tool, stays undeclared."""
    test_file = tmp_path / "test_typo.py"
    test_file.write_text("""
import pytest
@pytest.mark.require_tool("rg")  # Typo: missing 's'
def test_typo(): pass

@pytest.mark.requires_tool("rg")  # Correct
def test_correct(): pass
""")

    declared = tc.declared_tools(tmp_path)

    # Should only have one "rg" entry (from the correct decorator)
    # The typo doesn't get matched as a requires_tool
    assert declared.get("rg")
    # Both lines shouldn't be there (one is a typo that shouldn't match)
    assert len(declared["rg"]) == 1  # Only the correct one


# ── Test: Module-level pytestmark with list ──

def test_declared_tools_handles_module_level_pytestmark_list(tmp_path):
    """pytestmark = [..., pytest.mark.requires_tool("rg"), ...] is recognized."""
    test_file = tmp_path / "test_pytestmark.py"
    test_file.write_text("""
import pytest
pytestmark = [
    pytest.mark.skip,
    pytest.mark.requires_tool("rg"),
    pytest.mark.requires_tool("node"),
]
def test_something(): pass
""")

    declared = tc.declared_tools(tmp_path)

    assert "rg" in declared
    assert "node" in declared


# ── Test: rows() output shape ──

def test_rows_outputs_health_card_shaped_dicts(tmp_path, monkeypatch):
    """rows() returns a list of dicts with the shape expected by health_checks."""
    per = [
        {
            "machine": "mini",
            "known": True,
            "tools": {
                "rg": {"found": True},
                "node": {"found": False},
            },
        },
    ]

    monkeypatch.setattr(tc, "declared_tools", lambda root=None: {"rg": ["test_a.py:1"], "node": ["test_b.py:2"]})

    result = tc.rows(per)

    assert len(result) >= 1
    card = result[0]
    assert "id" in card
    assert "label" in card
    assert "severity" in card
    assert "detail" in card
    assert "value" in card

    # Severity should be yellow (node is missing)
    assert card["severity"] == "yellow"
    assert "node" in card["detail"]


def test_rows_no_tools_declared_says_so(tmp_path, monkeypatch):
    """When no tools are declared, the card says so cleanly."""
    per = [{"machine": "mini", "known": True, "tools": {}}]

    monkeypatch.setattr(tc, "declared_tools", lambda root=None: {})

    result = tc.rows(per)

    assert len(result) >= 1
    assert "No tools declared" in result[0]["detail"]
    assert result[0]["severity"] == "green"


def test_rows_all_tools_found_is_green(monkeypatch):
    """When all declared tools are found on a machine, the card is green."""
    per = [
        {
            "machine": "mini",
            "known": True,
            "tools": {
                "rg": {"found": True},
                "node": {"found": True},
            },
        },
    ]

    monkeypatch.setattr(tc, "declared_tools", lambda root=None: {"rg": ["test_a.py:1"], "node": ["test_b.py:2"]})

    result = tc.rows(per)

    card = result[0]
    assert card["severity"] == "green"
    assert "All" in card["detail"]


def test_rows_unreachable_machine_is_yellow(monkeypatch):
    """When a machine is unreachable, its card is yellow."""
    per = [
        {
            "machine": "laptop",
            "known": False,
            "error": "SSH timeout",
        },
    ]

    monkeypatch.setattr(tc, "declared_tools", lambda root=None: {"rg": ["test_a.py:1"]})

    result = tc.rows(per)

    card = result[0]
    assert card["severity"] == "yellow"
    assert "SSH timeout" in card["detail"]
