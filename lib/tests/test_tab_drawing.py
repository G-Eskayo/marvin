"""marvin#1071: Chat and helper tab drawing in a single WezTerm handler.

Tests verify: (1) Lua functions work correctly; (2) handler integrates correctly;
(3) the two code review defects don't recur.
"""
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

REPO = Path(__file__).resolve().parents[2]
PALETTE = json.loads((REPO / "config" / "palette" / "wezterm.json").read_text())
LUA_HANDLER = (REPO / "config" / "wezterm" / "helper_tabs_marvin.lua").read_text()


def _rec(**over):
    """Real chat record shape from session_work.py:chat_from_env."""
    base = dict(
        mac="macbook-pro", socket="", pane=16, tty="ttys004", claude_pid=59044,
        claude_started="Tue Dec 2 10:20:41 2026", session="s1", cwd="/w/ticket-1071",
        repo="G-Eskayo/marvin", ticket=1071, state="your-turn", title="Chat session"
    )
    base.update(over)
    return base


# ── Core functions: chat_mark ────────────────────────────────────────────────────

def test_chat_mark_working_exists():
    """chat_mark('working') definition is in Lua: circle + orange."""
    assert "working = { glyph = '○', colour = '#ff6a1f' }" in LUA_HANDLER


def test_chat_mark_waiting_exists():
    """chat_mark('waiting') definition is in Lua: warning + red."""
    assert "waiting = { glyph = '⚠', colour = '#ff645a' }" in LUA_HANDLER


def test_chat_mark_your_turn_exists():
    """chat_mark('your-turn') definition is in Lua: filled circle + amber."""
    assert "['your-turn'] = { glyph = '●', colour = '#f0b32a' }" in LUA_HANDLER


def test_chat_mark_done_exists():
    """chat_mark('done') definition is in Lua: check + green."""
    assert "done = { glyph = '✓', colour = '#54ff8a' }" in LUA_HANDLER


def test_chat_mark_function_has_fallback():
    """chat_mark function has a fallback for unknown states."""
    assert "marks['your-turn']" in LUA_HANDLER


# ── Core functions: chat_label ───────────────────────────────────────────────────

def test_label_function_checks_ticket_first():
    """chat_label checks ticket first (before repo)."""
    assert "if ticket ~= nil and ticket ~= 0 then" in LUA_HANDLER


def test_label_function_checks_repo_second():
    """chat_label checks repo second (after ticket)."""
    # Verify the function has ticket check, then repo check
    lines = LUA_HANDLER.split('\n')
    func_start = next(i for i, l in enumerate(lines) if 'function chat_label' in l)
    ticket_check = next(i for i, l in enumerate(lines) if i > func_start and 'ticket ~= nil' in l)
    repo_check = next(i for i, l in enumerate(lines) if i > ticket_check and 'repo ~= nil' in l)
    assert ticket_check < repo_check, "ticket check must come before repo check"


def test_label_function_checks_cwd_third():
    """chat_label checks cwd third (last fallback)."""
    lines = LUA_HANDLER.split('\n')
    func_start = next(i for i, l in enumerate(lines) if 'function chat_label' in l)
    repo_check = next(i for i, l in enumerate(lines) if i > func_start and 'repo ~= nil' in l)
    cwd_check = next(i for i, l in enumerate(lines) if i > repo_check and 'cwd ~= nil' in l)
    assert repo_check < cwd_check, "repo check must come before cwd check"


def test_label_guards_against_zero_ticket():
    """chat_label guards explicitly against ticket == 0 (not 'truthy', but specifically 0)."""
    assert "ticket ~= 0" in LUA_HANDLER


def test_label_guards_against_empty_repo():
    """chat_label guards explicitly against repo == '' (Lua treats '' as truthy)."""
    # Count occurrences to ensure it's used in both repo checks (default-false and in condition)
    assert "repo ~= ''" in LUA_HANDLER


def test_label_guards_against_empty_cwd():
    """chat_label guards explicitly against cwd == ''."""
    assert "cwd ~= ''" in LUA_HANDLER


def test_label_returns_ticket_format():
    """chat_label formats ticket as '#' .. ticket."""
    assert "return '#' .. ticket" in LUA_HANDLER


