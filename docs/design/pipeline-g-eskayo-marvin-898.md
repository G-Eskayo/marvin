## North-star fit

- **Reuses before adding anything new:**
  - `lib/peer_care.py:im_back()` (lines 555–559) — the exact "loop over `watched_by(me, cfg)` and SSH each one a command" shape, reused for the new `announce()` (push a sleep/wake/shutdown word to this Mac's watchers).
  - `lib/peer_care.py:_save_incident`/`load_incident`/`_record_probe` (atomic tmp-file + `os.replace` writes, `OSError`/`ValueError`-tolerant loads) — reused verbatim as the template for the new word/online state files.
  - `lib/peer_care.py:watched_by()`, `_registry()`, `device_name()`, `_ssh()`, `SSH_OPTS` — reused unchanged.
  - `lib/health_checks.py:classify_unreachable(kind, peer, now, grace_hours)` (line 1701) — already encodes exactly the CONTEXT.md "Mac state" rule (laptop never red; always-on device red only past a grace period). Reusing it for the no-word ("gone quiet") fallback keeps one grace-period formula in the codebase instead of two. `kind` comes from the existing device registry (`machine_profile._load_registry()[device]["kind"]`, already read by `peer_care._registry()`), not a new field.
  - `brain-map/DesktopLive/main.swift:observeSystemEvents()` (lines 285–309) — already registers `NSWorkspace.willSleepNotification`/`didWakeNotification` on every Mac (job `desktoplive`, `machine: both`, already catalogued and Health-monitored). This is the existing, running, already-tested place a Mac learns about its own sleep/wake with no GUI-session problem (DesktopLive already needs a GUI session for its own job, so it's already proven present). Extending it, instead of writing a second long-running NSWorkspace listener, is the reuse option (Decision `sender-location` below, since it's a real trade-off, not a free call).
  - `config/launchd/com.marvin.peer-care-im-back.plist` — already documented "same file on every Mac that has watchers"; the laptop becomes a watcher purely by adding it to `config/peer_care.json`'s `watch` map and installing the two already-generic plists there — no new plist needed for criterion 3 (Mini-network-cut flags on the laptop).
- **Simplest sufficient approach:** no fix-ladder, no notifications, no Vitals/UI change. Just (1) a word, pushed the same way `im_back` already pushes "I'm back", and (2) three small, pure, already-patterned record/lookup functions in `peer_care.py`. The harder, correct-but-slow path (IOKit `IORegisterForSystemPower` bindings) is rejected: it's the kind of ground-up native work that cost this ticket 3 timeouts already, and `NSWorkspace` (already proven in this repo) is sufficient for "sends a word before/after", especially once the receiver is made tolerant of a late or missing word (the ticket's own attack list), rather than requiring the sender to be perfectly synchronous.
- **Where it spends/saves:** no new process on the Mini/2012 side; one new code path in an *existing* always-running observer (or, if Gil picks option B, one new idle LaunchAgent — a few MB, same cost class as `watch-ipn`). No new polling: every trigger is a notification callback or an existing IPN edge.
- **User capability:** this is infrastructure for Vitals' honesty (ADR 0081 §3: "Vitals stays independent of the Mac it runs on"), not user-facing yet — the follow-up ticket renders it. It leaves Gil more able to trust the signal, not more passive.

## Decisions
<!-- marvin:decisions -->
### sender-location: Where should the sleep/wake/shutdown word be sent from?
- [ ] A: Extend DesktopLive's existing `NSWorkspace` observer (`brain-map/DesktopLive/main.swift`) — no new process, no new plist; already running on both Macs and already Health-monitored (`desktoplive:running`)
- [ ] B: A new, standalone minimal Swift LaunchAgent dedicated to peer-care, independent of brain-map's lifecycle — decoupled, but a new binary, a new plist, and a new install step

### grace-values: Numeric grace periods (no existing call site sets a non-zero one to copy)
- [ ] A: 10 minutes gone-quiet grace for the always-on Mac mini before it turns red, and a 30-second word/IPN race-tolerance window
- [ ] B: 30 minutes grace, 60-second race-tolerance window
- [ ] C: 1 hour grace, 60-second race-tolerance window
- [ ] D: Other (text)

### mini-shutdown-hook: Should the nightly reset's restart also explicitly send "shutting-down" before running `authrestart`?
- [ ] A: Yes — `nightly_reset.py`'s restart path calls `peer_care.announce("shutting-down")` right before the authrestart script runs (reliable, since it doesn't depend on whether a root-triggered `fdesetup authrestart` posts `NSWorkspace.willPowerOffNotification` at all)
- [ ] B: No — rely only on the OS-level notification from the sender chosen above; keep nightly_reset.py untouched this round

## Tests to write first

