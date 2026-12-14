Good, this confirms exactly the test patterns I'll mirror for `fetch_remote_chats`. I now have enough to write the plan.

## North-star fit

Reuses, rather than adds:
- `lib/session_work.py`'s existing chat-record store and `list_chats()` (marvin#1060/#1061, closed) for every local field: this pane's ticket, its session time (`started_at`, already tracked through `/clear`), and the local waiting-on-you count (`state == "waiting"`).
- `lib/session_work.py`'s existing `remote_peers()`/`fetch_remote_sessions()` pattern (same `REMOTE_PORT`, `REMOTE_TIMEOUT_S=0.3`, same fail-closed exception set) as the template for a new `fetch_remote_chats()`, hitting the **existing** `GET /chats` webhook route (`dashboard/webhook-server/index.js:194`, marvin#1064) rather than adding a new endpoint.
- `machine_profile.remote_macs()` for "both Macs" (excludes the Linux pull-only box, matching how `health_checks.py` already scopes Mac-only checks).
- `lib/stamped.py`'s `read`/`write` envelope (`host`, `generated_at`, `tolerance_s`) — the exact mechanism `health.js`/`health_checks.py` already use for staleness — for the one new cache file, instead of inventing a second staleness scheme.
- `~/.claude/logs/health-status.json`'s `overall` field, already written every 15 min by the existing health-check cron (ADR 0033) — read directly, not recomputed.
- `plan_usage.py`'s existing `summarize()`/`binding_limit` logic for "which number currently matters," reading only local rows (no SSH, unlike `report()`).
- `config/wezterm/marvin.lua`'s existing `require(...)` wiring convention (the same way it loads `helper_tabs_marvin`) for loading the new status-line module.