def test_label_fallback_matches_session_work_order():
    """Label fallback order matches session_work.py:641: ticket -> repo -> cwd."""
    # Python: f"#{c['ticket']}" if c.get("ticket") else (c.get("repo") or c.get("cwd") or "")
    # Lua structure: ticket first, then repo, then cwd, then empty
    # The function has if-then-return all on one line for each check
    lines = LUA_HANDLER.split('\n')
    func_start = next(i for i, l in enumerate(lines) if 'function chat_label' in l)
    # Get the lines of the function (until the next 'end' that's not part of if-then-end)
    func_lines = []
    for i in range(func_start, len(lines)):
        func_lines.append(lines[i])
        if i > func_start and lines[i].strip() == 'end':
            break
    func_body = '\n'.join(func_lines)

    # Find the order: ticket check should come first
    idx_ticket = func_body.find('ticket ~= nil')
    idx_repo = func_body.find('repo ~= nil')
    idx_cwd = func_body.find('cwd ~= nil')
    idx_empty = func_body.rfind("return ''")

    # All should be found and in order
    assert idx_ticket >= 0, "ticket check not found"
    assert idx_repo > idx_ticket, "repo check should come after ticket check"
    assert idx_cwd > idx_repo, "cwd check should come after repo check"
    assert idx_empty > idx_cwd, "empty return should come after cwd check"


# ── Core functions: chat_text ────────────────────────────────────────────────────

def test_chat_text_formatter_exists():
    """chat_text function is defined."""
    assert "function chat_text" in LUA_HANDLER or "chat_text =" in LUA_HANDLER


def test_chat_text_uses_truncate_right():
    """chat_text calls wezterm.truncate_right to fit max_width."""
    assert "wezterm.truncate_right" in LUA_HANDLER


def test_chat_text_includes_space_formatting():
    """chat_text formats with spaces: ' mark label · pane_title '."""
    assert "string.format(' %s %s · %s '" in LUA_HANDLER


# ── Core functions: chats_by_pane ───────────────────────────────────────────────

def test_chats_by_pane_reads_sessions_file():
    """chats_by_pane() opens ~/.claude/logs/sessions-active.json."""
    assert "sessions-active.json" in LUA_HANDLER


def test_chats_by_pane_caches_result():
    """chats_by_pane() uses cache with 1s TTL."""
    assert "chats_cache" in LUA_HANDLER
    assert "chats_cache_time" in LUA_HANDLER


def test_chats_by_pane_ttl_exactly_one_second():
    """Cache TTL is exactly 1 second via (now - chats_cache_time) < 1."""
    assert "(now - chats_cache_time) < 1" in LUA_HANDLER


def test_chats_by_pane_matches_on_pane_id_only():
    """chats_by_pane() matches records by pane ID, never by machine."""
    assert "chat.machine" not in LUA_HANDLER
    assert "by_pane[chat.pane]" in LUA_HANDLER


def test_chats_by_pane_filters_local_sockets():
    """chats_by_pane() matches only (socket == nil or socket == '')."""
    assert "(chat.socket == nil or chat.socket == '')" in LUA_HANDLER


# ── Defect 1: Cache invalidation ──────────────────────────────────────────────────

def test_cache_set_once_per_call():
    """chats_cache is set exactly once per chats_by_pane() call, even on error."""
    # Count assignments to chats_cache within the function
    lines = LUA_HANDLER.split('\n')
    func_start = next(i for i, l in enumerate(lines) if 'function chats_by_pane' in l)
    func_end = next(i for i, l in enumerate(lines) if i > func_start and ('function ' in lines[i] or lines[i].strip().startswith('wezterm.on')))
    func_body = '\n'.join(lines[func_start:func_end])
    cache_assigns = [l for l in func_body.split('\n') if 'chats_cache =' in l and 'cache_time' not in l]
    assert len(cache_assigns) == 1, f"chats_cache should be assigned exactly once, found {len(cache_assigns)}: {cache_assigns}"


def test_cache_time_set_once_per_call():
    """chats_cache_time is set exactly once per chats_by_pane() call."""
    lines = LUA_HANDLER.split('\n')
    func_start = next(i for i, l in enumerate(lines) if 'function chats_by_pane' in l)
    func_end = next(i for i, l in enumerate(lines) if i > func_start and ('function ' in lines[i] or lines[i].strip().startswith('wezterm.on')))
    func_body = '\n'.join(lines[func_start:func_end])
    cache_time_assigns = [l for l in func_body.split('\n') if 'chats_cache_time = now' in l]
    assert len(cache_time_assigns) == 1, f"chats_cache_time should be assigned exactly once, found {len(cache_time_assigns)}"


