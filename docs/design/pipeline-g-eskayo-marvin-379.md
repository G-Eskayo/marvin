## North-star fit

**Reuses, before adding anything:**
- `lib/evidence_capture.py:_capture_ios` (the existing boot → appearance → launch → screenshot loop, marvin#374) — recording is added as one more step per scene inside that same loop, not a parallel pipeline.
- `lib/evidence_capture.py:_with_build_folder` / its cleanup — the raw `.mov` goes inside the already-cleaned-up `derived` tmp dir, so the existing "~1 GB per build, always removed" guarantee (`test_the_simulator_build_folder_is_removed_after_capture_and_after_failure`) covers recordings too, free.
- `lib/evidence_capture.py:_kill_group` (the process-group SIGKILL `run_timed` already uses for a hung test) — reused for a `recordVideo` process that won't stop.
- The exact ffmpeg two-pass palette filter already shipped in `dashboard/scripts/merge_motion_evidence.mjs:144-145,238` ("ffmpeg, palette" — literally the ticket's own wording). Ported to Python rather than reinvented.
- `lib/mr_raiser.py:_format_dev_evidence` and `dashboard/electron/main/pr_images.js` (`mediaOnLine`'s `VIDEO_EXT` check on the *extension*, not a separate field) — both already render any `{"path","caption"}` item generically, including `.gif`/`.mp4`, and `pr_images.py`'s `_IMAGE_FILE` regex already treats them as satisfying `NO_UI_EVIDENCE`. **No changes needed in either file or in the merge gate** — confirmed by reading all three, not assumed.
- `lib/project_profile.py:Measurer.evidence`'s existing try/except around `capture_ios_simulator` (`EnvMissing`/`RuntimeError` → `{"na": False, "error": ...}`) — a recording failure is deliberately left to raise through this *same* path rather than inventing a new partial-success shape, so "failures are reported, never silently skipped" is satisfied with zero new code in `project_profile.py`.

**Simplest sufficient approach:** nest the new config as `evidence.dev.ios_simulator.recordings: [{"scene", "seconds"}]` (inside the config object `capture_ios_simulator` already receives), rather than the ticket's illustrative top-level `evidence.recordings` path, which would require threading a new argument through `Measurer.evidence()` for no benefit. One failure mode (raise → existing handler reports it) instead of two (screenshots can fail one way, recordings another) is the Colton-check answer here: same principle, no new machinery.

**Resource cost:** spends Mini build-slot time (recording `seconds` + two ffmpeg passes per declared scene×appearance) only for projects that opt in via `evidence.dev.ios_simulator.recordings`; profiles that don't set it do zero extra work (verified by a test asserting `popen`/ffmpeg are never invoked when the key is absent). Saves reviewer time and prevents the "Gil found a design change on his phone he'd never seen" failure mode (memory: `feedback-simulator-screenshots-in-tickets`) for anything that moves.

**More capable, not more passive:** the owner no longer has to run the app himself to see motion-based changes; he's shown the real recording and still makes the look/approve call.

## Decisions

None. The owner's 2026-12-03 comment already narrowed scope (iOS only; Playwright/dashboard video and the "stills-only" warning explicitly deferred to a follow-up ticket) and fixed the mechanism (`simctl recordVideo`, ffmpeg palette GIF + MP4, size caps, PR links, reported failures). The one open implementation choice (exact profile key path) is ordinary engineering judgment, not something needing a button-click.

## Tests first

All in `lib/tests/test_ios_evidence.py`, extending the existing `FakeRun`/`CFG` fixtures with a `FakePopen` for the long-running `recordVideo` process.

1. **Happy path:** one scene's `recordings: [{"scene": "main", "seconds": 8}]` alongside the existing 2-scene CFG → the 4 existing screenshot entries are unchanged (regression guard), plus 4 new entries (GIF+MP4 × light+dark) for `main` only, with correct relative paths/captions; `recordVideo` invoked with the right simulator target and duration; ffmpeg invoked once per format with the expected filter graph.
2. **No `recordings` key (today's default, every existing profile):** `popen` and ffmpeg are never called — zero behavior change for projects that haven't opted in.
3. **Empty `recordings: []`:** same as above — not an error.
4. **Simulator already busy / a second recording in progress (two tickets at once):** `recordVideo` itself exits non-zero immediately (simctl's real "one is already in progress" wording) → raises `RuntimeError` naming the reason; screenshots already taken are not fabricated as a silent partial success (whole call raises, same contract as an existing screenshot-build failure).
5. **Recording never stops (SIGINT ignored):** `FakePopen.wait()` raises `TimeoutExpired` until `kill()` is called → capture still completes (doesn't hang the ticket), reusing `_kill_group`.
6. **ffmpeg missing:** `shutil.which` monkeypatched to `None` → raises `RuntimeError` mentioning ffmpeg, before attempting any `run(["ffmpeg", ...])`.
7. **Scene crashes mid-recording (truncated/empty/garbage `.mov`):** the stopped file has no valid MOV/MP4 atom header → raises `RuntimeError` ("no playable video"), not a broken link shipped silently.
8. **GIF over the 8 MB cap:** fake ffmpeg writes an oversized GIF → raises `RuntimeError` naming the cap and actual size.
9. **MP4 over the 50 MB cap:** same, for MP4.
10. **Malformed `recordings` config (bad/empty/malformed input):** parametrized `ValueError` for: entry referencing an unknown scene name, missing `seconds`, zero/negative `seconds`, non-dict entry.
11. **Cleanup after success and after failure:** no `*.mov` (or the `derived` recording-tmp dir) survives under `tmp_path` in either case — extends `test_the_simulator_build_folder_is_removed_after_capture_and_after_failure`.
12. **Pipeline-level "never silently skipped":** extends the existing `test_a_capture_failure_is_reported_not_raised` pattern — monkeypatch `ec.capture_ios_simulator` to raise a recording-flavored error; `Measurer.evidence()` still returns `dev["na"] is False and "<the reason>" in dev["error"]`. This is a regression/confidence test confirming the existing mechanism already covers the new failure mode, not new production code.
13. **PR body renders both formats, pinned to the commit:** extends `test_the_pr_body_shows_each_screenshot_pinned_to_the_pushed_commit` with a `.gif` and a `.mp4` entry in `screenshots` → `_format_dev_evidence` emits both as pinned `raw.githubusercontent.com` markdown images, confirming (not assuming) that `mr_raiser.py` needs no changes.

## Task List

1. Add `MAX_GIF_BYTES` / `MAX_MP4_BYTES` constants and a MOV-magic-byte sanity check (`_looks_like_a_video`) to `lib/evidence_capture.py`.
2. Add `_record_scene(run, popen, sleep, raw_mov, seconds)`: launches `xcrun simctl io booted recordVideo`, sleeps, SIGINTs, falls back to `_kill_group` on timeout, validates the result.
3. Add `_convert_recording(run, raw_mov, gif_path, mp4_path)`: checks `ffmpeg` is on PATH, runs the two ffmpeg passes (palette GIF + MP4, ported from `merge_motion_evidence.mjs`'s filter graph), enforces the size caps.
4. Validate `cfg.get("recordings", [])` up front in `capture_ios_simulator` (unknown scene, missing/non-positive `seconds` → `ValueError`), and thread a `popen=subprocess.Popen` parameter through `capture_ios_simulator` → `_with_build_folder` → `_capture_ios`.
5. In `_capture_ios`'s existing per-appearance/per-scene loop, after the screenshot, record+convert any scene named in `recordings`, appending GIF and MP4 entries (`{"path","caption"}`) to the returned `shots` list.
6. Write the tests in the "Tests first" list (all in `lib/tests/test_ios_evidence.py`).
7. Update `config/playbooks/ios-app.md` (line ~33-37) and `config/playbooks/ios-app.json` (`look-proof.executor_with_capture`) to describe automatic recording capture, per the playbook's own "change both together" rule.
8. Run the full `lib/tests/` suite plus `lib/tests/test_pr_images.py`/`test_mr_raiser.py` to confirm no regressions, since items 12-13 are reuse-confirmation tests against unmodified files.