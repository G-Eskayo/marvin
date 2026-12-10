## North-star fit

**Reuses:** `lib/accounts.py:judge()` (~L144-158) already encodes the exact asymmetry I need — "Only a working account is downgraded" (an expiry only softens a `works` row, never a `failed` one). I reuse that same asymmetry for the new staleness/config-only demotion: only a `works` claim can be undermined by new information (age, or "config check not a live login"); `failed`/`expiring` stay as reported. `check_one()`'s existing `got.get("estimated")`-style passthrough (~L404-408) is the pattern for the new `live` field. `dashboard/src/components/HealthDashboard.jsx`'s `STALE_AFTER_MS`/`stalenessOpacity` (~L19, L44) already fixed the "2× the 15-min sweep" threshold for Health checks — I extract it into a shared module instead of inventing a second magic number. Each row already carries `verified_at` (`lib/accounts.py` `check_one`, set only for `works`/`expiring`/`failed`) — that's the existing field finding 2 needs; no new backend file or IPC plumbing. I looked at `lib/stamped.py`/`dashboard/electron/main/stamped.js` (marvin#1223, built for exactly "a copy that stops updating looked identical to a live one") and deliberately did **not** use it here: staleness must be judged per machine-group (a fresh local recheck via `mergeLocal` only replaces *this* machine's rows), and a single file-level stamp would wrongly tar a freshly-rechecked machine with another machine's stale sweep. Per-row `verified_at` is the correct grain; `stamped` stays the right tool for finding 6 (file provenance), which is out of this PR.

**Simplest sufficient:** No new states, no new IPC, no new CLI subcommand, no Electron-main changes. Four small, local fixes: a boolean field (`live`) on one check, a boolean field (`over_ssh`) on `Ctx`, a pure "effective state" function in the existing JS view module, and a one-line severity/word change already driven by it.

**Resources:** zero new network/subprocess calls — same checks run today; this only changes how already-collected data (`verified_at`, `live`, `over_ssh`) is judged. No added latency, no added tokens at runtime.

**Phone-OS direction:** neutral — this is Vitals-dashboard honesty, not phone-OS shaped.

**More capable, not more passive:** directly serves the ticket's own purpose line ("Gil never finds out a login is broken because work failed") — it makes an existing automated signal trustworthy so Gil can act on red/grey instead of being blindsided by a stale green. Matches CONTEXT.md's "Truthful motion" principle (nothing shows as working unless something real and *current* confirmed it) and Accounts' own existing grey/`unmonitored` = "no current info" convention — confirmed against the ticket's own phrasing, which groups "zero rows / all unreachable / a status file 2h old" as one single non-green outcome.

**Scope for this PR, per Gil's 2026-12-03 triage order** ("1-3 + 5 first, then 6-7, then 8-11, each its own PR"): this plan covers **findings 1, 2, 3, 5 only**. Findings 6 (MacBook peer-read), 7 (duplicate-alert on Renew), and 8-11 (new accounts, smaller fixes) are explicitly deferred to follow-up PRs against this same open ticket — attempting all 11 in one pass is plausibly why the three prior automated attempts here timed out / came back "mixed."

**Decisions:** none needed. The one genuine design fork (finding 5's fix) was already resolved by Gil's triage comment ("mark it `unreachable`... don't move the check to run locally"). The rest are deterministic bug fixes with no owner choice.

## Tests first (written before any implementation change)

**Python — `lib/tests/test_accounts.py`:**
1. `check_ngrok` with a passing config check returns `live: False` (config-only, never claims live-verified) and `check_one`'s row carries `live=False` while `state` stays `"works"` (the config *is* valid — only truthfulness about verification level changes).
2. `check_claude_login` (darwin) with a nonzero `security` exit and `ctx.over_ssh=True` → `unreachable`, detail mentions "ssh"/keychain — not `failed`.
3. Same keychain-lookup failure with `ctx.over_ssh=False` (local) still returns `failed` — regression guard, a real local absence must still read red.
4. `check_claude_login` (darwin) success path (`returncode=0`) unaffected by `over_ssh=True` — still `works`.
5. `check_gh_login` final fallback branch with `ctx.over_ssh=True`/darwin → `unreachable`, not `failed`.
6. Same `gh auth status` failure with `over_ssh=False` still `failed` — regression guard.
7. `check_gh_login`'s `"not logged in"` → `not_set_up` and rate-limit → `unreachable` branches are unaffected by `over_ssh` in either direction (those facts don't depend on the keychain).
8. `_ctx_here()` sets `over_ssh=True` when `SSH_CONNECTION` (and separately `SSH_CLIENT`) is present in the environment, `False` when neither is (monkeypatched `os.environ`).
9. Adversarial: an empty-string `SSH_CONNECTION=""` still counts as "present" (presence-only check, never parses the value) — guards against a malformed env value silently disabling the safety net.