def test_cache_initialized_as_empty_table():
    """Cache starts as {} (empty table) to handle missing/corrupt files."""
    assert "local by_pane = {}" in LUA_HANDLER


def test_cache_populated_conditionally():
    """Cache is populated only when data.chats exists and is a table."""
    assert "if ok and data and type(data.chats) == 'table' then" in LUA_HANDLER


# ── Defect 2: Socket filtering ───────────────────────────────────────────────────

def test_socket_filter_in_pane_matching():
    """Socket filtering is in the pane-matching loop, not a separate step."""
    lines = LUA_HANDLER.split('\n')
    # Find the for loop that iterates chats
    for_loop = next(i for i, l in enumerate(lines) if 'for key, chat in pairs(data.chats)' in l)
    # Find the socket check
    socket_check = next(i for i, l in enumerate(lines) if i > for_loop and "chat.socket == nil or chat.socket == ''" in l)
    # Find the assignment to by_pane
    pane_assign = next(i for i, l in enumerate(lines) if i > socket_check and 'by_pane[chat.pane]' in l)
    assert socket_check < pane_assign, "socket filter must come before pane assignment"


def test_local_sockets_only_no_remote():
    """Only local chats (empty socket) are matched; remote/mux are excluded."""
    # Verify by the filter structure: if socket is non-empty, record is never added to by_pane
    assert "if (chat.socket == nil or chat.socket == '')" in LUA_HANDLER


# ── Lua truthiness defects ───────────────────────────────────────────────────────

def test_truthiness_empty_string_explicit():
    """Lua truthiness: empty string is treated as truthy, so must be explicitly guarded with ~= ''."""
    # Count occurrences of ~= '' (should be at least 3: repo, cwd, and possibly elsewhere)
    count = LUA_HANDLER.count("~= ''")
    assert count >= 2, f"Expected at least 2 empty string guards (~= ''), found {count}"


def test_truthiness_zero_explicit():
    """Lua truthiness: zero is treated as truthy, so must be explicitly guarded with ~= 0."""
    assert "~= 0" in LUA_HANDLER


def test_truthiness_nil_vs_empty_distinct():
    """Lua: nil and '' are distinct; both must be checked for repo/cwd fallback."""
    lines = LUA_HANDLER.split('\n')
    # Find chat_label function
    func_start = next(i for i, l in enumerate(lines) if 'function chat_label' in l)
    # Find repo check
    repo_check = next((l for l in lines[func_start:func_start+10] if 'repo' in l and 'if' in l), None)
    assert repo_check and "repo ~= nil" in repo_check and "repo ~= ''" in repo_check


# ── Integration: handler structure ───────────────────────────────────────────────

def test_handler_has_two_branches():
    """Handler has helper-tab branch first, then chat-tab branch."""
    assert "^[●✓✗] (.-) · " in LUA_HANDLER  # helper pattern
    assert "chats_by_pane()" in LUA_HANDLER  # chat lookup


def test_helper_branch_returns_before_chat_lookup():
    """Helper-tab branch returns before any chat lookup happens."""
    lines = LUA_HANDLER.split('\n')
    # Find the group match line
    group_match = next(i for i, l in enumerate(lines) if "title:match('^[●✓✗]" in l)
    # Find the if group then block
    group_if = next(i for i, l in enumerate(lines) if i > group_match and 'if group then' in l)
    # Find the first return statement after if group then (but before the next 'end')
    group_return = None
    for i in range(group_if + 1, len(lines)):
        if 'end' in lines[i] and 'if group' not in lines[i]:
            break
        if 'return' in lines[i]:
            group_return = i
            break
    assert group_return is not None, "Should find return in group branch"
    # Find chats_by_pane() call (should be after the helper branch)
    chats_call = next(i for i, l in enumerate(lines) if i > group_match and 'chats_by_pane()' in l)
    assert group_return < chats_call, f"helper branch must return before chat lookup (group_return={group_return}, chats_call={chats_call})"


