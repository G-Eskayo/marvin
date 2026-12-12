#!/usr/bin/env python3
"""Tests for marvin_capture.py CLI."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

import pytest

# Import the module to test
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import marvin_capture as mc  # noqa: E402


def test_parse_port_default():
    """Default port is 7879."""
    with mock.patch.dict('os.environ', {}, clear=True):
        assert mc.parse_port() == 7879


def test_parse_port_from_env():
    """Read MARVIN_DASHBOARD_PORT from environment."""
    with mock.patch.dict('os.environ', {'MARVIN_DASHBOARD_PORT': '8000'}):
        assert mc.parse_port() == 8000


def test_parse_port_invalid():
    """Invalid port values fall back to default."""
    with mock.patch.dict('os.environ', {'MARVIN_DASHBOARD_PORT': 'not_a_number'}):
        assert mc.parse_port() == 7879

    with mock.patch.dict('os.environ', {'MARVIN_DASHBOARD_PORT': '99999'}):
        assert mc.parse_port() == 7879

    with mock.patch.dict('os.environ', {'MARVIN_DASHBOARD_PORT': '-1'}):
        assert mc.parse_port() == 7879


def test_check_permission_denied():
    """Check permission when denied."""
    with mock.patch('subprocess.run') as mock_run:
        mock_run.return_value.stdout = 'deny'
        granted, status = mc.check_screen_recording_permission()
        assert granted is False
        assert status == 'denied'


def test_check_permission_granted():
    """Check permission when granted."""
    with mock.patch('subprocess.run') as mock_run:
        mock_run.return_value.stdout = 'allow'
        granted, status = mc.check_screen_recording_permission()
        assert granted is True
        assert status == 'granted'


def test_fallback_screen_capture_success():
    """Fallback screen capture succeeds."""
    with mock.patch('subprocess.run') as mock_run:
        mock_run.return_value.returncode = 0
        result = mc.fallback_screen_capture('/tmp/out.png')
        assert result is True
        mock_run.assert_called_once()
        call_args = mock_run.call_args[0][0]
        assert '/usr/sbin/screencapture' in call_args
        assert '/tmp/out.png' in call_args


def test_fallback_screen_capture_with_rect():
    """Fallback screen capture with rect."""
    with mock.patch('subprocess.run') as mock_run:
        mock_run.return_value.returncode = 0
        result = mc.fallback_screen_capture('/tmp/out.png', 10, 20, 100, 200)
        assert result is True
        call_args = mock_run.call_args[0][0]
        assert '-R' in call_args
        assert '10,20,100,200' in call_args


def test_fallback_screen_capture_failure():
    """Fallback screen capture fails."""
    with mock.patch('subprocess.run') as mock_run:
        mock_run.return_value.returncode = 1
        result = mc.fallback_screen_capture('/tmp/out.png')
        assert result is False


def test_post_capture_success():
    """POST capture request succeeds."""
    mock_response = mock.MagicMock()
    mock_response.read.return_value = b'{"ok": true, "path": "/tmp/out.png"}'
    mock_response.status = 200
    mock_response.__enter__ = lambda s: s
    mock_response.__exit__ = lambda s, *args: None

    with mock.patch('urllib.request.urlopen', return_value=mock_response):
        result = mc.post_capture({'screen': True, 'out': '/tmp/out.png'}, 7879)
        assert result == (200, {'ok': True, 'path': '/tmp/out.png'})


def test_post_capture_error():
    """POST capture request returns None on connection error."""
    with mock.patch('urllib.request.urlopen', side_effect=OSError('Connection failed')):
        result = mc.post_capture({'screen': True, 'out': '/tmp/out.png'}, 7879)
        assert result is None


def test_deliver_capture_dashboard_running():
    """deliver_capture uses dashboard when it's running."""
    post_called = []

    def mock_post(body, port):
        post_called.append((body, port))
        return (200, {'ok': True, 'path': '/tmp/out.png'})

    status, answer = mc.deliver_capture(
        {'screen': True, 'out': '/tmp/out.png'},
        7879,
        post=mock_post,
        launch=False
    )

    assert status == 0
    assert answer['ok'] is True
    assert len(post_called) == 1


def test_deliver_capture_fallback_on_unavailable():
    """deliver_capture falls back when dashboard is unavailable."""
    def mock_post(body, port):
        return None  # Dashboard not running

    def mock_start():
        return False  # Can't start dashboard

    status, answer = mc.deliver_capture(
        {'screen': True, 'out': '/tmp/out.png'},
        7879,
        post=mock_post,
        start=mock_start,
        launch=True
    )

    assert status == 3
    assert answer['ok'] is False


def test_main_check_permission(capsys):
    """Main: --check permission."""
    with mock.patch('marvin_capture.check_screen_recording_permission',
                    return_value=(True, 'granted')):
        with mock.patch('sys.argv', ['marvin-capture', '--check']):
            with pytest.raises(SystemExit) as exc_info:
                mc.main()
            assert exc_info.value.code == 0

    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert output['ok'] is True
    assert output['permission'] == 'granted'


def test_main_missing_out_path():
    """Main: missing out path."""
    with mock.patch('sys.argv', ['marvin-capture', '--screen']):
        with pytest.raises(SystemExit):
            mc.main()


def test_main_invalid_selector():
    """Main: no selector given."""
    with mock.patch('sys.argv', ['marvin-capture', '/tmp/out.png']):
        with pytest.raises(SystemExit):
            mc.main()
