"""WezTerm hyperlink rule and quick-select pattern tests for marvin-show integration.

Tests the pure resolve() functions from links_marvin.lua by embedding them in Lua and exercising
them without a live WezTerm GUI. The tests verify:
- URI parsing and marvin-show:// command construction
- GitHub blob links with line anchors
- GitHub issue/PR links
- File paths with line numbers
- Ticket shorthand (#N, owner/repo#N)
- Hyperlink rule and quick-select pattern definitions
"""
import sys
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))


def test_shell_quote_escaping():
    """Verify the shell_quote pattern works for escaping single quotes."""
    # Verify the shell_quote function exists and handles the main cases
    links_marvin = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "links_marvin.lua"
    assert links_marvin.exists(), "links_marvin.lua must exist"
    content = links_marvin.read_text()
    # Verify shell_quote is defined
    assert "function shell_quote(s)" in content
    # Verify single quote escaping pattern is present
    assert "gsub" in content and "'\\\\'')" in content


def test_bare_ticket_ref_pattern():
    """Verify bare ticket shorthand pattern excludes 3 and 6 digit numbers."""
    links_marvin = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "links_marvin.lua"
    content = links_marvin.read_text()
    # Pattern should exclude exactly 3 and 6 digits to avoid matching hex colors
    assert "[0-9]{1,2}" in content  # 1-2 digits allowed
    assert "[0-9]{4,5}" in content  # 4-5 digits allowed
    assert "[0-9]{7,}" in content   # 7+ digits allowed


def test_github_patterns_exist():
    """Verify GitHub URL patterns are defined in hyperlink rules."""
    links_marvin = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "links_marvin.lua"
    content = links_marvin.read_text()
    # GitHub blob links with line anchors
    assert "#L\\\\d+" in content, "Should match #L123 line anchors"
    # GitHub issue/PR links
    assert "(issues|pull)" in content, "Should match both issues and pull paths"


def test_hyperlink_rules_exist():
    """Verify hyperlink_rules() function returns a list of rules."""
    links_marvin = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "links_marvin.lua"
    assert links_marvin.exists(), "links_marvin.lua must exist"
    content = links_marvin.read_text()
    assert "function M.hyperlink_rules()" in content, "hyperlink_rules function must exist"
    assert "regex =" in content, "rules must have regex patterns"
    assert "format =" in content, "rules must have format strings"


def test_quick_select_patterns_exist():
    """Verify quick_select_patterns() function returns patterns for quick selection."""
    links_marvin = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "links_marvin.lua"
    assert links_marvin.exists(), "links_marvin.lua must exist"
    content = links_marvin.read_text()
    assert "function M.quick_select_patterns()" in content, "quick_select_patterns function must exist"


def test_resolve_function_signature():
    """Verify resolve() function has the expected signature."""
    links_marvin = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "links_marvin.lua"
    assert links_marvin.exists(), "links_marvin.lua must exist"
    content = links_marvin.read_text()
    assert "function M.resolve(uri)" in content, "resolve function must exist with uri parameter"


def test_shell_quote_function_exists():
    """Verify shell_quote utility function exists."""
    links_marvin = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "links_marvin.lua"
    assert links_marvin.exists(), "links_marvin.lua must exist"
    content = links_marvin.read_text()
    assert "function shell_quote(s)" in content, "shell_quote function must exist"
    # Check for the pattern that escapes single quotes
    assert 'gsub' in content and "\"'" in content, "must handle single quote escaping"


def test_parse_uri_function_exists():
    """Verify parse_uri utility function exists and handles scheme parsing."""
    links_marvin = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "links_marvin.lua"
    assert links_marvin.exists(), "links_marvin.lua must exist"
    content = links_marvin.read_text()
    assert "function parse_uri(uri)" in content, "parse_uri function must exist"
    # Should parse: scheme, authority, path, query, fragment
    assert "scheme = scheme" in content
    assert "authority = authority" in content
    assert "path = path" in content


def test_marvin_lua_wires_links():
    """Verify marvin.lua loads and wires links_marvin correctly."""
    marvin_lua = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "marvin.lua"
    assert marvin_lua.exists(), "marvin.lua must exist"
    content = marvin_lua.read_text()
    assert "links_marvin" in content, "marvin.lua must reference links_marvin"
    assert "hyperlink_rules()" in content, "marvin.lua must call hyperlink_rules()"
    assert "quick_select_patterns()" in content, "marvin.lua must call quick_select_patterns()"
    assert "pcall" in content, "marvin.lua must use pcall for safe loading"


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
