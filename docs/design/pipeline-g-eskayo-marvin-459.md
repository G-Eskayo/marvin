## North-star fit

**Reuses:** `brief_fallback.read_remote()` / `brief_fallback._infer_remote_path()` (`lib/brief_fallback.py:112`, `:100`) for the live SSH read of the primary's file — the exact mechanism `scanner_role`/`brief_fallback` already use to read a remote machine's output, so no new SSH plumbing. `scanner_role.is_primary()` (`lib/scanner_role.py:33`) — already the codebase's definition of "the Mini" (`device_id.startswith("mac-mini")`), reused as `_is_mini()` instead of inventing a second notion of "which machine is primary." The heading-paragraph regex already in `_first_paragraph()` (`lib/morning_brief.py:129-138`, used by `_digest_idea`) is reused verbatim for `## Directly Relevant` / `## Lateral Finds` / `## Tools & Repos` — names taken straight from `research_digest.py`'s own `DIGEST_PROMPT` (`skills/research-colony/scripts/research_digest.py:40-50`), not invented. The `"Quarantined by safety-monitor"` marker is reused verbatim from `brief_fallback.produced()` (`lib/brief_fallback.py:171`) and `cross_machine_merge.py:330-334` — one marker string, three readers now agree on it.

**Simplest sufficient approach:** no new files, no new schedule, no new machine role. Three narrow fixes in two existing modules (`morning_brief.py`, `session_start_report.py`), each reusing a pattern that already exists elsewhere in the same codebase for the same problem (cross-machine read, primary/standby check, quarantine marker).

**Resources:** the new remote read happens at most once per machine per day (inside `write()`'s idempotent guard, which only runs once a day) and is skipped outright when the local machine already is the Mini (`_is_mini()` true → no SSH attempted at all, per the parked review's must-fix). I considered also skipping the SSH read whenever a local `-merged.md` exists, to save the round-trip — but a `-merged.md` that happens to be a quarantine placeholder would then silently never fall through to a usable Mini digest, which breaks acceptance criterion 4 ("no wrong result"). Correctness wins here since the call is already bounded to once/day: I always gather all three candidate texts and let the (cheap, local, no-model) parser pick the first usable one.

**Phone-OS direction:** neutral — this is the brief's feed-reading layer getting correctness, not a new surface/endpoint.

**User capability:** directly restores north star 3's "one idea from each digest" — currently Gil gets zero research ideas most mornings (Watts check: a research colony running daily whose output nobody ever sees is exactly the "output nobody consumes" failure). This fix makes consumption actually happen; it doesn't automate anything Gil used to do himself.

## Decisions

None needed. The exact wording for the "held back" session-start line and the exact one-sentence trim of a research item are implementation details within this fix's own scope, not product choices for Gil to pick between.

## Tests first (lib/tests/test_morning_brief.py and a new lib/tests/test_session_start_report_digest.py)

Fixture note: all research-digest content embedded as literal strings copied from the real files below (never read live from `~/.claude/research-digest` by the tests) — written into `tmp_path` per the ticket's rule:
- `~/.claude/research-digest/2026-10-03.md` (own-machine style, bare `**Title**`)
- `~/.claude/research-digest/2026-10-03-merged.md` (merged style: a non-item lead-in sentence, then bare `**`, then `- **` bullets in Tools & Repos)
- `~/.claude/research-digest/2026-12-08.md` (one-line quarantine placeholder)

