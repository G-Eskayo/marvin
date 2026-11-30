## North-star fit

**Reuses before adding anything new:**
- `lib/peer_care.py`'s whole machinery (ADR 0081, marvin#847): `handle()`'s probe→classify→fix-ladder, the per-peer `fcntl` lock, `job_events.job_run` logging, `watched_by()`/`im_back()`/`expect_back()`, and `config/peer_care.json`'s `watch` graph. This ticket extends that file, as the issue says, rather than building a parallel mechanism.
- `brain-map/DesktopLive/main.swift`'s `observeSystemEvents()` (line ~285) **already** registers `NSWorkspace.willSleepNotification`/`didWakeNotification` and already traps `SIGTERM`, running as a `KeepAlive` LaunchAgent on every Mac (the live-wallpaper process). This is the exact "send a word before it sleeps" hook the ticket needs — no new compiled binary, no new dependency (e.g. `sleepwatcher`), no new process.
- `lib/health_checks.py`'s `_result()`/`default_checks()`/`run_all()` registry (ADR 0033) for surfacing the new card, and its existing lazy-import pattern (`_mirror_health()`) for pulling in `peer_care`.
- The existing `attempts_per_incident` budget in `handle()` as the "grace period" before red — no new timer/config number.

**Why this is the simplest sufficient approach:** the only genuinely new mechanism is a "self-announced state" (an `expected.json` per peer, written by a trusted SSH push) that short-circuits `handle()`'s probe/fix-ladder for an announced sleep/shutdown, and a thin display function on top of state that already exists (`last.json`, incidents). Everything else — the watch mesh, the lock, the logging, the fix ladder for *unannounced* drops — is config and reuse.

**Resources:** no new process, no new dependency, no new timer. One extra tiny SSH call per sleep/wake/shutdown event (bounded, ~5s connect timeout), same cost class as `im_back()` already pays at boot.

**Phone-OS direction:** Vitals becoming trustworthy about *which* machine is actually broken (vs. asleep) is a precondition for MARVIN Mobile ever paging Gil correctly — this is foundational plumbing, not a one-off.