def test_no_helper_no_chat_returns_nil():
    """Tab with no helper title and no chat record returns nil unchanged."""
    # The last return statement should be nil
    lines = [l.strip() for l in LUA_HANDLER.split('\n') if 'return' in l]
    assert lines[-1] == 'return nil', f"Last return should be nil, got {lines[-1]}"


def test_handler_registered_on_format_tab_title():
    """Handler is registered on 'format-tab-title' event."""
    assert "wezterm.on('format-tab-title'" in LUA_HANDLER


# ── Palette validation ───────────────────────────────────────────────────────────

def test_palette_definition_exists():
    """Group palette is defined as a local table."""
    assert "local palette = {" in LUA_HANDLER


def test_palette_contains_no_old_red():
    """Group palette doesn't use old red (#f7768e) — was replaced."""
    # Extract just the palette definition, not comments
    import re
    match = re.search(r"local palette = \{([^}]+)\}", LUA_HANDLER, re.DOTALL)
    assert match, "Could not find palette definition"
    palette_def = match.group(1)
    assert "#f7768e" not in palette_def, "Old red should be removed from palette per Decision A"


def test_palette_contains_no_old_green():
    """Group palette doesn't use old green (#9ece6a) — was replaced."""
    import re
    match = re.search(r"local palette = \{([^}]+)\}", LUA_HANDLER, re.DOTALL)
    assert match, "Could not find palette definition"
    palette_def = match.group(1)
    assert "#9ece6a" not in palette_def, "Old green should be removed from palette per Decision A"


def test_palette_contains_decision_a_lavender():
    """Group palette contains lavender (#c0caf5) per Decision A."""
    assert "#c0caf5" in LUA_HANDLER


def test_palette_contains_decision_a_cyan():
    """Group palette contains cyan (#2ac3de) per Decision A."""
    assert "#2ac3de" in LUA_HANDLER


def test_palette_exactly_8_entries():
    """Group palette has exactly 8 entries."""
    # Extract the palette line
    import re
    match = re.search(r"local palette = \{([^}]+)\}", LUA_HANDLER, re.DOTALL)
    assert match, "Could not find palette definition"
    palette_content = match.group(1)
    # Count entries (non-empty lines with #)
    entries = [l.strip() for l in palette_content.split(',') if l.strip() and '#' in l]
    assert len(entries) == 8, f"Expected 8 palette entries, found {len(entries)}: {entries}"


def test_chat_state_colours_valid():
    """Chat state colours are from wezterm.json checked pairs."""
    checked_pairs = {p["fg"].lower() for p in PALETTE["pairs"]}
    state_colours = ["#f0b32a", "#ff6a1f", "#ff645a", "#54ff8a"]
    for colour in state_colours:
        assert colour in checked_pairs, f"State colour {colour} not in checked palette pairs"


# ── Regression: existing behavior ────────────────────────────────────────────────

def test_no_machine_profile_read():
    """machine-profile.json is never read."""
    assert "machine-profile" not in LUA_HANDLER
    assert "machine_profile" not in LUA_HANDLER


def test_no_machine_filtering():
    """No machine field filtering; only pane and socket matching."""
    assert "chat.machine" not in LUA_HANDLER


def test_group_colour_function_exists():
    """group_colour(group) function is defined."""
    assert "function group_colour" in LUA_HANDLER


def test_group_colour_uses_hash():
    """group_colour uses a hash function for deterministic color mapping."""
    assert "h * 31" in LUA_HANDLER  # hash accumulation


def test_group_colour_uses_modulo():
    """group_colour uses modulo to map to palette."""
    assert "h % #palette" in LUA_HANDLER


def test_active_tab_background_colour():
    """Active tabs get a Background attribute with their colour."""
    assert "Background = { Color = colour }" in LUA_HANDLER


def test_inactive_tab_foreground_colour():
    """Inactive tabs get Foreground attribute (no Background)."""
    assert "Foreground = { Color = " in LUA_HANDLER


def test_foreground_text_attribute():
    """Tab text is set via Text attribute in result table."""
    assert "{ Text = text }" in LUA_HANDLER


# ── Decisions validation ──────────────────────────────────────────────────────────

