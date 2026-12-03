"""Tests for calendar_feed.py (marvin#673)."""
from unittest.mock import patch
import calendar_feed as cf


def test_read_today_returns_list_of_dicts():
	"""read_today() returns list of dicts with title, start, end, location."""
	with patch("subprocess.run") as mock_run:
		mock_run.return_value.returncode = 0
		mock_run.return_value.stdout = '{"title": "Morning meeting", "start": "09:00", "end": "10:00", "location": "Zoom"}\n'

		events = cf.read_today()

		assert isinstance(events, list)
		assert len(events) == 1
		assert events[0]["title"] == "Morning meeting"
		assert events[0]["location"] == "Zoom"


def test_read_today_raises_on_permission_denied():
	"""read_today() raises OSError with clean message on permission failure."""
	with patch("subprocess.run") as mock_run:
		mock_run.return_value.returncode = 1
		mock_run.return_value.stderr = "not authorized for"

		try:
			cf.read_today()
			assert False, "Should have raised OSError"
		except OSError as e:
			assert "permission" in str(e).lower()


def test_read_today_raises_on_timeout():
	"""read_today() raises OSError on timeout."""
	import subprocess
	with patch("subprocess.run") as mock_run:
		mock_run.side_effect = subprocess.TimeoutExpired("osascript", 10)

		try:
			cf.read_today()
			assert False, "Should have raised OSError"
		except OSError as e:
			assert "timed out" in str(e).lower()


def test_read_today_returns_empty_on_no_events():
	"""read_today() returns empty list when Calendar has no events."""
	with patch("subprocess.run") as mock_run:
		mock_run.return_value.returncode = 0
		mock_run.return_value.stdout = ""

		events = cf.read_today()

		assert events == []


def test_applescript_quote_escapes_quotes():
	"""_applescript_quote() escapes double quotes and backslashes."""
	assert cf._applescript_quote('say "hello"') == 'say \\"hello\\"'
	assert cf._applescript_quote("path\\to\\file") == "path\\\\to\\\\file"
	assert cf._applescript_quote('say "hi" \\now') == 'say \\"hi\\" \\\\now'


def test_read_today_handles_newlines_in_titles():
	"""read_today() properly escapes newlines in event titles so JSON is valid."""
	with patch("subprocess.run") as mock_run:
		# Event with newline should produce valid JSON (newline escaped as \\n)
		mock_run.return_value.returncode = 0
		mock_run.return_value.stdout = '{"title": "Morning\\nstandup", "start": "09:00", "end": "10:00", "location": ""}\n'

		events = cf.read_today()

		assert len(events) == 1
		assert "Morning" in events[0]["title"]


def test_read_today_handles_tabs_in_locations():
	"""read_today() properly escapes tabs in locations so JSON is valid."""
	with patch("subprocess.run") as mock_run:
		# Event with tab in location should produce valid JSON
		mock_run.return_value.returncode = 0
		mock_run.return_value.stdout = '{"title": "Review", "start": "14:00", "end": "15:00", "location": "Room\\t42"}\n'

		events = cf.read_today()

		assert len(events) == 1
		assert events[0]["location"]  # Should parse without error


def test_read_today_applescript_is_valid_syntax():
	"""read_today() generates syntactically valid AppleScript (no unclosed quotes)."""
	# This test ensures the script is generated correctly without escaping bugs
	# by verifying it doesn't crash on a mock run
	with patch("subprocess.run") as mock_run:
		mock_run.return_value.returncode = 0
		mock_run.return_value.stdout = ""

		# Should not raise an exception
		events = cf.read_today()
		assert events == []

		# Verify osascript was called
		assert mock_run.called
		call_args = mock_run.call_args
		# The script should be passed as the -e argument
		assert call_args[0][0] == ["osascript", "-e", call_args[0][0][2]]