**JS — `dashboard/test/accounts_view.test.js` (new + two existing cases updated):**
10. Update the existing "empty, garbage and all-good inputs" case: `accountsSummary(null)` must no longer report `headline: 'All signed in'` / severity `'green'` (today's literal false-green bug, finding 1) — asserts the new "can't verify" headline/severity instead.
11. All rows `state: 'unreachable'` → headline is not `'All signed in'`, severity is `'unmonitored'`, regardless of row count.
12. All rows `state: 'works'` but every `verified_at` older than the 2×sweep-interval threshold → demoted for severity/headline purposes; headline is not `'All signed in'`, severity `'unmonitored'` (finding 2's literal "status file 2h old" scenario).
13. A `works` row with `live: false` (the ngrok case) never contributes a green severity to the summary (finding 3).
14. Asymmetry guard: a `failed` row with an ancient `verified_at` is **not** softened by staleness — stays `failed` (mirrors `judge()`'s own "only a working account is downgraded" rule; an old bad reading must not quietly disappear).
15. A mix of one fresh `works` row and other machines' unreachable/stale rows still reports `'All signed in'` only when something is genuinely currently verified-good — not a blanket "nothing is ever green" regression.
16. `effectiveState()` adversarial inputs: missing/`null`/`undefined` `verified_at`, a non-date string, an epoch number, and a *future* timestamp (clock skew) — missing/garbage defaults to "can't vouch" (stale); a future timestamp is clamped to age 0 / not stale, matching `stamped.py`/`stamped.js`'s existing precedent exactly (documents the deliberate choice rather than leaving it to accident).
17. Update the existing "worst first" fixture's two `works` rows to carry a fresh `verified_at` so that test's actual subject (ordering/grouping) isn't accidentally entangled with the new staleness rule.

**JS — new `dashboard/test/accounts_card.test.jsx` (render-level):**
18. A fresh `works` row renders the green dot and `data-severity="green"`.
19. A stale `works` row (old `verified_at`) renders the grey/`unmonitored` dot, `data-severity="unmonitored"`, and the detail text gains a "last confirmed … ago" clause.
20. A `live:false` row (ngrok) renders the grey dot, keeping its existing honest detail text unchanged.
21. A `failed` row with an old `verified_at` still renders red — staleness never masks a real failure (render-level mirror of test 14).

**JS — new `dashboard/test/staleness.test.js`** (for the extracted module, guards the HealthDashboard.jsx move):
22. `stalenessOpacity`: never-checked → 0.35, fresh (≤30 min) → 1, far past the fade range → floors near 0.35. Exact behavior as it exists today in `HealthDashboard.jsx`, just relocated.

**Misuse not explicitly in the ticket's list that I'm adding:** malformed `verified_at` (#16), the asymmetric "don't soften a real failure" case (#14/#21), the empty-string SSH env value (#9), and the "don't become universally grey" regression guard (#15) — each is a way this fix could overcorrect into a new false signal.

## Task List

1. `lib/accounts.py`: add `over_ssh: bool = False` to the `Ctx` dataclass; compute it in `_ctx_here()` from `"SSH_CONNECTION" in os.environ or "SSH_CLIENT" in os.environ`.
2. `lib/accounts.py`: in `check_claude_login`'s darwin branch, when the keychain lookup fails (`returncode != 0`) and `ctx.over_ssh`, return `unreachable` ("can't verify over SSH — the login keychain may be locked in this session") instead of `failed`.
3. `lib/accounts.py`: in `check_gh_login`'s final fallback branch, when `ctx.platform == "darwin" and ctx.over_ssh`, return `unreachable` ("can't verify over SSH — the keychain may be locked in this session") instead of `failed`; leave the `"not logged in"` and rate-limit branches untouched.
4. `lib/accounts.py`: `check_ngrok` returns `"live": False` alongside its existing `works`/detail; `check_one()` carries `"live": bool(got.get("live", True))` into the row (default `True` for every other check, matching existing truthful behavior).
5. `lib/accounts.py`: one-line docstring update noting the new `live` field, next to the existing `blocks`/`renew` explanation.
6. Write/confirm all Python tests (1-9) in `lib/tests/test_accounts.py` pass against steps 1-4.
7. New `dashboard/src/lib/staleness.js`: move `STALE_AFTER_MS` and `stalenessOpacity` out of `HealthDashboard.jsx`, exported, unchanged behavior.
8. `dashboard/src/components/HealthDashboard.jsx`: import `STALE_AFTER_MS`/`stalenessOpacity` from the new module instead of defining them locally; no behavior change.
9. New `dashboard/test/staleness.test.js` (test 22).
10. `dashboard/src/lib/accounts_view.js`: add `isStale(verifiedAt, now)` (using `STALE_AFTER_MS` from `staleness.js`), `effectiveState(row, now)` (demotes a `works` row to `unreachable` when `live === false` or stale; passes every other state through unchanged), and a small `demoteReason`/detail-note helper for the "last confirmed … ago" text.
11. `dashboard/src/lib/accounts_view.js`: rewrite `accountsSummary`'s `worst`/sort-key/`count(...)`/`headline` computation to use `effectiveState(row, now)` instead of raw `row.state`; add the "nothing verified" headline branch (zero rows, or no row's effective state is `works`/`failed`/`expiring`); change the empty-array `worst` fallback from `'works'` to `'unreachable'`; thread a `now` option through (default `Date.now()`).
12. `dashboard/src/components/AccountsCard.jsx`: `AccountRow` computes `effectiveState(row, now)` once and uses it for the dot color, the word, and the failed/expiring "Blocks" gate; `AccountsCard` passes its `now` prop into `accountsSummary`; add a `data-severity` attribute for test/debug visibility; append the staleness detail clause when demoted purely by age (ngrok's existing detail text already explains itself, so no extra clause there).
13. Update `dashboard/test/accounts_view.test.js`: fix the existing "empty, garbage and all-good inputs" assertions (test 10), add tests 11-17.
14. New `dashboard/test/accounts_card.test.jsx` with tests 18-21.
15. Run the full JS (`dashboard`) and Python (`lib`) test suites locally — not just the accounts-scoped ones — before opening the PR, per the "full suites before a hand-merge" rule.
16. Open the PR against this ticket (#1419) stating explicitly that it covers findings 1, 2, 3, 5 only, per Gil's 2026-12-03 ordering, and that the ticket stays open for 6-7 and 8-11 as follow-up PRs.