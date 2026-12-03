1. Extract `renderFrame`'s result-parsing into a pure, testable function in `Recovery.swift`; keep `main.swift`'s `renderFrame()` as a thin caller.
2. Add the 3 new `RecoveryTests.swift` cases (malformed/nil result, JS error, negative frame count) described above.
3. Harden `install.sh`'s old-job cleanup so a real `bootout` failure (not "wasn't loaded") is logged instead of swallowed by the blanket `|| true`.
4. Run `brain-map/DesktopLive/test.sh` end-to-end and confirm all four stages pass (`EventLogTests`, `RecoveryTests`, `ActivityTests`, `main.swift` typecheck).
5. Run `brain-map/install.sh` on the Mac mini and on the MacBook (an operator/deployment step, not a code change) to actually unload and delete any lingering `com.marvin.desktoplive-restart.plist`, satisfying AC3's "unloaded on both Macs" in practice, not just in code.
6. Manually verify AC1 on one Mac: kill the app's WebKit content process, confirm `page-process-died` + `page-reload` appear in `~/.claude/logs/desktoplive.log` and the wallpaper redraws within 30s.
7. Manually verify AC2: force the page to stop reporting `framesDrawn` (e.g. temporarily break `window.renderFrame` in a test copy of the page), confirm a `page-reload reason "not drawing"` line appears within the liveness window (~25s) and the page recovers.
8. Confirm AC4 needs no action (already satisfied in `~/.claude/suggestions.md`) and leave it alone.
9. Close issue #176, referencing commit `2b0bb590` as the implementation plus this verification pass, so the tracker matches reality.