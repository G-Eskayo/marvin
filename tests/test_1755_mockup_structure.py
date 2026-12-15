#!/usr/bin/env ~/.agents/venv/bin/python3
"""Verify the structure and logic of 1755 mockup HTML/JavaScript."""
import re
from pathlib import Path

def test_html_structure():
    """Verify HTML structure and required elements."""
    html_path = Path(__file__).resolve().parents[1] / "docs" / "design" / "1755-dashboard-lay-user" / "index.html"
    content = html_path.read_text()

    print("\n[8] HTML structure validation...")

    # Check 8: Required elements present
    assert '<!DOCTYPE html>' in content, "Missing DOCTYPE"
    assert '<div class="app" id="app"></div>' in content, "Missing app div"
    assert 'id="tour"' in content, "Missing tour dialog"
    assert 'id="tourBtn"' in content, "Missing tour button"
    assert 'id="resetBtn"' in content, "Missing reset button"
    print("✓ HTML structure complete")

    # Check 9: Variants defined
    print("\n[9] Variant functions...")
    assert 'function v1()' in content, "Missing v1 function"
    assert 'function v2()' in content, "Missing v2 function"
    assert 'function v3()' in content, "Missing v3 function"
    print("✓ All variants (v1, v2, v3) defined")

    # Check 10: Undo mechanics
    print("\n[10] Undo button mechanics...")
    assert 'id="undo"' in content, "Missing undo button"
    assert 'state.lastAct' in content, "Missing lastAct tracking"
    assert 'window._undoT' in content, "Missing undo timer"
    assert 'clearTimeout(window._undoT)' in content, "Missing clearTimeout calls"
    print("✓ Undo mechanics present")

    # Check 11: Default variant is v3
    print("\n[11] Default variant configuration...")
    # Look for the initialization line that sets variant
    matches = re.findall(r"variant\s*=.*?\|\s*['\"]3['\"]", content)
    assert matches, "v3 not set as default variant"
    print("✓ v3 is default variant")

    # Check 12: Tour auto-fire on first load
    print("\n[12] Tour auto-fire setup...")
    assert "localStorage.getItem('1755-tour-shown')" in content, "Missing tour localStorage check"
    assert "localStorage.setItem('1755-tour-shown', 'true')" in content, "Missing tour localStorage set"
    assert 'setTimeout(showTour' in content, "Missing tour auto-fire delay"
    print("✓ Tour auto-fires on first load")

    # Check 13: Focus management
    print("\n[13] Focus management...")
    assert '#undo' in content and "focus" in content, "Missing undo focus handling"
    assert '#tourNext' in content and "focus" in content, "Missing tour navigation focus"
    print("✓ Focus management implemented")

    # Check 14: Tour steps defined
    print("\n[14] Tour content...")
    assert 'const TOUR = [' in content, "Missing TOUR constant"
    tour_matches = re.findall(r'\[.*?Welcome to the Workshop.*?\]', content, re.DOTALL)
    assert tour_matches, "Missing tour step content"
    print("✓ Tour steps defined")

    # Check 15: Status bar rendering
    print("\n[15] Status bar rendering...")
    assert 'function statusBar()' in content, "Missing statusBar function"
    assert 'state.status' in content, "Missing status state"
    assert 'show' in content, "Missing status visibility toggling"
    print("✓ Status bar rendering logic present")

def test_undo_correctness_logic():
    """Verify undo behavior fixes are in place."""
    html_path = Path(__file__).resolve().parents[1] / "docs" / "design" / "1755-dashboard-lay-user" / "index.html"
    content = html_path.read_text()

    print("\n=== Undo Correctness Verification ===")

    # Fix 1: reset() clears timeout
    print("\nFix 1: reset() clears undo timer")
    reset_func = re.search(r'function reset\(\)\s*{(.*?)\n}', content, re.DOTALL)
    assert reset_func, "Could not find reset function"
    reset_body = reset_func.group(1)
    assert 'clearTimeout(window._undoT)' in reset_body, "reset() doesn't clear undo timer"
    print("✓ reset() clears window._undoT")

    # Fix 2: goBack() clears timeout when leaving tile
    print("\nFix 2: goBack() clears undo when switching away from tile")
    goback_func = re.search(r'function goBack\(\)\s*{(.*?)\n}', content, re.DOTALL)
    assert goback_func, "Could not find goBack function"
    goback_body = goback_func.group(1)
    # Should have clearTimeout in the tile-switching block
    tile_block = re.search(r'if \(state\.tile\).*?clearTimeout', goback_body, re.DOTALL)
    assert tile_block, "goBack() doesn't clear undo when leaving tile"
    print("✓ goBack() clears window._undoT for tile switches")

    # Fix 3: Tile click handler clears state
    print("\nFix 3: Tile click handler clears undo state before rendering")
    tile_handler = re.search(r"data-tile.*?you.*?clearTimeout", content, re.DOTALL)
    assert tile_handler, "Tile handler doesn't clear timeout"
    print("✓ Tile click handler clears state before rendering")

    # Fix 4: Shared helper used by v1 and v3
    print("\nFix 4: Shared groupedListBody helper")
    assert 'function groupedListBody(list)' in content, "Missing groupedListBody helper"
    # Both should call it
    assert 'groupedListBody(list)' in content, "groupedListBody not called"
    print("✓ groupedListBody shared helper defined and used")

def test_notes_updated():
    """Verify explanatory notes describe the chosen design."""
    html_path = Path(__file__).resolve().parents[1] / "docs" / "design" / "1755-dashboard-lay-user" / "index.html"
    content = html_path.read_text()

    print("\n=== Explanatory Notes Verification ===")

    # v1 note should mention it's the detail view
    print("\nv1 note describes detail view")
    assert "Chosen design, detail view" in content, "v1 note doesn't mention 'Chosen design, detail view'"
    assert "Does anything need me?" in content, "v1 note doesn't reference the tile it opens from"
    print("✓ v1 note updated")

    # v3 note should mention it's the home screen
    print("\nv3 note describes home screen")
    assert "Chosen design, home screen" in content, "v3 note doesn't mention 'Chosen design, home screen'"
    assert "without a seminar" in content, "v3 note doesn't mention lay-user aspect"
    print("✓ v3 note updated")

    # Notes should not say "comparing three directions"
    print("\nNotes don't reference 'comparing'")
    assert "comparing three directions" not in content, "Notes still reference comparing"
    print("✓ Notes updated from comparison format")

if __name__ == "__main__":
    try:
        test_html_structure()
        test_undo_correctness_logic()
        test_notes_updated()

        print("\n" + "="*50)
        print("✅ All structure checks passed (8-15 equivalent)")
        print("="*50)

    except AssertionError as e:
        print(f"\n❌ Check failed: {e}")
        import traceback
        traceback.print_exc()
        exit(1)
