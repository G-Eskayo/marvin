#!/usr/bin/env python3
"""Tests for screen capture permission health check."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import pytest

# Import the module to test
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import health_checks as hc  # noqa: E402


def test_check_screen_capture_permission_granted():
    """Screen capture permission check: granted."""
    with mock.patch('marvin_capture.check_screen_recording_permission',
                    return_value=(True, 'granted')):
        result = hc.check_screen_capture_permission()
        assert result['id'] == 'screen:capture-permission'
        assert result['severity'] == 'green'
        assert result['ok'] is True or 'granted' in result['detail'].lower()


def test_check_screen_capture_permission_denied():
    """Screen capture permission check: denied."""
    with mock.patch('marvin_capture.check_screen_recording_permission',
                    return_value=(False, 'denied')):
        result = hc.check_screen_capture_permission()
        assert result['id'] == 'screen:capture-permission'
        assert result['severity'] == 'red'
        assert 'System Settings' in result['detail']


def test_check_screen_capture_permission_unknown():
    """Screen capture permission check: unable to determine."""
    with mock.patch('marvin_capture.check_screen_recording_permission',
                    return_value=(False, 'unknown')):
        result = hc.check_screen_capture_permission()
        assert result['id'] == 'screen:capture-permission'
        assert result['severity'] == 'yellow'


def test_check_screen_capture_permission_error():
    """Screen capture permission check: exception."""
    with mock.patch('marvin_capture.check_screen_recording_permission',
                    side_effect=Exception('Import failed')):
        result = hc.check_screen_capture_permission()
        assert result['id'] == 'screen:capture-permission'
        assert result['severity'] == 'yellow'
        assert 'Could not check permission' in result['detail']
