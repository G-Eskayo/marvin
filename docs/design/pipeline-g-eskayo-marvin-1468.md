## North-star fit

**Reuses:** `lib/dispatch_concurrency.py`'s existing `machine_slots` dict and its `0..MAX_LIMIT` validation shape (already used for `credit_slots`, `lib/dispatch_concurrency.py:98-106`) — extending that range to include `0` is the whole mechanism; no new config file or field is needed for the pause itself. For pull-only, reuses the `os` field already read in `machine_profile.remote_macs()` ("an entry with no `os` predates the field and is a Mac", `lib/machine_profile.py:205-209`) as the safe fallback, plus an explicit `pull_only` boolean the ticket asks for.

**Simplest sufficient approach:** Two small, independent decoupling fixes, no new subsystem:
1. `machine_slots.<id>` already means "how many tickets this machine runs"; letting it hold `0` ("none") is simpler than inventing a parallel `paused: true` field in a second file (`marvin-network.json`) that dispatch would also have to read and keep in sync. I'm picking the first of the ticket's two "Or" options for this reason — it's a pure extension of code dispatch already owns and tests, not a new cross-file concern.
2. Pull-only today is wrongly derived from `accepts` (work-tag routing) in three separate places (`lib/machine_profile.py pull_only()`, `dashboard/electron/main/github_feed.js isPullOnlyNode()`, `bin/gh pull_only_node()` — three hand-synced copies of "ADR 0069 rule 6"). ADR 0069 rule 6 itself is only about *dispatch tag routing*, never about GitHub-credential trust — the coupling is a bug in the implementation comments, not the recorded decision. The fix is to stop reading `accepts` for this question everywhere it's read, and use (explicit `pull_only` bool) → (entry's own `os` field, same "no `os` predates the field = Mac" rule already in `remote_macs()`) → (today's unregistered-platform rule, unchanged). Checked against the real registration string in `config/mac-mini-2012/README.md` section 7: it already sets `"os": "linux"` on the box's entry, so the `os`-fallback alone makes the live, uncommitted `~/.claude/marvin-network.json` correct with **no out-of-band migration** — the explicit `pull_only: true` field becomes documentation/future-proofing, not a deployment dependency.

**Token/compute cost:** no new files, no new runtime file reads (pull-only reads the same registry it already reads; pause reads the same `config/dispatch.json`). Net code shrinks slightly (one shared rule description instead of three drifting ones).

**Phone-OS direction:** neutral — an operational/reliability fix, not surface-facing.

**More capable or more passive:** more capable — Gil can pause a Mac for dispatch without babysitting what it does to the dashboard, and doesn't have to hand-edit `accepts`/invent ad-hoc `accepts_saved`/`paused_note` fields again.

No Decisions section: the ticket's "Or" is an implementation choice I resolved above with reasons, not a preference call for the owner; nothing else here is ambiguous.

## Files read

`lib/dispatch_concurrency.py`, `dashboard/src/lib/running_view.js`, `dashboard/src/components/ParallelToggle.jsx`, `dashboard/electron/main/dispatch_concurrency.js`, `dashboard/electron/main/github_feed.js`, `lib/machine_profile.py`, `bin/gh` (pull-only section), `lib/device_status.py`, `dashboard/electron/main/devices.js`, `dashboard/src/components/DeviceColumns.jsx`, `dashboard/src/components/ActivityBoard.jsx`, `dashboard/src/components/DispatchStatusBadge.jsx`, `config/mac-mini-2012/README.md`, `docs/adr/0069-...md`, `CONTEXT.md` (Third node section), `lib/tests/test_pull_only_node.py`, `lib/tests/test_gh_gate.py` (pull-only section), `dashboard/test/github_feed.test.js`, `lib/tests/test_device_status.py`, `lib/tests/test_dispatch_concurrency.py`, `lib/task_dispatch.py` (confirmed `accepts()` is routing-only, untouched).

## Tests to write first

**`lib/tests/test_dispatch_concurrency.py`**
1. `machine_slots.<id> = 0` validates clean (no longer refused); `-1` and `9` still refused ("must be a whole number from 0 to 8").
2. `effective_limit(settings, "macbook-pro-1")` returns `0` when its `machine_slots` entry is `0`, **whether `parallel` is on or off** (today's code forces `max(1, ...)`, erasing an explicit 0 — this is the bug to kill).
3. `can_start_another` on a machine with `0` slots refuses with a reason naming the machine as paused, even when `used == 0` (nothing running) and even when `parallel` is off.
4. A machine already running one ticket when it's set to `0`: `can_start_another` still refuses a *second* one, but nothing in dispatch_concurrency kills the first (no "stop running task" code path exists or is added — confirms "a running one finishes" needs no new mechanism).
5. Un-pause: after `save({"machine_slots": {"macbook-pro-1": 0}})` then `save({"machine_slots": {"macbook-pro-1": 2}})`, `effective_limit` returns to `2` — no leftover pause state blocks it.
6. Malformed: `machine_slots.<id> = -1`, `0.5`, `"0"`, `True` (bool) all rejected, existing defaults preserved (reuses `_whole`-style test pattern already in the file).

**`dashboard/test/running_view.test.js`** (mirror of 1-2-5 in JS): `effectiveLimit` returns `0` for a zeroed machine regardless of `settings.parallel`; `capacity()` excludes a paused machine's slots from the total.

**`lib/tests/test_pull_only_node.py`**
7. **The literal incident, as a regression test:** a Mac entry with `accepts: []` (paused, no `general`), no `pull_only` field, `os` absent or `"macos"` → `pull_only()` is `False`. This is the exact bug (#1468's root cause) — must never again flip to `True` from an emptied `accepts`.
8. `mac-mini-2012`-shaped entry (`os: "linux"`, no explicit `pull_only`, `accepts` anything including `[]` or `["general"]`) → `pull_only()` stays `True` regardless of `accepts` (explicit flag not required, because the `os` field already carries it per the real registration string).
9. Explicit `pull_only: true` on a `macos` entry → `True` (explicit wins over the `os` fallback). Explicit `pull_only: false` on a `linux` entry → `False` (explicit wins the other way; replaces today's accepts-based "a Linux node that accepts general is a full node" test, which this decouples by design).
10. Malformed explicit field (`pull_only: "yes"`, `pull_only: 1`) → ignored, falls back to the `os` rule (never crashes, never silently grants trust from garbage input).
11. `old-mac: {}` (predates both fields) → `False` (unchanged, "no `os` = a Mac").
12. Unregistered machine, Mac vs non-Mac platform → unchanged (today's rule, re-asserted so this PR can't regress it by accident).
13. `test_a_broken_accepts_field_counts_as_pull_only` is deleted/replaced — a garbled `accepts` must no longer affect `pull_only()` at all (new test: garbled `accepts` + explicit-or-`os`-correct fields still reads correctly).

**`dashboard/test/github_feed.test.js`** — same 7-12 shape for `isPullOnlyNode()`, plus the existing `MARVIN_PULL_ONLY` env-override tests kept passing unchanged (env override still wins over everything).

**`lib/tests/test_gh_gate.py`** — same regression (7) and explicit-flag (9) tests for `gg.pull_only_node()`; update `REG_BOX` fixture to carry `os: "linux"` (matching the real registration string) so existing assertions keep passing; add the "accepts emptied for pause" regression case explicitly.

**`lib/tests/test_device_status.py`**
14. A device with `machine_slots[id] == 0` and not busy → row `state == "paused"` (not `"idle"`).
15. Same device while a task is still running (`busy: True`) → row `state == "busy"` (a running ticket finishing is never hidden behind "paused").
16. Unreadable/missing `config/dispatch.json` while computing device rows → every row still returns (never raises, never blocks the status view — matches the module's existing "must not stall" philosophy for `probe`/`online`).
17. Unreachable device that happens to also be paused → stays `"unreachable"` (unreachable can't be known to be anything else; paused must not override it).

**`dashboard/test/device_columns.test.jsx`** (new file, mirroring the existing component's lack of a test file — check first; if `describeDevice` has no dedicated test today, add one): `describeDevice({state: 'paused'})` → `{label: 'Paused', tone: 'paused'}`, distinguishable by tone from `'idle'` (not color-only: label text differs too, per the accessibility rule).

**Misuse beyond the ticket's own list:** concurrent pause/unpause (`save()` called twice in a row with 0 then non-zero — covered by test 5); a machine name not present in `machine_slots` at all (unaffected default-1 path, existing test already covers); a person hand-editing `config/dispatch.json` to `"machine_slots": {"id": 0}` directly on disk (covered by `load()`'s existing validate-on-read path, test 1 extended).

## Task List

1. `lib/dispatch_concurrency.py`: extend `machine_slots` validation to accept `0..MAX_LIMIT` (reusing the `credit_slots` range pattern); fix `effective_limit()` to return `0` for an explicitly zeroed machine before the `parallel`-off short-circuit and before the `max(1, ...)` floor; add a specific "paused" refusal reason in `can_start_another()`; update the module/function docstrings. Write tests 1-6 first.
2. `dashboard/src/lib/running_view.js`: mirror the `effectiveLimit()` fix (same `configured === 0` short-circuit) and update its header comment, which explicitly claims to mirror the Python file. Tests alongside (running_view.test.js).
3. `lib/machine_profile.py`: rewrite `pull_only()` to check an explicit `pull_only` bool on the registry entry, else the entry's own `os` field, else today's unregistered-platform rule; drop the `accepts` read entirely; update the docstring. Tests 7-13 first.
4. `dashboard/electron/main/github_feed.js`: same rewrite in `isPullOnlyNode()`, keeping the `MARVIN_PULL_ONLY` env override ahead of it; update the header comment. Tests mirrored in `github_feed.test.js`.
5. `bin/gh`: same rewrite in `pull_only_node()` (the actual GitHub-write gate — the most consequential of the three copies); update its docstring. Update `test_gh_gate.py` fixtures/tests.
6. `lib/device_status.py`: load `machine_slots` once per `device_statuses()` call (failing safe to `{}` on an unreadable config), thread a `paused` flag into `_row()` for the self row and the successfully-probed remote row only (unreachable rows keep taking priority), emit `state: "paused"` instead of `"idle"` when set and not busy. Tests 14-17 first.
7. `dashboard/src/components/DeviceColumns.jsx`: add the `'paused'` branch to `describeDevice()` and its own dot color in `DOT`; also render the paused indicator for the self column (which today renders only `<DispatchStatusBadge/>` and would otherwise never show "Paused" for the machine Gil is sitting at). Add/extend a component test.
8. Docs: append one clarifying sentence to CONTEXT.md's existing "Pull-only node" bullet (Third node section) stating pull-only is its own registry property, never derived from accepted work tags, so a future contributor can't recouple them; update `config/mac-mini-2012/README.md` section 7's example registration string to include `"pull_only": true` explicitly, matching the ticket's own wording, even though the `os` fallback already covers it.
9. Run the full Python suite and the dashboard suite (vitest) before calling this done — this touches a cross-cutting trust check (`bin/gh`) used by the merge gate itself.