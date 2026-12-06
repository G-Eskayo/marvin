Not relevant to this ticket. I have what I need to write the plan now.

---

## North-star fit

**Reuses before adding anything new:** `box_build.routes()` and `macos_reason()` (`lib/box_build.py:114,171`) already implement the label-override machinery (`linux-ok` / the existing `mac-only` entry in `MAC_LABELS`, `lib/box_build.py:74`) — the auto-decider plugs into the one spot (`routes()`'s label branch) instead of adding a parallel routing path. `dispatch_concurrency.can_start_box_build`, `choose_login`, and the Mac-side in-flight count (`lib/dispatch_concurrency.py:181,228`) already read the *configured* slot count generically — they need no change for a second slot. The live memory/disk probes inside `box_vm` (`lib/box_build.py:646-649`) already re-read `/proc/meminfo` and `shutil.disk_usage` at acquisition time, so a second concurrent VM is refused correctly with zero changes to that logic. For visibility, `lib/health_checks.py`'s `_result(cid, label, severity, detail, value=...)` pattern (used by ~40 existing checks, e.g. `check_pipeline_stalled`, `lib/health_checks.py:540`) is reused for the new box-lane card instead of inventing a new UI mechanism — it already renders in the dashboard's Vitals tab (`HealthDashboard.jsx`'s `CheckCard`) with no front-end work needed.

**Simplest sufficient approach:** the box's own physical VM-concurrency ceiling (`BOX_MAX_SLOTS`) becomes the single source of truth for how many lock files `box_vm` holds — no new SSH argument, no new config field. The auto-linux-safety check runs on data already fetched for every ticket in the queue (`title`/`body` from `gh_etag_cache.cached_issue_list`, `lib/gh_etag_cache.py:176`) — no new GitHub call.

**Resources:** removing `_box_fallback`'s label pre-filter (`lib/ticket_pipeline.py:1292-1294`) trades a cheap label-set check for a `routes()` call per queued ticket — but `routes()`'s first checks (opt-in, label, auto-text-scan) are pure string ops; the registry/Tailscale read it might reach is local, not network. No added token cost: this is dispatch-time Python, not a model call.

**Phone-OS fit:** more of MARVIN's own CPU/RAM goes to building MARVIN without spending the Claude plan, and the result (per-builder pass/send-back visibility) is the same kind of always-on, ambient status a phone-OS MARVIN would need to show without being asked.

**More capable, not more passive:** this doesn't touch what a person does; it makes an idle machine Gil already paid for do useful work automatically, and makes a previously invisible "why is the box empty" visible instead of requiring someone to go digging (as I just had to).

---

## What I found tracing `routes()` for #1242, #1231, #967 (AC 1)

None of the three ever reached `box_build.routes()` at all — the box lane itself is not the gap.

- **#1242**: labelled `ready-for-human`, not `ready-for-agent` (now closed). `ticket_pipeline._unclaimed_ready_tickets`'s `eligible()` (`lib/ticket_pipeline.py:186-190`) requires `ready-for-agent` in the label set — this ticket never entered any machine's queue, Mac or box.
- **#1231, #967**: both carry `needs-info` as well as `linux-ok`. `ticket_policy.needs_person()` (`NEEDS_PERSON_LABELS = {"ready-for-human", "needs-info"}`, `lib/ticket_policy.py:23`) makes `eligible()` exclude them too.

So all 3 were blocked by **ticket-state labels that have nothing to do with box routing**, before `_dispatch_one`'s unconditional `_box_route()` call (`lib/ticket_pipeline.py:1185`) or `_box_fallback`'s label-gated loop (`lib/ticket_pipeline.py:1281-1300`) ever saw them. This matches the issue's own observation: the pipeline log never says "not a box build: ... isn't labelled linux-ok" *about* these three, because they never reach that line — it only logs that reason for the many *other*, unlabelled ready tickets. Separately, `config/dispatch.json`'s `box_builds.slots` has been oscillating between `1` and `2` via direct file syncs since 2026-11-12 (each time it's `2`, `dispatch_concurrency.validate()` silently drops it to `0` — box builds off — exactly the bug `1378cde` fixed once already); right now it reads `1`, so the box is *not* currently blind to this, but nothing would have told anyone if it were.