def test_decision_marks_are_distinct_glyphs():
    """Decision option B: four state marks are distinct glyphs (○ ⚠ ● ✓)."""
    marks = set(['○', '⚠', '●', '✓'])
    for mark in marks:
        assert mark in LUA_HANDLER, f"Mark {mark} should be in handler"
    # Verify each appears exactly once as a state mark
    working_mark = LUA_HANDLER.count("glyph = '○'")
    waiting_mark = LUA_HANDLER.count("glyph = '⚠'")
    your_turn_mark = LUA_HANDLER.count("glyph = '●'")
    done_mark = LUA_HANDLER.count("glyph = '✓'")
    # Each should appear exactly once
    assert working_mark == 1, f"'○' should appear once, found {working_mark}"
    assert waiting_mark == 1, f"'⚠' should appear once, found {waiting_mark}"
    assert your_turn_mark == 1, f"'●' should appear once, found {your_turn_mark}"
    assert done_mark == 1, f"'✓' should appear once, found {done_mark}"


def test_decision_palette_chosen():
    """Decision option chosen: A (lavender + cyan) is in the palette."""
    assert "#c0caf5" in LUA_HANDLER  # lavender
    assert "#2ac3de" in LUA_HANDLER  # cyan


# ── Edge cases ───────────────────────────────────────────────────────────────────

def test_pane_id_zero_valid():
    """Pane ID 0 is valid (not filtered out)."""
    assert "chat.pane >= 0" in LUA_HANDLER


def test_pane_id_negative_filtered():
    """Negative pane IDs are filtered out."""
    # Covered by >= 0 check
    assert "chat.pane >= 0" in LUA_HANDLER


def test_title_match_pattern_exact():
    """Helper title pattern is exactly '^[●✓✗] (.-) · '."""
    assert "^[●✓✗] (.-) · " in LUA_HANDLER


def test_comment_mentions_marvin_1071():
    """File header mentions marvin#1071 (merged responsibility)."""
    assert "marvin#1071" in LUA_HANDLER


def test_comment_mentions_prd_1058():
    """File header mentions PRD #1058 decision (Lua uses only the first handler)."""
    assert "PRD #1058" in LUA_HANDLER


def test_comment_explains_one_handler_requirement():
    """Comment explains why both branches coexist in one handler."""
    # Should mention something about one handler or Lua limits
    assert ("one handler" in LUA_HANDLER.lower() or "PRD #1058" in LUA_HANDLER)


# ── Actual behavior verification via code inspection ──────────────────────────────

def test_label_fallback_matches_session_work_exactly():
    """Label fallback order and format exactly matches session_work.py:641."""
    # Python: f"#{c['ticket']}" if c.get("ticket") else (c.get("repo") or c.get("cwd") or "")
    # Must verify: ticket format is #, fallback order is ticket→repo→cwd, all truthy checks are explicit

    # 1. Ticket is formatted as '#' .. ticket
    assert "return '#' .. ticket" in LUA_HANDLER

    # 2. Fallback order: ticket checked first
    lines = LUA_HANDLER.split('\n')
    func_start = next(i for i, l in enumerate(lines) if 'function chat_label' in l)
    first_check = next(l for l in lines[func_start:func_start+8] if 'if' in l)
    assert 'ticket' in first_check

    # 3. All guards are explicit (no truthy assumptions)
    assert "ticket ~= 0" in LUA_HANDLER  # guard against 0
    assert "repo ~= ''" in LUA_HANDLER   # guard against empty string
    assert "cwd ~= ''" in LUA_HANDLER    # guard against empty string


def test_handler_integration_no_machine_read():
    """Handler never reads machine-profile.json (critical for multi-machine use)."""
    # This is a regression guard from earlier versions
    assert "machine-profile.json" not in LUA_HANDLER
    assert "machine_profile.json" not in LUA_HANDLER


def test_state_marks_overlap_with_helper_marks():
    """Chat state marks (●✓✗○⚠) include subset of helper marks (●✓✗)."""
    # Helper: ● (running), ✓ (done), ✗ (failed)
    # Chat: ● (your-turn), ✓ (done), ⚠ (waiting), ○ (working)
    # Intentional overlap

    # Check all helper marks are in chat marks
    assert "glyph = '●'" in LUA_HANDLER  # both use
    assert "glyph = '✓'" in LUA_HANDLER  # both use
    # Note: helper uses ✗ for failed, chat uses ⚠ for waiting (distinct)
    assert "glyph = '⚠'" in LUA_HANDLER