Why this shape: WezTerm's `update-right-status` can fire on every repaint, so the render path must never touch the network or a subprocess — that's the direct cause of the "never blocks rendering" criterion. The only piece that truly needs a network hop (the other Mac's waiting count) is pushed into a periodic, self-throttled background refresh (a Lua timer firing a fire-and-forget `background_child_process`, not a new daemon or endpoint) that writes one small stamped cache file; the render path only ever does cheap local reads (the cache file, plus a Lua string-format with no business logic). Everything else the ticket asks to "read from files MARVIN already writes" (health, plan usage) is bundled into that same cache file by the same refresh so the renderer has exactly one freshness clock to check, not three.

Token/compute cost: one new ~150-line Python module plus two small additions to existing modules; the Lua side stays a thin formatter (no logic to re-verify in a second language). Spends a small, bounded amount of local CPU every ~15–20s (one local chats lookup + up to two short-timeout HTTP GETs) in exchange for Gil never having to leave the terminal to check ticket/health/plan/chat status — a capability gain, not passivity.

## Tests (written first)

In `lib/tests/test_wezterm_status.py` (new), all pure-function/injected-dependency style like `test_session_work.py`:

**Ticket's named break cases:**
1. **Files missing or stale** — `health-status.json` absent → `health` is `None`; present but older than its 20-min tolerance → `None`; `plan-usage.jsonl` absent/empty → `plan` is `None`; the bundle cache file itself absent or older than its `tolerance_s` → the Lua-facing contract (`written_at`/stamped envelope) marks it unusable; a prior bundle write succeeded then the log directory is deleted before the next run → next run recreates it (via `stamped.write`'s `mkdir(parents=True)`), doesn't crash.
2. **Narrow windows** — `format_status(bundle, cols)` (or equivalent pure formatter) for a wide, a medium and a very narrow `cols`: each field present at full width; least-important fields (session time, then plan usage) dropped first as width shrinks; the irreducible minimum (Mac, health, waiting count) still renders at the narrowest width tested.
3. **The other Mac unreachable** — `fetch_remote_chats` returns `None` on timeout, connection-refused, DNS failure, non-200, non-JSON body, and malformed `chats` shape (mirroring the existing `test_fetch_remote_sessions_*` cases in `test_session_work.py` line-for-line); `build_bundle` with one remote Mac answering and one not still returns the reachable Mac's count and marks the other `reachable: false`, never raising and never blocking past the fetch's own timeout.

**Added misuse cases (ticket's list didn't cover these):**
4. **Bad/empty/huge/malformed input** — `health-status.json` containing valid JSON that isn't an object, or an `overall` value outside `{red,yellow,green}` → treated as unavailable, not surfaced as a fake state; `plan-usage.jsonl` with a torn last line / non-JSON lines interleaved with good ones → only whole rows are used (reuses `plan_usage._parse_lines`'s existing tolerance); a `plan-usage.jsonl` grown to many MB → the read is bounded (new `plan_usage.tail_rows(path, max_bytes=...)`, generalizing the existing `_last_row` tail-seek instead of `load_rows`' whole-file read), proven by a test that writes a large file and asserts the function never reads past `max_bytes`.
5. **Each dependency failing** — `session_work.list_chats()` raising → local chats/ticket/waiting treated as empty, not propagated; `machine_profile.remote_macs()` raising or returning a non-dict → no remote entries, no crash; the cache file's parent directory unwritable (`PermissionError`) on write → `refresh` exits 0 quietly (same contract as `session_work.handle`'s "never block on its own bugs").
6. **Repeats and concurrency** — two `refresh` invocations within the self-throttle window (simulating two WezTerm windows' timers firing near-simultaneously) → the second is a no-op (checked via the existing cache's age, mirroring `remote_sessions`' `REMOTE_CACHE_S` pattern); a `refresh` killed mid-write never leaves a half-written cache file (relies on `stamped.write`'s existing tmp+rename, verified by asserting `build_bundle`'s output is written atomically — i.e. by construction, with a test that a reader never sees a partial dict even if interrupted between calls).
7. **Wrong permissions** — read-only `~/.claude/logs` → `refresh` doesn't raise, cache simply doesn't update (next render sees "missing/stale", not a crash).
8. **Stale state** — a bundle written successfully long ago, no refresh since (WezTerm restarted without its timer ever firing, or the refresh script hangs) → treated as unavailable past `tolerance_s`, never shown as if current.
9. **A person's mistakes** — Gil hand-edits/corrupts the cache file (invalid JSON, or valid JSON missing expected keys) → graceful "unavailable," not a crash; a chat record with `unknown: True` (WezTerm GUI not answering, per `live_chats`) → excluded from the waiting-on-you tally (its state may be stale) and from the per-pane ticket/session-time lookup.
10. **This pane has no chat record** (a plain shell tab, or a helper tab) → ticket/session-time fields simply absent from the per-pane lookup, nothing else in the bundle affected.
11. **Fresh/unregistered Mac** (`marvin-network.json` missing or this Mac not in it) → `remote_macs()` already returns `{}` for this (existing behavior, test added for this new caller) → no remote section, no crash.

Lua wiring itself (`config/wezterm/status_line.lua`) gets no automated test, consistent with `marvin.lua`/`helper_tabs_marvin.lua` having none today — verified by manual load/visual check instead, since this repo has no Lua test harness.

## Decisions

<!-- marvin:decisions -->
### waiting-display: Show the waiting-on-you chat count combined or broken out per Mac?
- [ ] Combined total only (e.g. "waiting: 2")
- [x] Broken out per Mac (e.g. "here 1 · mac-mini 0")
> **Note:** A combined number hides which Mac to go check. Defaulting to per-Mac unless told otherwise; cheap to change since it's a formatting choice in one Python function.

### plan-field: Which plan-usage number to show when space allows only one?
- [ ] Whichever window is "binding" (closest to actually limiting you right now) — reuses `plan_usage.summarize()`'s existing `binding_limit`
- [ ] Always the 5-hour window
- [ ] Always the weekly window
> **Note:** Binding-limit is already computed by existing code and is the most actionable number; this is the default if no answer is given.

## Task List

1. **`lib/plan_usage.py`**: add `tail_rows(path, max_bytes=...)` — generalizes the existing `_last_row` tail-seek to return every whole JSON row found in the last `max_bytes` of the file (bounded read regardless of total file size), reusable by `summary`/future callers too. No behavior change to existing functions.
2. **`lib/session_work.py`**: add `fetch_remote_chats(host, port=REMOTE_PORT, timeout=REMOTE_TIMEOUT_S)`, mirroring `fetch_remote_sessions`'s structure and exception handling exactly, hitting `GET /chats` instead of `/sessions` and returning `{"waiting": <int>, "wezterm": <bool>}` or `None`.
3. **New `lib/wezterm_status.py`**:
   - `build_bundle(now=None, list_chats=None, fetch=None, remote_macs=None, label=None, health_path=None, plan_path=None)` — pure, fully dependency-injected — assembling: this Mac's label; `health` (via `stamped.read` on `health-status.json`, 20-min tolerance, `None` unless `overall` is a real severity); `plan` (via `plan_usage.tail_rows` + `plan_usage.summarize`, `None` when `status != "ok"`, else driven by `binding_limit` per the Decision default); `waiting.here` (local chats with `state == "waiting"` and not `unknown`); `waiting.remote` (one `fetch_remote_chats` call per Mac from `remote_macs()`, independently try/except'd); `chats` (pane → ticket/started_at for every known, non-`unknown` local chat).
   - `format_status(bundle, cols)` — pure formatter producing the full/compact/minimal tiers, each field omitted cleanly when its value is `None`/absent, dropping least-important fields first as `cols` shrinks (session time, then plan, per the priority order in the ticket title).
   - `refresh(cache_path=None, tolerance_s=60)` — self-throttles against the existing cache's age (skip if fresher than a few seconds, same idea as `remote_sessions`' `REMOTE_CACHE_S`), then calls `build_bundle` and `stamped.write`s the result (plus a redundant top-level `written_at` epoch float, since Lua has no ISO-8601 parser); any exception is swallowed, exit 0 — never surfaces an error.
   - CLI: `wezterm_status.py refresh [--write <path>]`.
4. **Tests**: `lib/tests/test_wezterm_status.py` and the additions to `lib/tests/test_session_work.py` / `lib/tests/test_plan_usage.py` covering every case listed above, written before the implementation.
5. **`config/wezterm/status_line.lua`** (new): a recurring `wezterm.time.call_after` timer (every ~15–20s) firing `wezterm.background_child_process` to run `wezterm_status.py refresh` (fire-and-forget, never awaited); a `wezterm.on('update-right-status', ...)` handler that does only local work — `io.open`+`wezterm.json_parse` the cache file (pcall-wrapped), check `written_at` against `tolerance_s`, look up the active pane's entry in `chats` by `pane:pane_id()`, pick a tier by `window:get_dimensions().cols`, and `window:set_right_status(...)`.
6. **`config/wezterm/marvin.lua`**: wire in the new module the same way `helper_tabs_marvin` is wired (`pcall(function() require('status_line') end)`), so a broken status line falls back to no right-status instead of breaking WezTerm.
7. Manual verification: open WezTerm on this Mac, confirm the right status shows Mac/ticket/health/plan/session-time, resize the window to confirm graceful shortening, and (if reachable) check the other Mac's waiting count renders or cleanly omits.