1. `test_research_idea_reads_a_real_digest_with_bare_bold_bullets` — the literal 2026-10-03 own-digest content yields a non-`None` research line (acceptance criterion 1).
2. `test_research_item_handles_dash_bullets` — a `## Tools & Repos` paragraph in `- **Title** — text. [url]` form yields the title.
3. `test_research_item_handles_bare_bold_no_dash` — `**Title** — text. [url]`.
4. `test_research_item_handles_numbered_list` — `1. **Title**: text. [url]`.
5. `test_research_item_handles_no_bullets_at_all` — plain sentence with a trailing `[url]`, no `**`, no dash.
6. `test_research_item_skips_a_non_item_lead_in_sentence` — the merged-digest's `## Directly Relevant` section, whose first paragraph is explanatory prose with no `**`/`[`/bullet; asserts the *second* paragraph (the real item) is returned, not the lead-in.
7. `test_research_idea_none_for_empty_digest` — zero-byte file → `None`.
8. `test_research_idea_none_for_truncated_digest` — file cut off mid-sentence with no closing `]` and no trailing blank line → still returns the partial sentence via `\Z`, never raises.
9. `test_research_idea_none_for_non_utf8_digest` — file written as raw invalid UTF-8 bytes → `None`, no `UnicodeDecodeError` escapes.
10. `test_research_idea_none_for_quarantine_placeholder` — the literal 2026-12-08 placeholder content → `None` (no `##` heading to match).
11. `test_research_idea_ignores_yesterdays_digest` — only `{yesterday}.md` exists, no `{today}.md` → `None` (confirms the existing day-exact lookup isn't broken by the refactor).
12. `test_digest_texts_prefers_merged_over_mini_and_own` — merged, Mini (mocked `brief_fallback.read_remote`), and own all present and different → list order is `[merged, mini, own]` and the chosen idea comes from merged's content.
13. `test_digest_texts_prefers_mini_over_own_when_no_merged` — no merged; Mini (mocked) and own both present and different → `texts == [mini_text, own_text]` (fixes the parked review's must-fix: asserts order, not just membership).
14. `test_digest_texts_only_mini_present` — no merged, no own-local file, Mini mocked present → list has exactly the Mini text.
15. `test_digest_texts_on_mini_never_calls_ssh` — `monkeypatch.setattr(mb, "_is_mini", lambda: True)`, `brief_fallback.read_remote` replaced with a function that raises if called at all → no exception, own-local text still read (replaces the parked broken test: uses `monkeypatch` fixture, actually asserts SSH is never invoked).
16. `test_is_mini_returns_true_on_the_primary` — `monkeypatch.setattr(machine_profile, "registry_id", lambda: "mac-mini-1")` → `mb._is_mini()` is `True`.
17. `test_is_mini_defaults_false_on_exception` — `monkeypatch.setattr(machine_profile, "registry_id", lambda: (_ for _ in ()).throw(RuntimeError))` (a real failure in the real call path, not a stub replacing `_is_mini` itself) → `mb._is_mini()` returns `False` without raising (replaces the parked tautological test).
18. `test_digest_texts_still_reads_local_digests_when_is_mini_raises` — same broken `registry_id`, own-local file present, no merged, `read_remote` mocked to return `None` (unreachable) → own text still ends up in the returned list (replaces the parked no-assertion test: asserts the actual list contents).
19. `test_digest_texts_remote_read_failure_falls_through_to_own` — `brief_fallback.read_remote` mocked to return `None` (SSH timeout/refused/unreachable) → list is `[own_text]` only, no crash.
20. `test_digest_texts_handles_concurrent_write_mid_read` — own-local file replaced with a different-content file between the `exists()` check and the `read_text()` call (simulate via a `Path` subclass or just assert no exception for a file that disappears after `exists()` returns True); acceptable outcome is "treated as missing," never a crash.

Session-start "ready vs held back" (`lib/tests/test_session_start_report_digest.py`, reusing the `home` monkeypatch pattern from `test_session_start_report_budget.py:46-60`):

21. `test_check_digest_says_ready_for_real_content` — a normal digest file → `"ready"` in the result.
22. `test_check_digest_says_held_back_for_quarantine_placeholder` — the literal quarantine-placeholder text → result contains `"held back"`, not `"ready"`, and names `quarantine.md` (acceptance criterion 3).
23. `test_check_digest_none_for_missing_file` — unchanged behavior, `None`.
24. `test_check_digest_none_for_non_utf8_file` — raw invalid bytes → `None`, no exception escapes (even though `_safe()` would catch it anyway, this must not depend on that safety net).
25. `test_check_research_digest_and_check_daily_digest_both_use_the_fix` — one test per wrapper, confirming both call sites (not just one) get the quarantine fix, since `_check_digest` is shared.

## Task List

1. `lib/morning_brief.py`: add `_is_mini()` (wraps `scanner_role.is_primary(machine_profile.registry_id())`, catches any exception, returns `False`).
2. `lib/morning_brief.py`: add `_read_text(path) -> str | None` helper (missing/`OSError`/`UnicodeDecodeError` → `None`, else file content).
3. `lib/morning_brief.py`: add `_digest_texts(dirpath, day) -> list[str]` — appends `{day}-merged.md` (local), then `brief_fallback.read_remote(brief_fallback._infer_remote_path(dirpath / f"{day}.md"))` unless `_is_mini()` is true, then `{day}.md` (local) — each only if non-`None`/non-empty.
4. `lib/morning_brief.py`: add `_ITEM_PREFIX_RE`, `_BOLD_ITEM_RE`, `_LOOKS_LIKE_ITEM_RE`, and `_first_item(paragraph) -> str | None` (bullet/number-prefix tolerant, bold-title tolerant, rejects non-item lead-in paragraphs).
5. `lib/morning_brief.py`: add `_RESEARCH_SECTIONS = ("Directly Relevant", "Lateral Finds", "Tools & Repos")` and `_research_item(text) -> str | None` (per-heading, per-paragraph scan using `_first_item`).
6. `lib/morning_brief.py`: rewrite `_research_idea(now)` to iterate `_digest_texts(CLAUDE / "research-digest", day)` and return the first `_research_item()` hit, else `None`. Leave `_digest_idea`/`_first_paragraph` untouched (out of this ticket's scope).
7. Write and pass tests 1–20 against the above.
8. `lib/session_start_report.py`: add a `_QUARANTINE_MARKER` constant (or reuse `brief_fallback`'s literal) and update `_check_digest()` to read with the same `OSError`/`UnicodeDecodeError` guard, check the marker before the "ready" branch, and return a "held back (quarantined) — see ~/.claude/quarantine.md" line instead.
9. Write and pass tests 21–25.
10. Run the full `lib/tests/` suite (not just the new/changed files) before considering this done, per the full-suites-before-merge rule.