**More capable, not more passive:** this removes a false alarm (the laptop or Mini looking "down" when it isn't), so Gil stops having to mentally filter noise; it doesn't take any judgment away from him — "gone quiet" still requires him once the grace period/budget is spent.

**Scope note:** I found a second, overlapping subsystem — `lib/health_checks.py`'s `classify_unreachable()`/`lib/device_status.py` — which already renders "Asleep · last seen" in the dashboard (`dashboard/src/components/DeviceColumns.jsx:9-13`) for the Activity tab's dispatch column, built independently of ADR 0081. I did **not** touch it: the ticket explicitly scopes this to `lib/peer_care.py`, and unifying the two is materially bigger and riskier than this ticket. I flag the overlap below as a Decision rather than silently picking a side.

## Tests first (written before any implementation code)

From "How we'll try to break it":
1. `test_announce_lost_before_sleep_falls_back_to_the_existing_heuristic` — no `mark` ever arrives; the next `tailscale-offline` trigger runs the unchanged probe/classify path (today's `asleep`/`hung`/`unknown` behavior), proving the new short-circuit doesn't engage on nothing.
2. `test_announce_when_tailscale_is_down_between_the_two_macs_does_not_raise` — `announce_down()`'s ssh call to a watcher fails/times out; the announcing Mac doesn't crash, and it still tries every *other* watcher.
3. `test_two_watchers_each_think_the_other_is_down_doesnt_trigger_a_fix_against_a_fine_peer` — split-network case: each side's own `handle()` only acts on its own probe of its own view, never on the other's claim; existing lock + bounded-attempts already cover this, add a regression test pinning it.
4. `test_rapid_sleep_wake_cycle_is_idempotent_and_never_floods` — `mark()` called sleep→wake→sleep in quick succession just overwrites `expected.json`/clears it each time (last-write-wins, atomic tmp-rename like `_save_incident`); no retry loop, no duplicate `job_events` spam, no crash.

Plus every misuse the section didn't list:
5. `test_mark_rejects_unknown_peer_and_unknown_state` — `mark("not-a-real-peer", "asleep", …)` and `mark("mac-mini-1", "hibernating", …)` both refuse cleanly (bad/malformed input).
6. `test_mark_takes_the_peer_lock_and_drops_cleanly_if_busy` — a `handle()` fix attempt is mid-flight (lock held); a concurrent `mark()` for the same peer doesn't block or corrupt incident state, it just returns `busy` (repeats/concurrency/wrong order).
7. `test_mark_clears_an_open_incident_and_never_calls_tell_owner` — an incident was open (e.g. a prior "hung" misclassification) when the real sleep word lands; `mark()` clears it without ever notifying (announced sleep/shutdown must never go through the fix ladder or `tell-owner`).
8. `test_handle_short_circuits_on_tailscale_offline_when_a_word_was_sent` — `expected.json` present + `tailscale-offline` trigger → no probe, no fix, result `"announced"` with the recorded state and timestamp, one `job_events` step, nothing told to the owner.
9. `test_a_healthy_probe_clears_a_stale_expected_flag` — peer announced asleep, then reappears via a normal trigger (code-sync heartbeat, `expect_back`) without ever sending `woke`; a healthy probe on that path clears `expected.json` too, so it can't linger.
10. `test_watched_by_now_includes_the_laptop_both_ways` — updates the one pre-existing test that currently asserts `watched_by("macbook-pro-1", CFG) == []` (test_peer_care.py:303) to assert the laptop watches and is watched by both other peers — this is the test-changes-with-the-code case the ticket expects.
11. `test_watch_label_awake_asleep_off_gone_quiet` — parametrized over: no incident/no expected → `"awake"`; expected `asleep`/`off` → that status + `since`, `red=False`; open incident, peer not in `always_on_red` → `"gone quiet"`, `red=False`; open incident, peer in `always_on_red`, budget not yet exhausted → `"gone quiet"`, `red=False`; same but budget exhausted (`inc["told"]`) → `red=True`. This is literally the four acceptance criteria encoded as one table, mirroring `test_classify_the_design_table`'s style.
12. `test_check_peer_watch_card_text_matches_the_lexicon_wording` — `check_peer_watch()` produces cards worded like `"MacBook Pro asleep · last seen 12 min"` / `"Mac mini off · last seen 3 h"` / `"gone quiet"`, severity green for asleep/off/awake, yellow for gone-quiet-not-red, red only for the Mini past budget.
13. `test_peer_care_launchd_plists_have_no_timer` — parses `com.marvin.peer-care-ipn.plist` and `com.marvin.peer-care-im-back.plist` (unchanged) with `plistlib` and asserts neither gained a `StartInterval`/`StartCalendarInterval` key — the automatable half of "No new polling loops (checked by test)".
14. `test_woke_reuses_im_back_with_a_distinct_trigger_name` — `woke(me, cfg)` pushes `check <me> --trigger woke` to every watcher, same ssh shape as the existing `im_back` test already covers for `--trigger back`.

## Decisions
<!-- marvin:decisions -->
### surface: Where should the new awake/asleep/off/gone-quiet status show in Vitals?
Recommendation: A — it's scoped to what the ticket asks, lower risk, and doesn't touch the dashboard's existing dispatch-column code.
- [ ] A: A new, separate `peer-watch:<peer>` card per watched Mac (health_checks.py), alongside the existing `machine:<id>` reachability card — the two can disagree in edge cases (e.g. a card says "asleep" while the generic reachability card still says "unreachable") until a later ticket unifies them
- [ ] B: Fold it into the existing `machine:<id>` reachability card / `device_status.py`'s dispatch column (which already renders "Asleep · last seen" today) — one signal per machine, but a bigger change touching `classify_unreachable()` and `dashboard/src/components/DeviceColumns.jsx`, not scoped to `peer_care.py`

### always-on-2012: Can the 2012 Linux mini ever show red, or only the Mac mini?
The ticket's "Mac states" text says "Only the always-on Mac mini turns red" but the acceptance criteria never test the 2012's severity, and ADR 0081's design doc lists it as "always home" too.
- [ ] A: Only `mac-mini-1` is ever red (`always_on_red: ["mac-mini-1"]`); the 2012 going quiet stays yellow forever, however long
- [ ] B: Both `mac-mini-1` and `mac-mini-2012` can go red after their own grace period (`always_on_red: ["mac-mini-1", "mac-mini-2012"]`)

## Task List

1. `config/peer_care.json`: extend `watch` to the full mesh (`mac-mini-1` ↔ `mac-mini-2012` ↔ `macbook-pro-1`, each watching the other two, per ADR 0081 decision 1 "every registered device is a watcher of every other"); add `always_on_red` per the `always-on-2012` decision.
2. `lib/peer_care.py`: add `expected_path`/`load_expected`/`_save_expected` (atomic tmp-rename, matching `_save_incident`).
3. `lib/peer_care.py`: add `mark(peer, state, cfg, …)` — validates peer/state, takes the per-peer lock non-blocking (drop with `busy` if held), clears any open incident, writes `expected.json`, logs one `job_events` step, never notifies.
4. `lib/peer_care.py`: add `announce_down(me, word, cfg, …)` — for each `watched_by(me, cfg)`, ssh `peer_care.py mark <me> <state>`, tolerating per-watcher ssh failure without raising.
5. `lib/peer_care.py`: generalize `im_back(me, cfg, trigger="back")` to accept the trigger name; add a `woke(me, cfg)` wrapper calling it with `trigger="woke"`.
6. `lib/peer_care.py`: modify `handle()` — on `trigger == "tailscale-offline"`, check `load_expected()` first; if present, skip probe/classify/fix entirely, record the announced state, return `"announced"`. On any path that records a healthy probe, clear a stale `expected.json` too.
7. `lib/peer_care.py`: add `watch_label(peer, cfg, …)` — the four-state Vitals display function (`awake`/`asleep`/`off`/`gone quiet` + `since` + `red`), per the `always-on-2012` decision's config.
8. `lib/peer_care.py`: wire CLI subcommands `announce <sleep|shutdown>`, `mark <peer> <asleep|off>`, `woke`.
9. `lib/health_checks.py`: add `check_peer_watch()` (lazy-imports `peer_care`, iterates `cfg["watch"].get(me, [])`, formats cards via `watch_label`); register it in `default_checks()` next to the `"machine"` entry, per the `surface` decision.
10. `brain-map/DesktopLive/main.swift`: add `(NSWorkspace.willPowerOffNotification, "shutdown")` to `observeSystemEvents()`'s `events` array; in the `switch label` block, spawn a detached, fire-and-forget call to `~/.agents/venv/bin/python ~/.agents/lib/peer_care.py announce sleep|shutdown` / `… woke` on the `sleep`/`shutdown`/`wake` cases, alongside the existing `liveness.pause()/resume()`. Verify empirically during build whether `willPowerOffNotification` actually fires on shutdown on this macOS version; if not, fall back to the existing `SIGTERM` trap (already present a few lines below) labeled `"shutdown"`.
11. Write all 14 tests above in `lib/tests/test_peer_care.py` (new cases) and `lib/tests/test_health_checks.py` (new `check_peer_watch` cases), including updating the one pre-existing assertion at `test_peer_care.py:303`.
12. Docs: update `lib/peer_care.py`'s module docstring and ADR 0081 (or a short addendum) to describe the announced-state mechanism; note in the PR description that `macbook-pro-1` needs its own one-time `launchctl bootstrap` of the existing `com.marvin.peer-care-ipn.plist`/`com.marvin.peer-care-im-back.plist` (owner's physical step, same precedent as ADR 0081's existing setup list) — no new plist file needed, since both are already machine-generic.
13. Run the full Python test suite (not just the new tests) before opening the PR, per `feedback-full-suites-before-hand-merge`.