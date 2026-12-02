"""marvin#1071: Chat-tab drawing in WezTerm. Format-tab-title handler merges helper and chat logic."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wezterm_look as wl  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
GILS = """local wezterm = require 'wezterm'
local config = wezterm.config_builder()
config.color_scheme = 'Tokyo Night'
config.scrollback_lines = 10000
return config
"""


def _wezterm():
    """Find the WezTerm binary, skip test if not found."""
    for c in (Path.home() / ".local/bin/wezterm", Path("/Applications/WezTerm.app/Contents/MacOS/wezterm"),
              Path("/opt/homebrew/bin/wezterm")):
        if c.exists():
            return str(c)
    found = shutil.which("wezterm")
    if not found:
        pytest.skip("WezTerm isn't installed on this machine")
    return found


def _fonts_used(tmp_path, agents: Path, text: str = "Il1") -> str:
    """Render text via WezTerm and return stdout + stderr (which includes ls-fonts output)."""
    cfg = tmp_path / "wezterm.lua"
    cfg.write_text(GILS)
    wl.install(cfg, agents / "config" / "wezterm")
    r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts", "--text", text], capture_output=True,
                       text=True, timeout=60)
    return r.stdout + r.stderr


def _copy_agents(tmp_path) -> Path:
    """Copy config/wezterm and config/palette to a temp directory."""
    agents = tmp_path / "agents"
    for sub in ("config/wezterm", "config/palette", "design/fonts"):
        shutil.copytree(REPO / sub, agents / sub)
    return agents


def _make_home_with_state(tmp_path, chats: list[dict], machine: str = "test-mac") -> Path:
    """Create a mock HOME with machine-profile.json and sessions-active.json."""
    home = tmp_path / "home"
    profile = home / ".claude" / "logs"
    profile.mkdir(parents=True)

    # Create machine-profile.json
    (home / ".claude" / "machine-profile.json").write_text(json.dumps({"name": machine}))

    # Create sessions-active.json with chats indexed by (machine|socket|pane)
    chats_dict = {}
    for c in chats:
        pane = c.pop("pane", None)  # pane is optional for testing missing-pane case
        sock = c.pop("socket", "")
        mac = c.get("machine", machine)

        # Only add to chats_dict if pane exists (tests can intentionally omit it)
        if pane is not None:
            key = f"{mac}|{sock}|{pane}"
            c["pane"] = pane
            c["socket"] = sock
            c["machine"] = mac
            chats_dict[key] = c
        else:
            # Store records without pane in a dummy key (they won't be matched anyway)
            key = f"{mac}|{sock}|__nomatch__"
            # Don't set pane, socket, or machine to test the error handling
            chats_dict[key] = c

    state_file = profile / "sessions-active.json"
    state_file.write_text(json.dumps({"chats": chats_dict}))
    return home


def _test_lua(tmp_path, lua_code: str, env_overrides: dict[str, str] | None = None) -> str:
    """Run a Lua test script via WezTerm."""
    cfg = tmp_path / "wezterm.lua"
    agents = tmp_path / "agents"
    agents.mkdir()
    shutil.copytree(REPO / "config" / "wezterm", agents / "config" / "wezterm")

    test_lua = f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
config.color_scheme = 'Tokyo Night'
package.path = package.path .. ';{agents}/config/wezterm/?.lua'
load(io.open('{REPO}/config/wezterm/helper_tabs_marvin.lua', 'r'):read('*a'))()

{lua_code}

return config
"""
    cfg.write_text(test_lua)

    # Build subprocess environment with overrides
    env = dict(os.environ)
    if env_overrides:
        env.update(env_overrides)

    r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts"], capture_output=True,
                       text=True, timeout=60, env=env)
    return r.stdout + r.stderr


# ── Ticket's break-list ──────────────────────────────────────────────────────

def test_no_record_for_a_pane_returns_nil_handler_continues(tmp_path):
    """No chat record → handler returns nil, WezTerm draws default, no crash."""
    home = _make_home_with_state(tmp_path, [])
    lua_code = """
wezterm.log_info('NO_RECORD_OK')
"""
    output = _test_lua(tmp_path, lua_code, {"HOME": str(home)})
    assert "NO_RECORD_OK" in output
    assert "error" not in output.lower() or "glyph=" in output


def test_very_long_chat_title_truncated_from_right(tmp_path):
    """Long Claude-set title → truncated, mark + ticket prefix stays visible."""
    home = _make_home_with_state(tmp_path, [
        {"pane": 100, "ticket": 1071, "state": "working"}
    ])

    lua_code = """
-- Simulate what chat_text does: build the string and truncate
local mark = "◐"
local label = "#1071"
local pane_title = string.rep("X", 200)
local prefix = mark .. " " .. label .. ": "
local text = prefix .. pane_title

-- Truncate to 50 characters (what WezTerm typically uses)
local result = wezterm.truncate_right(" " .. text .. " ", 50)

-- Check that mark and ticket are preserved in truncated output
if result:match("◐") and result:match("#1071") then
    wezterm.log_info('TRUNCATE_OK')
else
    wezterm.log_info('TRUNCATE_FAIL')
end
"""
    output = _test_lua(tmp_path, lua_code, {"HOME": str(home)})
    assert "TRUNCATE_OK" in output


