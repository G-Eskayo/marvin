## North-star fit

- **Reuses:** `wezterm_cli.Wezterm.list_clients()` / `.focused_panes()` (`lib/wezterm_cli.py:199-211`, already built for marvin#1059) for "last focused"; `marvin_session._live_chats()` (`lib/marvin_session.py:232-236`, already built for marvin#1063's `find_chat`) for "most recently active live Claude session" — `session_work.live_chats()` already joins each chat with its `window_id` and `seen_at`, and already excludes helper tabs (`session_work.py:342`, `MARVIN_HELPER_TAB` check), so no new data plumbing is needed anywhere. `_windows(wez)` (`lib/marvin_session.py:117-123`, pane→window map) is reused unchanged. No new abstraction, no new file.
- **Simplest sufficient approach:** one small pure function, `_best_window(windows, chats, focused)`, slotted into the existing `_saved_window` → `_try_spawn` → fallback chain in `open_in_wezterm` (`lib/marvin_session.py:147-170`). It only runs when the saved window is unusable and the GUI identity is known — the existing identity-safety invariant is preserved, not weakened.
- **Resource cost:** one extra `wez.list_clients()` call, only on the already-rare path where the remembered window is gone (crash, restart, closed window) — not on the common "second press" path. `_live_chats()` is already paid for elsewhere in the same module; no new network/process cost pattern introduced.
- **North star 2/3 fit:** directly removes a "hunt across windows" failure mode — confirmed correct, not assumed: `helper_tab.py` has its own `pick_window` and never calls `open_in_wezterm`, so "helpers unchanged" requires no code change there, only a test proving `_live_chats()`/`_best_window` never mistakes a helper-tab-only window for a chat window.
- **More capable, not more passive:** Gil keeps working in the window he's already in instead of having to notice and close/merge a stray second window — pure friction removal.

## Where this changes existing (now-wrong) test assertions

Several current tests in `lib/tests/test_marvin_session.py` encode the exact bug this ticket fixes: when the saved window is unusable but *some other* WezTerm window is already open, today's code always opens a brand-new window. That is precisely what "What to build" overturns. These will be rewritten, not just extended:
- `test_a_second_press_opens_a_tab_in_the_window_the_first_press_opened` — must start from an empty WezTerm so its "first press opens new" assertion still holds for the right reason (no window existed), not because fallback was skipped.
- `test_a_closed_marvin_window_means_the_next_press_opens_a_new_window` — per acceptance criterion 3, this must now assert it joins the *other* open window instead.
- `test_after_wezterm_restarts_a_reused_window_id_is_never_trusted` — per acceptance criterion 2, must now assert it joins the open window (via fallback, never via the stale saved pointer — the identity check must still fire and be provably bypassed, not satisfied).
- `test_a_corrupt_or_foreign_state_file_is_ignored_not_fatal` — with window 0 already open, must now assert reuse of window 0, not "new window", while still proving the corrupt file doesn't crash.

`test_unknown_wezterm_identity_never_reuses_a_window` stays as-is: it is the proof that the new fallback is gated on `gui is not None`, the same identity-safety rule `_saved_window` already uses.

## Tests to write first (red before any implementation)

New pure-function tests for `_best_window(windows, chats, focused)` (no `FakeWezTerm` needed):
1. Several windows open, two have live chats — the one with the larger `seen_at` wins (acceptance criterion 4, first half).
2. Several windows open, none has a live chat, one pane is in `focused` — the focused window's wins (criterion 4, second half).
3. Several windows open, no chats, no focus info — falls back to "any open window" (criterion 3 / 5).
4. No windows at all (`windows == {}`) — returns `None` regardless of chats/focus (criterion 5; "only open a new window when WezTerm has none").
5. A window with only a helper-tab pane and another with a real chat — the chat window wins because the helper pane never appears in `chats` (the "How we'll try to break it" helper-tab attack; this proves `_live_chats()`'s existing helper-tab exclusion is sufficient, not a new filter).
6. A chat's `window_id` that isn't in the live `windows` set (stale/foreign) is ignored, not chosen (misuse case the ticket's list didn't name: a chat record pointing at a window that no longer exists in this GUI).
7. Malformed chat rows (`window_id` missing, a string, a bool, `seen_at` missing/`None`) never crash and never win over a well-formed one (bad/malformed-input case).

Integration tests through `open_in_wezterm` + extended `FakeWezTerm` (add `list-clients` support, default no clients):
8. Dashboard crashed, WezTerm still open with a session nobody told MARVIN about (no saved file, or a saved file whose window is gone): the session's window is joined (criterion 1 / "kill -9 dashboard, reopen, press New chat" attack).
9. WezTerm restarted (new GUI identity, saved file now mismatched) with one window open: that window is joined (criterion 2 / "quit WezTerm, reopen by hand, press New chat" attack).
10. Saved window closed, another untouched window open, no chat/focus signal: the open window is joined, not a new one (criterion 3).
11. Unknown GUI identity (`gui is None`): never reuses any window, always opens new — confirms the identity gate still holds (existing test, re-run unchanged).
12. No WezTerm windows anywhere: new window opens / WezTerm starts, exactly as today (existing tests, re-run unchanged).
13. Two quick presses still land in the same window — the `fcntl.flock` section is untouched; existing concurrency test re-run unchanged (criterion 6).
14. Stale state file whose `window_id` was reused by a new WezTerm GUI for an unrelated window: `_saved_window`'s GUI-identity check still refuses it, and the fallback — not the stale pointer — decides the outcome (the explicit "stale state file" attack).

No Decisions needed — the issue fully specifies the selection order (live session → last-focused → any window → new window), and the existing code already carries every signal needed to implement it.

## Task List

1. Add `_best_window(windows: dict[int, int], chats: list[dict], focused: set[int]) -> int | None` to `lib/marvin_session.py`, next to `_saved_window`: live-chat `window_id` with max `seen_at` → else a `focused` pane's window → else any window in `windows.values()` → else `None`.
2. In `open_in_wezterm`, compute `windows = _windows(wez)` once and reuse it for both `_saved_window(...)` and the new fallback; add a `chats: Callable[[], list[dict]] | None = None` parameter; when `_saved_window` returns `None` and `gui is not None`, set `window = _best_window(windows, (chats or _live_chats)(), wez.focused_panes())` before the existing `_try_spawn`/new-window logic.
3. Extend `FakeWezTerm` in `lib/tests/test_marvin_session.py` to answer `list-clients` (a `focused` constructor arg, default `[]`) so `focused_panes()` works without raising.
4. Write the new `_best_window` unit tests (items 1–7 above).
5. Rewrite the four existing tests called out above to match the corrected behavior, each passing an explicit `chats=lambda: [...]` to stay hermetic (never hitting the real `session_work` store).
6. Write the new integration tests (items 8–10, 14 above); re-run items 11–13 unchanged to prove no regression.
7. Run `lib/tests/test_marvin_session.py`, `lib/tests/test_wezterm_cli.py`, `lib/tests/test_session_work_chats.py`, and `lib/tests/test_helper_tab.py` together to confirm the helper-tab path and session-store joins are unaffected.