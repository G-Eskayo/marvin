## North-star fit

This ticket is **already built and merged to main**, directly by Gil (not through the pipeline), in commit `2b0bb590` ("DesktopLive rebuilds windows on screen changes and reloads a page that stops drawing (#175, #176)", 2026-10-06), which `git merge-base --is-ancestor 2b0bb590 HEAD` confirms is an ancestor of this worktree's current HEAD. This is the same shape of outcome the owner already recorded on sibling ticket #174: built directly, ticket left open/mislabeled. Existing pattern reused (none to add — it's already there):

- `brain-map/DesktopLive/Recovery.swift:33` `reconcile(screens:windows:) -> WallpaperPlan` — pure function, screens in, windows out (create/resize/remove), AppKit-free so it's testable with plain values.
- `brain-map/DesktopLive/main.swift:224` `applyReconcile(reason:)` — calls `reconcile`, creates/resizes/removes real `NSWindow`s via `makeWindow(for:id:)` (`main.swift:178`), and on `main.swift:246-248` logs `"windows-rebuilt"` with `reason`, `before`, `after` (`windowSet()`), and `screens` (`screenSet()`).
- `main.swift:217` `scheduleReconcile(_:)` — debounces the ~60/sec duplicate `didChangeScreenParametersNotification` bursts seen after wake, applying one reconcile once events go quiet.
- `main.swift:285-330` `observeSystemEvents()` — wires `willSleep`/`didWake`/`screensDidSleep`/`screensDidWake`/`sessionDidResignActive`/`sessionDidBecomeActive`/`didChangeScreenParametersNotification` to `scheduleReconcile`, and `SIGTERM` handling so launchd's keep-alive relaunches the agent (and thus re-applies reconcile from current screens) across a real logout/login without a manual restart.

Checking the ticket's own acceptance criteria against this code:
- "one wallpaper window matching its frame per screen" → `reconcile()`'s create/resize/remove semantics, verified by `RecoveryTests.swift` (attach/detach/resize/fresh-start cases).
- "sleep/wake and logout/login redraws without manual restart" → wake/session notifications trigger `scheduleReconcile`; a real logout kills the agent, launchd's `KeepAlive` relaunches it, `applicationDidFinishLaunching` reconciles against the screens present at that moment.
- "each rebuild logged with before/after screen set" → `main.swift:247` logs exactly `before`/`after`/`screens`/`reason`.
- "a test or script covers the reconcile logic" → `brain-map/DesktopLive/tests/RecoveryTests.swift`, wired into `test.sh:9-11`, covering: unchanged (no-op), attach, detach, resize, and cold-start-with-no-windows.

No further code is the simplest sufficient approach here — writing new code to satisfy criteria the shipped code already satisfies would be pure duplication, spending tokens and review effort for zero capability gain, and risks a regression PR against working logic. It leaves the user (Gil) more capable only if the duplicate effort is caught now, before a second implementation is attempted and reviewed.

This ticket should be **closed with the commit cited as evidence**, not built, exactly as #174 was resolved on 2026-12-03 ("Backlog triage ... Already built").

## Tests (none to write — already covered)

Not applicable: no code is being added. The existing `RecoveryTests.swift` already covers every case in the ticket's acceptance criterion 4, matched against the kind of misuse a "how we'll try to break it" section would ask for:
- unchanged screen set → no rebuild (idempotency / duplicate-notification storm from wake)
- display attached → exactly one new window, existing window untouched
- display removed → its window removed, others untouched
- frame changed in place (resolution/arrangement change, same display id) → resize, not recreate
- cold start with zero windows held → one window created per screen, in screen order

Gaps not covered by existing tests, and not required by this ticket: true concurrency (two notifications racing) is handled by `scheduleReconcile`'s single-work-item debounce rather than tested directly; stale state (a window surviving process restart) can't occur since `windows` is rebuilt fresh each launch. Since no code changes, these would only be worth adding if a *new* defect is found — none was.

## Decisions

None. There is no design choice for the owner to make here: the finding is factual (code exists, tests exist, both match every acceptance criterion), not a judgment call.

## Task List

TOO_VAGUE: not applicable — this is not a vagueness problem. The ticket is concrete and already fully implemented and tested on main (commit `2b0bb590`), so there is no implementation task list to write. The only action item is administrative: close #175 citing `2b0bb590`, `brain-map/DesktopLive/Recovery.swift`, and `brain-map/DesktopLive/tests/RecoveryTests.swift` as evidence, and remove `ready-for-agent` so the pipeline doesn't attempt to rebuild it — the same resolution already applied to sibling ticket #174 on 2026-12-03.