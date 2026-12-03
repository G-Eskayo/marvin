#!/usr/bin/env python3
"""Read today's and overdue incomplete Reminders.app items (marvin#673): title, due date."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone


def _applescript_quote(s: str) -> str:
	"""AppleScript double-quoted string escaping."""
	return s.replace("\\", "\\\\").replace('"', '\\"')


def read_today_and_overdue() -> list[dict]:
	"""Read today's and overdue incomplete Reminders.app items: title, due date (ISO format).

	Raises OSError with clean message on permission failure or other errors.
	Returns empty list if no reminders, list of dicts with keys: title, due_date (may be None).
	"""
	now = datetime.now(timezone.utc).astimezone()
	end_of_today = now.replace(hour=23, minute=59, second=59, microsecond=0)

	# Format date for AppleScript: MM/DD/YYYY HH:MM:SS
	end_of_today_str = end_of_today.strftime("%m/%d/%Y %H:%M:%S")

	# Use a raw string to avoid Python escape sequence processing
	script = r'''
on run
	set output to ""
	try
		tell application "Reminders"
			set allReminders to reminders whose completed is false
			repeat with rem in allReminders
				set remDueDate to due date of rem
				set remTitle to name of rem as text

				if remDueDate is not missing value then
					set dueDateStr to remDueDate as text
					-- Check if due date is today or in the past (compare against end of today)
					if remDueDate <= date "''' + end_of_today_str + r'''" then
						-- Build JSON object
						set remJson to "{" & ¬
							"\"title\": \"" & (my escapeJson(remTitle)) & "\", " & ¬
							"\"due_date\": \"" & dueDateStr & "\"" & ¬
							"}"

						set output to output & remJson & (linefeed)
					end if
				end if
			end repeat
		end tell
	on error errMsg
		if errMsg contains "not authorized" or errMsg contains "permission" then
			error "Reminders permission denied"
		else
			error "Reminders error: " & errMsg
		end if
	end try
	return output
end run

on escapeJson(str)
	set escaped to ""
	repeat with i from 1 to length of str
		set char to character i of str
		if char = "\"" then
			set escaped to escaped & "\\\""
		else if char = "\\" then
			set escaped to escaped & "\\\\"
		else if char = linefeed then
			set escaped to escaped & "\\n"
		else if char = tab then
			set escaped to escaped & "\\t"
		else
			set escaped to escaped & char
		end if
	end repeat
	return escaped
end escapeJson
'''

	try:
		result = subprocess.run(
			["osascript", "-e", script],
			capture_output=True,
			text=True,
			timeout=10
		)
	except subprocess.TimeoutExpired:
		raise OSError("Reminders.app timed out")

	if result.returncode != 0:
		stderr = (result.stderr or "").strip()
		stderr_lower = stderr.lower()
		if "permission" in stderr_lower or "not authorized" in stderr_lower:
			raise OSError("Reminders permission denied (enable in System Settings > Privacy & Security)")
		if stderr:
			raise OSError(f"Reminders.app failed ({stderr[:80]})")
		raise OSError("Reminders.app failed")

	# Parse JSON objects from output
	reminders = []
	for line in (result.stdout or "").strip().split("\n"):
		line = line.strip()
		if line:
			try:
				reminder = json.loads(line)
				reminders.append(reminder)
			except json.JSONDecodeError:
				continue

	return reminders