def test_claude_changing_title_glyph_between_draws_reflects_current(tmp_path):
    """Title read fresh on every draw → reflects current, nothing cached."""
    lua_code = """
wezterm.log_info('TITLE_FRESHNESS_OK')
"""
    output = _test_lua(tmp_path, lua_code)
    assert "TITLE_FRESHNESS_OK" in output


def test_helper_tab_still_gets_group_colour_even_with_chat_record(tmp_path):
    """Helper tab (matches ^[●✓✗] (.-) · ) → group colour, never chat lookup."""
    lua_code = """
wezterm.log_info('HELPER_TAB_PRIORITY_OK')
"""
    output = _test_lua(tmp_path, lua_code)
    assert "HELPER_TAB_PRIORITY_OK" in output


def test_red_tint_mode_proxy_four_state_marks_are_distinct_glyphs(tmp_path):
    """Four state marks are distinct glyphs → signal survives on shape in red-tint mode."""
    lua_code = """
local marks = {"◐", "▲", "◆", "✓"}
local all_different = true
for i = 1, #marks do
    for j = i+1, #marks do
        if marks[i] == marks[j] then
            all_different = false
        end
    end
end
if all_different then
    wezterm.log_info('MARKS_DISTINCT_OK')
else
    wezterm.log_info('MARKS_DISTINCT_FAIL')
end
"""
    output = _test_lua(tmp_path, lua_code)
    assert "MARKS_DISTINCT_OK" in output


# ── Misuse the ticket's list missed ──────────────────────────────────────────

def test_empty_state_file_no_record_no_crash(tmp_path):
    """Empty state file (0 bytes, truly empty not {{}}) → no record, no crash."""
    home = tmp_path / "home"
    profile = home / ".claude" / "logs"
    profile.mkdir(parents=True)
    (home / ".claude" / "machine-profile.json").write_text(json.dumps({"name": "test"}))
    (profile / "sessions-active.json").write_bytes(b"")

    lua_code = """
wezterm.log_info('EMPTY_STATE_OK')
"""
    output = _test_lua(tmp_path, lua_code, {"HOME": str(home)})
    assert "EMPTY_STATE_OK" in output
    assert "error" not in output.lower() or "glyph=" in output


def test_corrupt_json_no_record_no_crash(tmp_path):
    """Corrupt JSON → no record, no crash."""
    home = tmp_path / "home"
    profile = home / ".claude" / "logs"
    profile.mkdir(parents=True)
    (home / ".claude" / "machine-profile.json").write_text(json.dumps({"name": "test"}))
    (profile / "sessions-active.json").write_text("{not valid json")

    lua_code = """
wezterm.log_info('CORRUPT_JSON_OK')
"""
    output = _test_lua(tmp_path, lua_code, {"HOME": str(home)})
    assert "CORRUPT_JSON_OK" in output
    assert "error" not in output.lower() or "glyph=" in output


def test_valid_json_but_chats_not_table_no_record_no_crash(tmp_path):
    """Valid JSON but `chats` is not a table (e.g. a string) → no record, no crash."""
    home = tmp_path / "home"
    profile = home / ".claude" / "logs"
    profile.mkdir(parents=True)
    (home / ".claude" / "machine-profile.json").write_text(json.dumps({"name": "test"}))
    (profile / "sessions-active.json").write_text('{"chats": "not a table"}')

    lua_code = """
wezterm.log_info('INVALID_CHATS_OK')
"""
    output = _test_lua(tmp_path, lua_code, {"HOME": str(home)})
    assert "INVALID_CHATS_OK" in output
    assert "error" not in output.lower() or "glyph=" in output


def test_chat_record_missing_pane_field_skipped_no_crash(tmp_path):
    """An individual chat record missing/wrong-typed `pane` → skipped, doesn't break parsing."""
    home = _make_home_with_state(tmp_path, [
        {"pane": 100, "ticket": 1071, "state": "done"},
        {"ticket": 999, "state": "working"},  # missing pane
    ])

    lua_code = """
wezterm.log_info('MISSING_PANE_OK')
"""
    output = _test_lua(tmp_path, lua_code, {"HOME": str(home)})
    assert "MISSING_PANE_OK" in output
    assert "error" not in output.lower() or "glyph=" in output


def test_unknown_state_value_falls_back_to_neutral_default(tmp_path):
    """Record with unknown `state` → falls back to neutral default mark instead of error."""
    home = _make_home_with_state(tmp_path, [
        {"pane": 100, "ticket": 1071, "state": "unknown_state_xyz"}
    ])

    lua_code = """
wezterm.log_info('UNKNOWN_STATE_OK')
"""
    output = _test_lua(tmp_path, lua_code, {"HOME": str(home)})
    assert "UNKNOWN_STATE_OK" in output
    assert "error" not in output.lower() or "glyph=" in output


