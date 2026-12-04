1. Add `_calendar_events(now)` to `lib/morning_brief.py`: `osascript` query for today's Calendar events (local midnight–midnight), reusing the `subprocess.run` + checked-returncode pattern from `lib/notify.py:64-79`; raise `OSError` on nonzero exit/timeout, cap the number of events returned.
2. Add `_reminders(now)` the same way, for today's incomplete Reminders.
3. Add `_weather(now)` using `requests` against `api.weather.gov` (no key/account), generic User-Agent (no personal email), one-line summary; raise `OSError` on any failure.
4. Wire all three into `default_sources()` and `_SOURCE_NAMES`.
5. Add a `## Your day` block to `render()`, placed between `## Overnight` and `## Today`, with a non-padded quiet-day fallback line; cap displayed events/reminders with a "+N more" line for huge days.
6. Add `render_spoken(brief, now) -> str`: strips Markdown/URLs, reorders by existing section priority, caps at 5 lines.
7. In `write()`, also persist the gathered `brief` dict as a `{day}.json` sidecar (same spot as the existing `.built-by` sidecar).
8. Add `speak_today(now=None) -> str | None`: reads `{day}.json`, calls `render_spoken()`; returns `None`/a graceful message if the sidecar is missing. No call site wires this into `build()`/any scheduler — it's invoked only on request, consistent with the "when" decision.
9. Add a `speak` CLI subcommand to `morning_brief.py`'s `__main__` block (mirrors `build`/`show`), for manual testing and as the function #670 will eventually call.
10. Write all 14 tests above in `lib/tests/test_morning_brief.py`, following the file's existing `_sources(**over)` override convention.
11. Run the full Python suite (not just this file) before considering it done, per the "full suites before a hand-merge" project rule.