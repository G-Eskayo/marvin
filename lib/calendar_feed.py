#!/usr/bin/env python3
"""Read today's Calendar.app events (marvin#673): title, start/end time, location."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone


def _applescript_quote(s: str) -> str:
	"""AppleScript double-quoted string escaping."""
	return s.replace("\\", "\\\\").replace('"', '\\"')


def read_today() -> list[dict]:
	"""Read today's Calendar.app events: title, start/end time (ISO format), location.

	Raises OSError with clean message on permission failure or other errors.
	Returns empty list if no events, list of dicts with keys: title, start, end, location (may be None).
	"""
	now = datetime.now(timezone.utc).astimezone()
	start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
	end_of_day = now.replace(hour=23, minute=59, second=59, microsecond=0)

	# Format dates for AppleScript: MM/DD/YYYY HH:MM:SS
	start_date_str = start_of_day.strftime("%m/%d/%Y %H:%M:%S")
	end_date_str = end_of_day.strftime("%m/%d/%Y %H:%M:%S")

	# Use a raw string to avoid Python escape sequence processing
	script = r'''
on run
	set output to ""
	try
		tell application "Calendar"
			set allCalendars to every calendar
			repeat with cal in allCalendars
				set allEvents to every event of cal whose start date >= date "''' + start_date_str + r'''" and start date <= date "''' + end_date_str + r'''"
				repeat with evt in allEvents
					set eventStart to start date of evt
					set eventEnd to end date of evt
					set eventTitle to summary of evt as text
					set eventLocation to location of evt as text
					set startStr to eventStart as text
					set endStr to eventEnd as text

					-- Build JSON object
					set eventJson to "{" & ¬
						"\"title\": \"" & (my escapeJson(eventTitle)) & "\", " & ¬
						"\"start\": \"" & startStr & "\", " & ¬
						"\"end\": \"" & endStr & "\", " & ¬
						"\"location\": \"" & (my escapeJson(eventLocation)) & "\"" & ¬
						"}"
					set output to output & eventJson & (linefeed)
				end repeat
			end repeat
		end tell
	on error errMsg
		if errMsg contains "not authorized" or errMsg contains "permission" then
			error "Calendar permission denied"
		else
			error "Calendar error: " & errMsg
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
		raise OSError("Calendar.app timed out")

	if result.returncode != 0:
		stderr = (result.stderr or "").strip()
		stderr_lower = stderr.lower()
		if "permission" in stderr_lower or "not authorized" in stderr_lower:
			raise OSError("Calendar permission denied (enable in System Settings > Privacy & Security)")
		if stderr:
			raise OSError(f"Calendar.app failed ({stderr[:80]})")
		raise OSError("Calendar.app failed")

	# Parse JSON objects from output
	events = []
	for line in (result.stdout or "").strip().split("\n"):
		line = line.strip()
		if line:
			try:
				event = json.loads(line)
				events.append(event)
			except json.JSONDecodeError:
				continue

	return events