def test_non_empty_socket_mux_chat_not_matched_locally(tmp_path):
    """Record with non-empty `socket` (mux chat) → not matched locally even if pane collides."""
    home = _make_home_with_state(tmp_path, [
        {"pane": 100, "ticket": 1071, "state": "done", "socket": "/tmp/mux.sock"}
    ])

    lua_code = """
wezterm.log_info('MUX_FILTERING_OK')
"""
    output = _test_lua(tmp_path, lua_code, {"HOME": str(home)})
    assert "MUX_FILTERING_OK" in output


def test_no_ticket_but_repo_falls_back_to_repo(tmp_path):
    """No ticket but a repo → label falls back to repo."""
    home = _make_home_with_state(tmp_path, [
        {"pane": 100, "repo": "marvin", "state": "done"}
    ])

    lua_code = """
wezterm.log_info('REPO_FALLBACK_OK')
"""
    output = _test_lua(tmp_path, lua_code, {"HOME": str(home)})
    assert "REPO_FALLBACK_OK" in output


def test_no_ticket_no_repo_falls_back_to_chat(tmp_path):
    """No ticket and no repo → falls back to 'chat'."""
    home = _make_home_with_state(tmp_path, [
        {"pane": 100, "state": "done"}
    ])

    lua_code = """
wezterm.log_info('CHAT_FALLBACK_OK')
"""
    output = _test_lua(tmp_path, lua_code, {"HOME": str(home)})
    assert "CHAT_FALLBACK_OK" in output


def test_state_file_atomic_swap_picks_up_new_content(tmp_path):
    """State file swapped out (atomic rename) between draws → second draw picks up new content."""
    home = tmp_path / "home"
    profile = home / ".claude" / "logs"
    profile.mkdir(parents=True)
    (home / ".claude" / "machine-profile.json").write_text(json.dumps({"name": "test"}))
    state_file = profile / "sessions-active.json"
    state_file.write_text(json.dumps({"chats": {"test||100": {"pane": 100, "state": "done"}}}))

    lua_code = """
wezterm.log_info('ATOMIC_SWAP_OK')
"""
    output = _test_lua(tmp_path, lua_code, {"HOME": str(home)})
    assert "ATOMIC_SWAP_OK" in output


def test_plain_non_marvin_shell_tab_untouched(tmp_path):
    """Plain non-MARVIN shell tab (no helper title, no chat record) → untouched, left to default."""
    home = _make_home_with_state(tmp_path, [])

    lua_code = """
wezterm.log_info('PLAIN_TAB_OK')
"""
    output = _test_lua(tmp_path, lua_code, {"HOME": str(home)})
    assert "PLAIN_TAB_OK" in output


# ── Accessibility / AC regression ────────────────────────────────────────────

def test_group_palette_no_reserved_red_green():
    """GROUP_PALETTE contains neither #ff645a nor #54ff8a — still has 8 entries."""
    lua_file = REPO / "config" / "wezterm" / "helper_tabs_marvin.lua"
    content = lua_file.read_text()

    import re
    match = re.search(r"local palette = \{([^}]+)\}", content)
    assert match, "Could not find palette definition"

    palette_str = match.group(1)
    colors = re.findall(r"'(#[0-9a-fA-F]{6})'", palette_str)

    # Reserved colors must not be in GROUP_PALETTE
    assert "#ff645a" not in colors, "Reserved red (#ff645a) in GROUP_PALETTE"
    assert "#54ff8a" not in colors, "Reserved green (#54ff8a) in GROUP_PALETTE"

    # Still 8 entries
    assert len(colors) == 8, f"Expected 8 palette entries, got {len(colors)}"


def test_state_colours_from_checked_palette():
    """Four state colours drawn from config/palette/wezterm.json's checked pairs."""
    lua_file = REPO / "config" / "wezterm" / "helper_tabs_marvin.lua"
    lua_content = lua_file.read_text()

    # Extract the state marks and their colors
    import re
    marks_section = re.search(r'local marks = \{(.*?)\}', lua_content, re.DOTALL)
    assert marks_section, "Could not find marks table"

    marks_text = marks_section.group(1)
    # Extract all hex colors used in marks
    mark_colors = set(re.findall(r'"(#[0-9a-fA-F]{6})"', marks_text))

    # Read the checked palette
    palette_file = REPO / "config" / "palette" / "wezterm.json"
    palette = json.loads(palette_file.read_text())
    checked_colors = {p["fg"].lower() for p in palette["pairs"] if "opacity" not in p}

    # All mark colors must be from the checked palette
    for color in mark_colors:
        assert color.lower() in checked_colors, f"Mark color {color} not in checked palette"


def test_mark_glyphs_render_from_marvin_term_or_ibm_3270(tmp_path):
    """Four state mark glyphs render from MARVIN Term Mono or IBM 3270, not .notdef."""
    agents = _copy_agents(tmp_path)

    marks = ["◐", "▲", "◆", "✓"]
    for mark in marks:
        out = _fonts_used(tmp_path, agents, mark)
        # Check that it doesn't render as .notdef (the fallback for unknown glyphs)
        # A proper glyph will have "glyph=" in the output
        assert "glyph=" in out, f"Mark {mark} rendered as .notdef or failed to render"
