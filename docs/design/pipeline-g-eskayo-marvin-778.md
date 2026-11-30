## North-star fit

- **Reuses before adding anything new:** `dashboard/src/lib/saved_state.js`'s `readSaved`/`writeSaved` (storage-missing/throwing/quota-safe, already used by `WorkshopTab.jsx` and `MrReview.jsx`) for every piece of persisted UI state — the active tab, and the three drafts. The file-watch `triggerHub` (`dashboard/electron/main/triggers.js`, already driving `docs`/`outbox`/`activity` topics per CONTEXT.md "Triggers over polling") for the new-build signal, instead of inventing a socket or polling loop. `lib/instance.py:feature_enabled()` / `instance.js:featureEnabled()` (ADR 0071, already shared by Python and Electron) for the demo-hold flag — zero new Python needed to *read* it. `dashboard_rebuild.py:decide()`'s existing pure-function/`_facts()` split (ticket #443) extended with two new inputs rather than restructured. The grep-based text-assertion style already used for this exact script in `lib/tests/test_rebuild_script.py`.
- **Simplest sufficient approach:** one sentinel file + one trigger topic (`update`) carries the "a build is staged" signal into the running app — no new transport. One atomic `mv` replaces the unsafe `rm -rf; cp -R` pair, which removes the half-deleted-bundle risk as a side effect of making the install correct, not as separate machinery. The SHA is baked into the bundle once via Vite's existing `define`, and the same value is written into the sentinel, so both halves (banner-before-restart, toast-after-restart) read one source of truth.
- **Resource cost:** no new intervals, sockets, or polling (`dashboard/test/polling_guard.test.js` would fail a recurring timer; the 10-minute idle check is a one-shot `setTimeout` armed on `blur` and cleared on `focus`, not a poll). Saves the 9 s boot replay and in-tab work that today's quit-and-relaunch throws away on every merge.
- **Phone-OS fit:** an app that survives its own updates without losing what you were doing, and announces readiness rather than seizing control, is the more OS-shaped behavior (reachable, non-disruptive, proactive but not presumptuous).
- **More capable, not more passive:** the owner chooses *when* to take the update (or none of it, via demo-hold) instead of the app deciding for him mid-task or mid-demo.
- **Recorded-decision check:** CONTEXT.md:864-866 currently documents *"Trade-off accepted: the relaunch drops unsaved in-tab edits (Portfolio)"* as a settled decision. This ticket's whole point is to stop accepting that trade-off — the line is now wrong and must be corrected as part of this PR, not left contradicting the new behavior.

## Tests to write first

**Python — `lib/tests/test_dashboard_rebuild.py`** (extends existing pure `decide()` tests):
1. `test_demo_hold_skips_rebuild_entirely` — `demo_hold=True` returns `"skip"` even when far behind and nothing else would skip it.
2. `test_demo_hold_off_resumes_normal_rebuilds` — same stale inputs with `demo_hold=False` still rebuild (no latent bug from adding the flag).
3. `test_a_second_merge_while_one_is_staged_overwrites_the_staged_build` — `staged_ts` equal to the current `dashboard_commit_ts` means "skip" (nothing new to stage); a `dashboard_commit_ts` newer than `staged_ts` still means "rebuild" (second build wins, doesn't get stuck waiting for someone to click Restart).
4. `test_a_corrupt_instance_json_is_never_treated_as_demo_hold` — reuse of `feature_enabled`'s existing corrupt-config→blank behavior; add one `_facts()`-level test that a bad `instance.json` still produces `demo_hold=False`.
5. (misuse) `test_every_decision_still_carries_a_reason` extended to cover the two new kwargs.

**JS — new `dashboard/src/lib/update_status.js` + `dashboard/test/update_status.test.js`:**
6. `applyUpdateTrigger` always replaces the previous pending update with the new one (never stacks) — "one prompt, not two, second build wins" at the renderer-state level.
7. `parseUpdateSentinel` returns `null` on missing file, empty file, and malformed/truncated JSON — never throws (bad/malformed input).
8. `shaToast(savedSha, currentSha)`: no saved SHA (fresh install) → don't show; different SHA → show once; same SHA → don't show again on a plain relaunch.
9. `shouldAutoRestart`: not pending → false; pending but focused → false; pending, blurred, under 10 min → false; pending, blurred, ≥10 min → true; demo-hold on while a stale pending update somehow lingers → false (defence in depth, even though demo-hold normally prevents a pending update from existing at all).
10. A stale sentinel whose `sha` equals the running build's own `__BUILD_SHA__` is dropped silently (self-heal after "killed mid-swap, swap had already completed") — no banner, no retry loop.

**JS — `dashboard/scripts/rebuild_and_install.sh` via `lib/tests/test_rebuild_script.py`-style text assertions** (new file or extended, e.g. `test_rebuild_script_update_flow.py`):
11. The final install into `$DEST` is a single `mv -f ... "$DEST"` and the script never has `rm -rf "$DEST"` immediately followed by `cp -R "$SRC" "$DEST"` for the live path — kills the half-deleted-bundle window outright, so the "kill mid-rebuild" break-it case is closed by construction.
12. `osascript -e 'quit app "MARVIN"'` only runs inside the "app not running" branch (guarded by a `pgrep` check) — an open app is never quit by a rebuild. (Covers "never closes it without the user choosing to.")
13. The existing `on_error`/`trap` region still wraps the new staging/mv logic (a permissions failure on `/Applications` is still recorded by `error_log.py` and backed off, not swallowed).

**JS — `dashboard/electron/main/update.js` (new) + test:**
14. `createUpdateHandlers().restartNow()` called twice in quick succession performs the swap+relaunch exactly once (a person double-clicking Restart; concurrency/misuse case).
15. Restart when the staged bundle no longer exists on disk (manually deleted, or already consumed) is a no-op that clears the stale pending state, not a crash.
16. `setDemoHold` round-trips through `instance.json`'s `features.demo_hold`, and a parse-failed config throws the same `'Config file is corrupted or invalid'` as the existing `setFeature` (reuse of that guard, same failure shape).

**JS — new `dashboard/src/lib/draft_persistence.js` + test:**
17. `draftKey(kind, repo, number)` is stable and distinct per kind/target (Support reply vs. follow-up vs. ticket comment vs. Decisions draft on the same ticket never collide).
18. A draft round-trips through a fake storage, and a `null`/throwing storage degrades to "no draft" rather than crashing (same contract `saved_state.js` already guarantees — this just confirms the wiring doesn't bypass it).
19. `restoreDraft` for Decisions never resurrects a draft whose signature (`answersSignature`) no longer matches the current questions — it must not fight the existing `followGithub` staleness check.

**App.jsx tab persistence — `dashboard/test` (new pure helper, e.g. folded into `lib/tabs.js`):**
20. `restoreTab(saved, role)`: an unknown/garbage saved tab id falls back to `'metrics'`; a known id (including `'support'`) is honored regardless of role (matches today's render logic, which doesn't gate content on role either).

## Decisions

<!-- marvin:decisions -->
### demo_hold_placement: Where should the demo-hold switch live?
- [ ] In the header, always visible next to the working indicator — fastest to reach right before going on stage
- [ ] In the Health tab, next to Parallel tickets (`ParallelToggle.jsx`) — keeps the header uncluttered, one more click away

### idle_signal: Does "idle and unfocused for 10 minutes" require macOS-level idle time, or is the window losing focus enough?
- [ ] Window blur alone (10 minutes unfocused, regardless of what the user is doing on the Mac otherwise)
- [ ] Window blur **and** `powerMonitor.getSystemIdleTime()` both past 10 minutes (won't restart while the user is actively doing something else on the same Mac)

## Task List

1. **`lib/instance.py` / `instance.js`**: no new code to read `demo_hold` (reuse `feature_enabled("demo_hold")` / `featureEnabled('demo_hold')`); add a dedicated `setDemoHold` writer in `instance.js` (separate from `setFeature`'s `KNOWN_ADDONS` allowlist, since demo-hold isn't an add-on) that writes `features.demo_hold` and reuses the existing corrupt-config guard.
2. **`lib/dashboard_rebuild.py`**: add `demo_hold` and `staged_ts` params to `decide()`; update `_facts()` to read `instance.feature_enabled("demo_hold")` and the sentinel file's mtime; write the Python tests above first (red), then make them pass.
3. **`electron.vite.config.js`**: inject `__BUILD_SHA__` via Vite `define`, sourced from `process.env.MARVIN_BUILD_SHA` (set by the rebuild script) falling back to a live `git rev-parse --short HEAD` for `npm run dev`/manual builds.
4. **`dashboard/scripts/rebuild_and_install.sh`**: compute and export the SHA; build into `$DEST.new`; branch on `pgrep` for the running app — not running: atomic `mv` into `$DEST` and relaunch as today; running: leave `$DEST` untouched, write the sentinel JSON (`sha`, `stagedAt`) under `~/.claude/logs/`. Add the shell text-assertion tests above first.
5. **`dashboard/electron/main/update.js` (new)**: sentinel read/parse (`parseUpdateSentinel`), `createUpdateHandlers()` exposing `status()`, `restartNow()` (atomic swap + `app.relaunch()`/`app.exit()`, idempotent against double-calls, self-heals a stale/missing staged bundle), `setDemoHold()`. Wire into `index.js` next to `createInstanceHandlers()`; register `triggerHub.watchFiles('update', ...)` on the sentinel's directory. On startup, swap in a lingering staged bundle left from a killed prior session before showing the window.
6. **`dashboard/src/lib/update_status.js` (new)**: `applyUpdateTrigger`, `shaToast`, `shouldAutoRestart` — pure, tested first.
7. **Preload**: expose `window.api.update = { status, restartNow, setDemoHold, onUpdate }` following the existing `triggers.on` / `instance` shape.
8. **`App.jsx`**: persist/restore `activeTab` via `saved_state.js` (`restoreTab` helper in `lib/tabs.js`); mount a small update banner ("Update ready: Restart now / Later") driven by `window.api.update`; wire the blur/focus one-shot 10-minute timer in the main process (not the renderer) since it owns the actual restart; add the demo-hold switch at the location the Decision above settles.
9. **`dashboard/src/lib/draft_persistence.js` (new)**: `draftKey`, `restoreDraft`, `saveDraft`, `clearDraft` wrapping `saved_state.js`. Wire into `SupportTab.jsx` (reply draft `:319`, follow-up draft), `ProjectBoard.jsx`'s `TicketReply` (`:388`), and `Decisions.jsx`'s draft (`:142`), clearing on successful send/submit.
10. **CONTEXT.md**: correct the "Trade-off accepted: the relaunch drops unsaved in-tab edits" line (864-866) to describe the new stage-and-prompt behavior, and add the `update` topic to the "Triggers over polling" list alongside `docs`/`outbox`.
11. **Screenshots**: capture the update banner and the demo-hold switch at 900 px and 1440 px for the PR, per the acceptance criteria.
12. **Manual verification** (can't be unit-tested headlessly): actually trigger a staged update against a running installed `MARVIN.app` on the dev machine and confirm the live swap-and-relaunch behaves as expected before marking this done — the two prior automated attempts both failed verification, so this step is load-bearing this time.