**The actual "gap":** not a routing bug, but that none of this was visible. The fix is the Vitals card in AC 4, which will say *why* the box is idle (no eligible `linux-ok` ticket right now, N held by `needs-info`) instead of nothing.

## The AC 2 / ADR 0069 amendment-2 tension, and why the override makes it safe

The 2026-11-30 fix (marvin#1421, the "Amended" note in ADR 0069) deliberately stopped scanning a **labelled** ticket's text, because that scan vetoed real opt-ins on passing mentions ("dashboard", "vitest"). AC 2 asks for a new text-plus-planned-files scan — on its face the same failure mode. The resolution: the new scan only ever runs when **neither** `linux-ok` nor `mac-only` is present, to decide a default; once either label exists, `routes()` behaves exactly as today (no re-scan, confirmed by the existing test `test_linux_ok_beats_a_mac_word_in_the_text`). A human (or triage) labelling `linux-ok` remains "a deliberate call" that always wins. Concretely, *this very ticket's own body* names "macOS, Xcode, Swift, launchd, Electron packaging" while describing the feature, not touching any of them — under the auto-decider it would default to "stays on a Mac," which is exactly why the override exists and exactly how I'd expect Gil to use it here if he wants #1276 itself auto-tested on the box.

## Decisions
<!-- marvin:decisions -->
### scope4: AC 4's "pass/send-back rate" — how wide?
- [ ] A: Box-only. Add one new Vitals card for mac-mini-2012 (builds run, raised vs. sent-back, current lane-down reason) from the box's own existing `box-builds.jsonl`. The Macs get no new rate card (none exists today either) — smaller, ships now.
- [ ] B: All three builders. Also build a per-machine pass/send-back rate for mac-mini-1 and macbook-pro-1 (no existing source for this; would read ticket state the way `rework_status.collect()` does) so all three sit side by side on equal footing, as the ticket's "next to the Macs, with *their* pass/send-back rate" literally asks.

### lockdir: box_vm's new per-slot lock file name
- [ ] A: `~/.cache/marvin/box-build-slots/slot-N.lock` (new directory; cleanest, but changes the path the `isolated` test fixture and `test_two_builds_racing_for_the_slot_one_is_refused_busy` patch)
- [ ] B: Keep `BOX_LOCK` as the name but repoint it at a directory of the same shape, so existing references to the symbol need only a semantic (not textual) update

---

## Tests to write first

**AC 1 (trace + visibility)**
1. `test_box_lane_reports_why_its_idle_when_linux_ok_tickets_are_blocked` (new, `test_health_checks.py`): with one `linux-ok` ticket held by `needs-info` and no builds running, the new box-lane health check names the hold, not silence. (This is "the test for the reason I found" — the eligibility-gates-routing root cause itself is already covered by the existing `needs-info`/`ready-for-human` eligibility tests at `lib/tests/test_ticket_pipeline.py:796-811`, so I don't duplicate that.)

**AC 2 (auto-decide) — one test per break-it line, plus the misuse list**
2. `test_a_ticket_naming_launchd_deep_in_the_body_is_not_auto_routed` — break-it bullet 1 (launchd).
3. `test_a_ticket_naming_swift_deep_in_the_body_is_not_auto_routed` — break-it bullet 1 (Swift).
4. `test_an_unlabelled_ticket_that_only_touches_python_is_auto_routed` — replaces `test_an_unlabelled_ticket_stays_on_the_macs` (its fixture ticket, body `lib/ticket_stages.py`, is now a true positive for auto-routing; behavior intentionally changes).
5. `test_linux_ok_still_overrides_a_mac_word_the_auto_decider_would_catch` — the existing `test_linux_ok_beats_a_mac_word_in_the_text` must still pass unchanged; add a parametrize case built from this ticket's own body text as the adversarial example.
6. `test_mac_only_overrides_an_auto_decider_that_would_have_said_yes` — a Python-only-looking ticket, hand-labelled `mac-only`, still refused.
7. `test_no_files_named_defaults_to_staying_on_a_mac` — empty/short body, no mac words, no code spans: auto-decider says no (unknown isn't "confirmed safe").
8. `test_a_bare_word_in_prose_that_isnt_a_path_is_not_a_planned_file` — misuse: "run it" or "see Swift Playgrounds" style text without backticks/paths doesn't get treated as a planned file, and "Swift" as a word still trips the keyword scan (two separate mechanisms, both exercised).
9. `test_huge_or_malformed_body_does_not_crash_the_auto_decider` — misuse: a multi-MB body, a body that's not a string (`None`, an int), unicode/backtick-unbalanced text (`` ` `` with no closing tick) — never raises, defaults to "stays on a Mac."
10. `test_box_fallback_now_asks_about_unlabelled_tickets_too` — replaces `test_the_search_only_asks_the_box_about_tickets_labelled_linux_ok` in `test_ticket_pipeline.py`: with the pre-filter loosened, an unlabelled-but-auto-safe ticket further down the queue is reachable; `test_a_box_wide_refusal_stops_the_search_instead_of_asking_about_every_ticket` must still pass unchanged (the short-circuit logic is untouched).

**AC 3 (slots) — one test per break-it line, plus misuse**
11. `test_box_slots_are_off_one_or_two` — replaces `test_box_slots_are_off_or_one`; `BOX_MAX_SLOTS` becomes 2, `validate()` accepts 0/1/2 and rejects 3.
12. `test_the_shipped_config_slots_matches_box_capacity` — `config/dispatch.json`'s `box_builds.slots` validates and is non-zero under the new ceiling (extends the existing `test_the_shipped_dispatch_config_is_valid_and_turns_box_builds_on`).
13. `test_two_builds_racing_for_two_slots_both_run_a_third_is_refused_busy` — break-it 4 ("two VMs ... at once"): with `slots=2`, two concurrent `box_vm()` calls both get a slot and run; a third, concurrent with both, is refused `busy`. Replaces/extends `test_two_builds_racing_for_the_slot_one_is_refused_busy` (kept, explicitly with `slots=1`, to prove the single-slot case still works).
14. `test_a_crashed_slot_releases_its_lock_file` — misuse: a process holding slot 1 is killed (fd closed uncleanly); the next `box_vm()` call can still acquire that slot (flock releases on process death, same guarantee the single-lock version already had — confirm it still holds with N files).
15. `test_second_vm_refused_memory_when_the_first_already_took_the_headroom` — break-it 4 ("disk and memory checks refuse the second VM rather than starving the cold store"): `meminfo()` returns less `MemAvailable` on the second call (simulating VM 1 already running); the second `box_vm()` is refused `memory`, not given a slot that then fails mid-build.
16. `test_second_vm_refused_disk_when_the_first_already_took_the_headroom` — same for `disk_free_gb`.
17. `test_a_lock_dir_that_cannot_be_created_refuses_cleanly` — misuse: `lock_dir`'s parent isn't writable (permissions) → refused, not a crash/traceback.

**AC 4 (Vitals)**
18. `test_box_lane_health_check_shows_pass_and_sent_back_counts` — from a `box-builds.jsonl` fixture with a mix of `raised: true`, `raised: false` (real ticket failure), and `rest: "infra"` (excluded from the rate — infra retries aren't the ticket's fault, per `box_build._infra`'s own doc comment).
19. `test_box_lane_health_check_handles_missing_or_corrupt_log` — misuse: no log file yet, truncated last line, non-JSON line — never crashes, reports "no builds yet" rather than an error.
20. `test_box_lane_health_check_shows_red_while_the_lane_rests` — reuses `box_build.lane_down()`; a resting lane (e.g. `no-image`, `bot-token-rejected`) shows red with the plain-language reason, matching the severity vocabulary `HealthDashboard.jsx` already renders.

---

## Task List

1. **AC 1 — trace, no code bug to fix.** Write up the root-cause finding (ticket-state labels gate eligibility before box routing is ever consulted; the real gap is visibility) as the first commit: the new health check's docstring plus test 1. No change to `_unclaimed_ready_tickets`/`ticket_policy` — that gating is correct.
2. **AC 2 — auto-decide linux-ok.**
   - Add `auto_linux_reason(ticket) -> str | None` to `lib/box_build.py`, near `macos_reason`: scans title+body for the keyword set `{macos, xcode, swift, launchd, electron}` (whole-word, case-insensitive); extracts backtick-quoted, path-shaped spans as "planned files"; flags Mac-only extensions/dirs (`.swift .m .mm .h .xcodeproj .xcworkspace .entitlements .pbxproj .storyboard .xib .plist`, `ios/`, `macOS/`, `Sources/`, `dashboard/electron/`, `Podfile`, `Package.swift`); requires every named file to be `.py/.sh/.md/.json/.yml/.yaml/.txt/.cfg/.ini/.toml` to return `None` (linux-safe); no named files or any Mac signal returns the reason string. Never raises on malformed input (test 9).
   - Wire it into `routes()` (`lib/box_build.py:188-192`): when `LINUX_LABEL not in labels`, call `auto_linux_reason` and refuse on a reason; when the label *is* present, behavior is byte-for-byte unchanged. `macos_reason()` (and its existing `mac-only` entry) still runs unconditionally afterward — no new code needed for "mac-only forbids it both ways."
   - Loosen `_box_fallback`'s pre-filter (`lib/ticket_pipeline.py:1292-1294`): drop the `if label not in names(ticket): continue`, call `_box_route` for every ticket in `rest` (mirrors what `_dispatch_one` already does unconditionally for the head ticket). The box-wide-refusal short-circuit is untouched.
   - Update/replace tests 2-10 (and the two pre-existing tests they replace) in `lib/tests/test_box_build.py` and `lib/tests/test_ticket_pipeline.py`.
3. **AC 3 — slots.**
   - `lib/dispatch_concurrency.py`: `BOX_MAX_SLOTS = 2`; update its comment and the `_BOX_RANGES`/docstring text that says "0 or 1."
   - `lib/box_build.py`: replace the single `BOX_LOCK` file + one `fcntl.flock` in `box_vm()` with a small `_acquire_slot(lock_dir, slots)` helper that tries `slot-0.lock .. slot-{slots-1}.lock` non-blocking and returns the first free one (or `None`); `box_vm()` takes the slot count from `dispatch_concurrency.BOX_MAX_SLOTS` (no new CLI arg — the box's physical ceiling, not whatever one dispatching Mac's config says, per ADR 0069 amendment 2's "the box holds its own lock too"). Release in `finally` exactly as today.
   - Resolve Decision `lockdir`, apply the chosen path/name; update the `isolated` fixture and the racing test in `lib/tests/test_box_build.py` to match (tests 11-17).
   - Update module docstrings (`lib/box_build.py:16`, ADR 0069 amendment 2 text) that say "the box's one build slot" — update the ADR with a new dated amendment note per its existing style (it's an append-only decision log), not a silent edit.
   - `config/dispatch.json`: set `box_builds.slots` to `2` (now valid under the raised ceiling) and verify `memory_mb`×2 + `reserve_mb` ≤ measured box RAM stays true (6144×2+3072=15360 ≤ 16384).
4. **AC 4 — Vitals.**
   - Resolve Decision `scope4`.
   - Add `check_box_build_lane()` to `lib/health_checks.py` (reusing the `_result(...)` pattern): reads `box_build.LOG_PATH` (`box-builds.jsonl`) for recent outcomes (raised vs. sent-back vs. infra-excluded) and `box_build.lane_down()` for current rest state; when the only reason nothing is running is "no eligible ticket," says so by name (ties back to AC 1). If Decision `scope4` picks B, add the equivalent per-machine aggregate for `mac-mini-1`/`macbook-pro-1` alongside it, sourced the way `rework_status.collect()` already derives rework state from ticket labels.
   - Wire the new check(s) into whatever assembles the Vitals check list (wherever the existing `check_*` functions in `lib/health_checks.py` are collected and handed to `HealthDashboard.jsx` — no front-end change expected, since `CheckCard` already renders any `{id, label, detail, severity, checked_at}` shape).
   - Tests 18-20.
5. **Run the full Python test suite** (not just the touched files) before calling this done, per the project's "full suites before a hand-merge" rule — this PR touches shared dispatch/routing code several other tickets depend on.