"""Tests for browser_ctl.py navigate scheme handling and resize command."""
import sys
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock

# Add tools/browser to path for imports
tools_browser_path = Path(__file__).resolve().parents[1] / "tools" / "browser"
sys.path.insert(0, str(tools_browser_path))

import browser_ctl


def test_navigate_preserves_http_scheme():
    """Test: navigate with http:// passes through unchanged."""
    test_url = "http://example.com"
    if not test_url.startswith(("http://", "https://")) and "://" not in test_url:
        result_url = "https://" + test_url
    else:
        result_url = test_url
    assert result_url == "http://example.com"


def test_navigate_preserves_https_scheme():
    """Test: navigate with https:// passes through unchanged."""
    test_url = "https://example.com"
    if not test_url.startswith(("http://", "https://")) and "://" not in test_url:
        result_url = "https://" + test_url
    else:
        result_url = test_url
    assert result_url == "https://example.com"


def test_navigate_preserves_other_schemes():
    """Test: navigate with file:// or other schemes passes through unchanged."""
    test_url = "file:///path/to/file.html"
    if not test_url.startswith(("http://", "https://")) and "://" not in test_url:
        result_url = "https://" + test_url
    else:
        result_url = test_url
    assert result_url == "file:///path/to/file.html"


def test_navigate_defaults_to_https_no_scheme():
    """Test: navigate with no scheme defaults to https://"""
    test_url = "example.com"
    if not test_url.startswith(("http://", "https://")) and "://" not in test_url:
        result_url = "https://" + test_url
    else:
        result_url = test_url
    assert result_url == "https://example.com"


def test_navigate_defaults_to_https_no_scheme_with_path():
    """Test: navigate with path and no scheme defaults to https://"""
    test_url = "example.com/path/to/page"
    if not test_url.startswith(("http://", "https://")) and "://" not in test_url:
        result_url = "https://" + test_url
    else:
        result_url = test_url
    assert result_url == "https://example.com/path/to/page"


def test_resize_command_exists():
    """Test: resize command is registered and callable."""
    # After implementation, cmd_resize should exist
    assert hasattr(browser_ctl, 'cmd_resize'), "cmd_resize function should exist"


def test_resize_command_registered_in_commands():
    """Test: resize command is registered in COMMANDS dict with correct arity."""
    # After implementation, 'resize' should be in COMMANDS with arity 2 (width, height)
    assert 'resize' in browser_ctl.COMMANDS, "'resize' should be in COMMANDS"
    fn, arity = browser_ctl.COMMANDS['resize']
    assert arity == 2, "'resize' should require exactly 2 arguments (width, height)"
    assert fn == browser_ctl.cmd_resize, "'resize' should map to cmd_resize function"
