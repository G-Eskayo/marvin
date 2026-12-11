## North-star fit

**Reuses:** everything the ticket asks for already exists and is already merged into this worktree's `HEAD` (and `origin/main`): commit `2b0bb590` ("DesktopLive rebuilds windows on screen changes and reloads a page that stops drawing (#175, #176)", 2026-10-06) added exactly this — `Liveness` in `brain-map/DesktopLive/Recovery.swift`, the wiring in `brain-map/DesktopLive/main.swift` (`checkLiveness()`, `webViewWebContentProcessDidTerminate(_:)`, `load(_:)`), and `brain-map/install.sh`'s removal/unload of `com.marvin.desktoplive-restart`. I verified `git merge-base --is-ancestor 2b0bb590 HEAD` is true, so this is not stale branch content — it's live in the checkout. No existing pattern needs duplicating; nothing new needs writing to satisfy the stated "What to build."

**Simplest sufficient approach:** do not re-implement. Verify the existing implementation against each acceptance criterion, close two small, genuine coverage gaps found while reading it (below), confirm the two acceptance criteria that are deployment actions rather than code (actually unloading the old job on both Macs; running the Swift test suite) with the owner/operator, and close the ticket citing the commit that did the work.

**Where it spends/saves:** spends a small amount of token/agent time to verify and add 2 unit tests; saves a full re-implementation (would have duplicated ~90 lines of already-correct, already-tested Swift and re-derived the same design). Re-building something already shipped would be pure waste against north star 1.

**Capability:** this is a reliability fix (ADR 0049/#136), not something the user does by hand — automating "notice a dead wallpaper and recover" is squarely in scope for MARVIN to own; it doesn't remove any judgment call from Gil.

## What's already satisfied (checked line-by-line against the code now in the worktree)

| Acceptance criterion | Status | Evidence |
|---|---|---|
| Killing WebContent → logged reload, wallpaper drawn ≤30s | **Done** | `main.swift:361-367` `webViewWebContentProcessDidTerminate` logs `page-process-died` then `page-reload reason "page process died"` and calls `load(webView)` immediately |
| Stalled page detected, reloaded, reason logged | **Done** | `Recovery.swift`'s `Liveness` (20s limit, `main.swift:85`), polled every 5s (`main.swift:171-173`), `checkLiveness()` logs `page-reload reason "not drawing"` |
| `com.marvin.desktoplive-restart` removed from repo, unloaded on both Macs | **Partly done** | Plist file is gone from `brain-map/launchd/`; `install.sh:59-63` does `launchctl bootout` + `rm -f` on every install run. But the *unload* only happens when `install.sh` is actually re-run on a given Mac — I can't verify from this worktree whether that's happened on both the Mac mini and the MacBook since 2026-10-06 (no `launchctl`/`hostname` access in this sandboxed session) |
| 2026-08-26 drift-workaround suggestion entry updated to point here | **Done** | `~/.claude/suggestions.md` already has an "Update 2026-10-06 (G-Eskayo/marvin#176)" paragraph under that entry |

Likely explanation for the issue still being open: `2b0bb590` was committed directly by Gil (not via a PR with a `Closes #176` keyword), so GitHub never auto-closed it. This looks like a tracking gap, not an unfinished feature.

## Two real gaps found while reading the code (not in the ticket, but real misuse cases)

1. **`main.swift:267-274` (`renderFrame`)** parses the JS bridge's return value inline (`(result as? NSNumber)?.intValue ?? -1`, plus a separate `error` branch) with no unit test — a malformed/non-numeric/negative `framesDrawn` or a JS evaluation error is only exercised live, never in `RecoveryTests.swift`.
2. **`install.sh:62`** (`launchctl bootout ... 2>/dev/null || true`) swallows *every* failure, not just "job wasn't loaded" — if `bootout` fails for a real reason (e.g. permissions), AC3's "unloaded on both Macs" silently fails with nothing in the logs to show it.

## Tests to write first

The ticket has no "How we'll try to break it" section, so these come from the acceptance criteria plus the misuse categories above; everything else the ticket describes is already covered by the existing `RecoveryTests.swift` (confirmed by reading it: unchanged/attach/detach/resize reconcile cases, liveness inside/past the limit, repeated frame count ≠ progress, counter reset after reload, pause/resume across sleep, forgotten window never reported).

1. Extract the frame-count parsing in `renderFrame` into a small pure function in `Recovery.swift` (e.g. `parseFrameResult(_ result: Any?, error: Error?) -> (frames: Int, state: String)`), then add cases to `RecoveryTests.swift`:
   - a non-numeric/`nil` JS result → treated as "missing" (frames -1), not a crash
   - a JS evaluation error → state `"error: <description>"`, never silently swallowed
   - a negative frame count from the page → treated as "missing", never fed into `Liveness.report` (today `renderFrame` already guards `frames >= 0`; the test should lock that in)
2. `install.sh`: after extracting the "unload old job" step into its own small function/block, test (in whatever harness `brain-map` already uses for shell, or a `shellcheck`-style assertion if none exists) that a `bootout` failure for a reason *other than* "no such process" is logged, not swallowed — i.e. only "not currently loaded" is the silent case.
3. Re-run the existing `brain-map/DesktopLive/test.sh` in full (`EventLogTests`, `RecoveryTests` including the two new cases, `ActivityTests`, and the `main.swift` typecheck) to confirm nothing regressed.

No test is needed for AC1/AC2's end-to-end behavior beyond what's already in `RecoveryTests.swift` — that would require a live WebKit process and is properly a manual verification step (below), not a unit test.

## Decisions

None. There is no design choice left for the owner to make — the design was already decided and built in ADR 0049 / commit `2b0bb590`. The two gaps above are small, unambiguous hardening fixes, not options.

## Task List

1. Extract `renderFrame`'s result-parsing into a pure, testable function in `Recovery.swift`; keep `main.swift`'s `renderFrame()` as a thin caller.
2. Add the 3 new `RecoveryTests.swift` cases (malformed/nil result, JS error, negative frame count) described above.
3. Harden `install.sh`'s old-job cleanup so a real `bootout` failure (not "wasn't loaded") is logged instead of swallowed by the blanket `|| true`.
4. Run `brain-map/DesktopLive/test.sh` end-to-end and confirm all four stages pass (`EventLogTests`, `RecoveryTests`, `ActivityTests`, `main.swift` typecheck).
5. Run `brain-map/install.sh` on the Mac mini and on the MacBook (an operator/deployment step, not a code change) to actually unload and delete any lingering `com.marvin.desktoplive-restart.plist`, satisfying AC3's "unloaded on both Macs" in practice, not just in code.
6. Manually verify AC1 on one Mac: kill the app's WebKit content process, confirm `page-process-died` + `page-reload` appear in `~/.claude/logs/desktoplive.log` and the wallpaper redraws within 30s.
7. Manually verify AC2: force the page to stop reporting `framesDrawn` (e.g. temporarily break `window.renderFrame` in a test copy of the page), confirm a `page-reload reason "not drawing"` line appears within the liveness window (~25s) and the page recovers.
8. Confirm AC4 needs no action (already satisfied in `~/.claude/suggestions.md`) and leave it alone.
9. Close issue #176, referencing commit `2b0bb590` as the implementation plus this verification pass, so the tracker matches reality.