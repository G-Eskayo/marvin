## North-star fit

**Reuses:** `lib/morning_brief.py`'s existing extension point — every feed is a small `_xxx()` reader that raises on failure, wired into `default_sources()` + `_SOURCE_NAMES`, and `gather()` already tolerates any of them failing without dropping the brief (`lib/morning_brief.py:207-232`). The sidecar-file pattern in `write()` (the `.built-by` file, `lib/morning_brief.py:310-314`) is reused for a new `.json` sidecar so the spoken render doesn't re-fetch anything. The `osascript` + `subprocess.run` + checked-returncode pattern in `lib/notify.py:64-79` is reused for Calendar/Reminders instead of adding a new PyObjC dependency (none exists in `requirements-ci.txt`/`requirements-test.txt` today, and CI has no macOS GUI session to grant TCC anyway). The `requests` dependency already used elsewhere is reused for weather instead of adding a new HTTP library.

**Simplest sufficient approach:** add three new source functions and one new markdown section to the existing free-text brief, rather than building toward the CONTEXT.md "item layers" structure. **Correcting the ticket's stated fit:** it says the Today feed "fills the brief's existing item layers (#462)" — that's wrong as of now. #462 (structured items, sections, 3 layers, 5-item cap, ranking) is **parked** (`needs-info`, "handed to person" after 3 regressed builds). The live code in `lib/morning_brief.py` is still the older free-text/sections format from #306. There are no item layers to fill. I'm building the Today feed into the format that actually exists, and flagging #462 as a separate, still-blocked prerequisite for the "layers"/"more on 3" behavior described in the ticket.

**Where it spends/saves:** zero added model calls (same as the rest of the brief — ADR 0067's "no model run" principle holds). One extra `requests` GET (weather) and two `osascript` calls (Calendar, Reminders) per build, each already timeout-guarded. Spoken rendering costs nothing extra at request time because it's derived from data already gathered at build time, read back from a sidecar — not re-fetched (ADR 0067: built once, on the Mini).

**Phone-OS / human-experience fit:** this is squarely "MARVIN as OS" — the day's real content (calendar, reminders, weather) next to work content, read locally with no new cloud account, and a text contract ready for the voice endpoint once it exists. It leaves Gil more primed, not more passive: nothing here replaces a decision he'd otherwise make himself.

**Which machine:** the Mini, per ADR 0067 (primary builder of all brief feeds); the MacBook fallback plist already exists and needs no change — `gather()`'s per-source tolerance covers a Mac that hasn't granted Calendar/Reminders TCC permission yet.

**Known precondition, not a decision:** reading Calendar/Reminders via AppleScript needs a one-time Automation/TCC grant on whichever Mac builds the brief (consistent with the existing memory of per-app TCC gotchas on this project). Until granted, the code must — and will, per the tests below — degrade to "couldn't read Calendar (no permission)" rather than failing the whole brief. That degraded state is the expected first real run, not a bug.

## What I'm scoping out, and why (reflecting the real blocker behind the 3 failed attempts)

- **Actual spoken delivery** (TTS, routing to a HomePod/Mac loop/phone) is explicitly #670/#671/#672's job per ADR 0075 point 1 ("every way in... calls this endpoint; none has its own agent") and per #670 itself ("If the mobile backend's server isn't there yet, build it as a small service... not a second agent"). **None of #670/#671/#672 exist yet** (all open, #670 unbuilt, #671/#672 blocked by #670). This ticket cannot wire "it works on a HomePod... Mac voice loop... phone" because those surfaces don't exist. I believe this — plus the #462 dependency above — is why the prior automated attempt(s) on this ticket, and the sibling #462, kept failing verification ("mixed"/"regressed"/timeout): both tried to satisfy acceptance criteria that reach into unbuilt systems.
- **"More on 3" / per-item drill-down** needs #462's item layers (layer 2 = the summary). Not buildable without #462.
- **What I will build instead, as the buildable, testable core of this ticket:** (1) the Today feed itself, fully working and tested; (2) a `render_spoken()`/`speak_today()` function that produces the plain-text, no-Markdown, no-URL "spoken version of the brief" — the exact text contract #670 is specified to consume — on request, with no new always-on trigger. This is a reasonable, defensible reading of "a spoken version of the brief **through #670**": the text is this ticket's job; the "through" is #670's.

This is a judgment call under autonomous operation, not a guess I'm hiding — it's stated plainly here rather than attempted silently or punted back to needs-info (which already happened once on this ticket and just re-answered the same two Decisions that are satisfied by this scope).

## Tests (written first)

From the ticket's "Tests try to break it":
1. `test_calendar_unreadable_says_so_and_brief_still_arrives` — `_calendar()` raises `OSError` (simulated TCC denial); `gather()` records it in `missing`, `render()` still produces a full brief with a `## Gaps` line naming Calendar, no crash.
2. `test_empty_day_your_day_section_says_so_not_padded` — calendar, reminders, weather all return empty/`None`; `## Your day` renders a quiet-day line (same convention as `## Today`'s "No deadlines close...") rather than being omitted ambiguously or left blank.
3. `test_no_personal_string_reaches_any_log_line` — inject a fake calendar/reminder reader that raises an `OSError` whose message contains a crafted "personal" string (e.g. a fake event title); assert that string never appears in anything written to disk/stdout except the private `~/.claude/briefs/*.md` file itself — specifically not in the sanitized `missing`/gaps message, which must stay generic ("couldn't read Calendar (no permission)"), matching the existing `_SOURCE_NAMES` + `str(exc)[:80]` convention.

From the ticket's Decisions (already answered — regression-guard tests, not new asks):
4. `test_only_calendar_reminders_weather_are_today_sources` — no Health, no Email source wired into `default_sources()`.
5. `test_speak_today_is_never_invoked_by_build_or_write` — `build()`/`write()` never call the spoken renderer; speaking only happens when `speak_today()` is called explicitly (no new launchd/cron trigger added).

Misuse the ticket's list didn't name, per north-star testing principle:
6. `test_huge_calendar_day_is_capped_not_a_wall_of_text` — 200 fake events; rendered section stays short (reuse the existing non-padding convention: show a capped number + "+N more").
7. `test_malformed_osascript_output_does_not_corrupt_other_events` — one event's title contains the record-separator the parser uses internally; parsing the rest of the list still works, and that event is dropped/escaped rather than corrupting the list.
8. `test_weather_api_failure_is_tolerated_like_any_other_source` — `requests` call raises/times out/returns malformed JSON; `gather()` catches it exactly like `_open_prs`/`_red_checks` do today.
9. `test_all_three_today_sources_failing_at_once_still_yields_a_brief` — calendar, reminders and weather all raise; brief still renders, three gap lines, rest of brief unaffected (direct "every dependency failing" case).
10. `test_build_is_idempotent_today_sources_fetched_once` — calling `build()`/`write()` twice for the same day does not re-invoke the Today sources a second time (existing `path.exists()` short-circuit in `write()` already guarantees this; test it explicitly for the new sources, guarding against a future regression — "verify fails when code changes without a test changing").
11. `test_reminder_with_no_due_date_or_odd_data_does_not_crash` — a reminder record missing an expected field renders without raising (a person's/Reminders' own data mistakes).
12. `test_render_spoken_has_no_markdown_or_urls_and_caps_at_five_lines` — feed it a full brief dict with every section populated; assert no `#`, `-`, `[`, `http`, and ≤5 lines out, reusing the already-decided five-item cap value from CONTEXT.md.
13. `test_speak_today_reads_the_sidecar_and_never_refetches` — `speak_today()` with mocked sources that raise if called at all, backed only by a pre-written `.json` sidecar, still returns correct spoken text (proves no extra API/subprocess calls at speak time — ADR 0067's "built once" guarantee holds for the spoken path too).
14. `test_speak_today_with_no_sidecar_degrades_gracefully` — brief file exists (old format, pre-sidecar) but no `.json` sidecar: `speak_today()` returns a plain "nothing prepared to speak" message instead of raising.

## Decisions

None needed. The ticket's own Decisions (`feeds`, `when`) are already answered by the owner on this issue. No further owner choice is required for this scope: weather source/location, which reminders window, and the spoken line cap are reversible implementation defaults (documented above), not preference forks, so I'm making those calls myself rather than opening new decision buttons that would just re-stall this ticket in `needs-info` the way #462 did.

## Task List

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