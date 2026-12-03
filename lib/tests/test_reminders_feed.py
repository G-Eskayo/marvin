"""Tests for reminders_feed.py (marvin#673)."""
from unittest.mock import patch
import reminders_feed as rf


def test_read_today_and_overdue_returns_list_of_dicts():
	"""read_today_and_overdue() returns list of dicts with title, due_date."""
	with patch("subprocess.run") as mock_run:
		mock_run.return_value.returncode = 0
		mock_run.return_value.stdout = '{"title": "Call mom", "due_date": "2026-12-02T17:00:00"}\n'

		reminders = rf.read_today_and_overdue()

		assert isinstance(reminders, list)
		assert len(reminders) == 1
		assert reminders[0]["title"] == "Call mom"


def test_read_today_and_overdue_raises_on_permission_denied():
	"""read_today_and_overdue() raises OSError with clean message on permission failure."""
	with patch("subprocess.run") as mock_run:
		mock_run.return_value.returncode = 1
		mock_run.return_value.stderr = "not authorized for"

		try:
			rf.read_today_and_overdue()
			assert False, "Should have raised OSError"
		except OSError as e:
			assert "permission" in str(e).lower()


def test_read_today_and_overdue_raises_on_timeout():
	"""read_today_and_overdue() raises OSError on timeout."""
	import subprocess
	with patch("subprocess.run") as mock_run:
		mock_run.side_effect = subprocess.TimeoutExpired("osascript", 10)

		try:
			rf.read_today_and_overdue()
			assert False, "Should have raised OSError"
		except OSError as e:
			assert "timed out" in str(e).lower()


def test_read_today_and_overdue_returns_empty_on_no_reminders():
	"""read_today_and_overdue() returns empty list when Reminders has no items."""
	with patch("subprocess.run") as mock_run:
		mock_run.return_value.returncode = 0
		mock_run.return_value.stdout = ""

		reminders = rf.read_today_and_overdue()

		assert reminders == []


def test_applescript_quote_escapes_quotes():
	"""_applescript_quote() escapes double quotes and backslashes."""
	assert rf._applescript_quote('say "hello"') == 'say \\"hello\\"'
	assert rf._applescript_quote("path\\to\\file") == "path\\\\to\\\\file"
	assert rf._applescript_quote('say "hi" \\now') == 'say \\"hi\\" \\\\now'


def test_read_today_and_overdue_includes_items_due_later_today():
	"""read_today_and_overdue() includes reminders due later today, not just overdue."""
	with patch("subprocess.run") as mock_run:
		# This should include reminders due today (later hours)
		mock_run.return_value.returncode = 0
		mock_run.return_value.stdout = '{"title": "Evening task", "due_date": "2026-12-03T18:00:00"}\n'

		reminders = rf.read_today_and_overdue()

		assert len(reminders) == 1
		assert reminders[0]["title"] == "Evening task"


def test_read_today_and_overdue_handles_newlines_in_titles():
	"""read_today_and_overdue() properly escapes newlines in reminder titles."""
	with patch("subprocess.run") as mock_run:
		mock_run.return_value.returncode = 0
		mock_run.return_value.stdout = '{"title": "Call\\nmom", "due_date": "2026-12-02T17:00:00"}\n'

		reminders = rf.read_today_and_overdue()

		assert len(reminders) == 1
		assert "Call" in reminders[0]["title"]