1. `peer_state`: a "sleeping" word → `asleep`, `last_seen` = word time, `red=False`, even when `kind` is the always-on Mac mini.
2. `peer_state`: a "shutting-down" word → same as sleeping (`asleep`/off), `red=False`.
3. `peer_state`: an "awake" word recorded after a prior "asleep" word → `awake`.
4. No word ever, IPN reports offline, `kind="laptop"` → `gone-quiet`, `red=False` (never red for a laptop).
5. No word, IPN offline, always-on kind, elapsed < grace → `gone-quiet`, `red=False`.
6. Same as 5, elapsed ≥ grace → `red=True` — parametrized the same way as `test_always_on_device_within_grace_period_is_yellow` / `..._past_grace_period_is_red` in `lib/tests/test_health_checks.py`, to prove it's really delegating to `classify_unreachable`, not a drifting re-implementation.
7. **Attack — word lost because the Mac slept before sending it:** IPN offline edge recorded, no word ever arrives → `gone-quiet` (the honest fallback: we can't claim "calm sleep" with no proof of it), never silently `asleep`.
8. **Attack — word arrives late/out of order:** a "sleeping" word timestamped a few seconds *after* the IPN offline edge (and the reverse order) → still `asleep`, not `gone-quiet`, within the race-tolerance window from Decision `grace-values`.
9. **Attack — Tailscale itself down on the watcher:** no IPN data at all and no word → no crash; result is a safe "can't tell" value, never `awake`, never `red`.
10. **Attack — split network, each Mac thinks the other is down:** two independent `tmp_path` state dirs (simulating watcher A's and watcher B's own local state) each classify the *other* peer from only their own local signals; no crash, no cross-dir read, no reconciliation attempted.
11. **Attack — rapid sleep/wake cycle:** `note` called sleeping → awake → sleeping in quick succession → the word file holds only the latest word (no unbounded growth, no exception), and recording a word makes no network call itself (no flood).
12. `announce(word, cfg)` loops over `watched_by(me, cfg)` and SSHes each exactly like `im_back` (assert the remote command string, using a fake `_ssh`), including the empty-watcher-list case (no-op, no crash).
13. `note`/word-file writes use the existing tmp-then-`os.replace` pattern (no partial file visible after a call).
14. Concurrency: two threads calling `note` for the same peer at once never corrupt the JSON file (same shape as `test_two_triggers_together_one_acts_the_other_stands_down`).
15. Config: update `test_watched_by_reads_the_config` — `watched_by("mac-mini-1", CFG)` now includes `"macbook-pro-1"`, and `watched_by("macbook-pro-1", CFG)` includes `"mac-mini-1"` (replaces the current assertion that the laptop isn't a watcher — that's the exact thing this ticket changes).
16. `status()` (or the new lookup it gains) never crashes for a peer with no word/online record yet (fresh install) and never reports it as healthy/awake by default ("not enough data yet", not 0%/healthy, per CONTEXT.md).
17. Misuse: malformed/missing `.word.json` / `.online.json` on disk → loads return empty/None, no exception (same style as `load_facts`/`load_incident`).
18. Misuse: `note`/`announce` called with a word outside `{sleeping, awake, shutting-down}` → rejected cleanly (argparse `choices=`), never recorded.
19. Launchd/no-polling check: parse every new or touched plist with `plistlib` and assert no `StartInterval`/`StartCalendarInterval` key is present (mirrors `test_the_watch_job_watches_the_installed_package_and_runs_a_sweep` in `lib/tests/test_chat_restart.py`).
20. If Decision `mini-shutdown-hook` is A: a test that `nightly_reset.py`'s restart path calls an injected fake `announce("shutting-down")` before the (also-faked) authrestart call, and that a raised/failed announce never blocks or aborts the restart itself (telling must never break the real action — same rule already stated for `notify_owner` at `lib/peer_care.py:400`).

## Task List

1. `config/peer_care.json`: add `"macbook-pro-1"` to the `watch` map both ways (`mac-mini-1` watches it, it watches `mac-mini-1`), plus the new `gone_quiet_grace_minutes` and `word_grace_seconds` keys per Decision `grace-values`.
2. `lib/peer_care.py`: add atomic word-state read/write (`save_word`/`load_word`, modeled on `_save_incident`/`load_incident`) and atomic online-edge persistence (`_record_online`, called from `read_ipn` on `went_offline`/`came_back` edges only).
3. `lib/peer_care.py`: add `announce(word, cfg, me=None)` (loops `watched_by`, SSHes `peer_care.py note <me> <word>` to each, mirroring `im_back`) and the `note <peer> <word>` CLI subcommand that calls `save_word`.
4. `lib/peer_care.py`: add `peer_state(peer, cfg, state_dir, now)` combining `load_word`, the persisted online record, registry `kind`, and `health_checks.classify_unreachable` for the no-word grace/red decision; wire its output into `status()`.
5. `lib/peer_care.py`: add the `announce`/`note` CLI subcommands to `main()`'s `argparse` (with `choices=["sleeping", "awake", "shutting-down"]`).
6. Write all tests from the list above in `lib/tests/test_peer_care.py` (including the updated `test_watched_by_reads_the_config`).
7. Per Decision `sender-location`: either (A) extend `brain-map/DesktopLive/main.swift`'s `observeSystemEvents()` with the `announce` shell-out on the existing "sleep"/"wake" cases plus a new `willPowerOffNotification` → "shutdown" case, and extend `brain-map/DesktopLive/test.sh`'s typecheck pass; or (B) write the new standalone Swift LaunchAgent and its `config/launchd/` plist.
8. Per Decision `mini-shutdown-hook`: if A, add the `peer_care.announce("shutting-down")` call (best-effort, non-blocking) to `nightly_reset.py`'s restart path, with its test from item 20 above.
9. Update `docs/adr/0081-macs-look-after-each-other.md` and/or `CONTEXT.md`'s "Peer watch" entry only if the built behavior narrows or clarifies the recorded decision (e.g., the grace numbers); file the Vitals-display follow-up ticket as instructed by the 2026-12-03 triage comment.