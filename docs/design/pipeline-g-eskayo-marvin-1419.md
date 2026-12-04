## North-star fit

**Reuses before adding anything new:**
- `ctx.primary` (`lib/accounts.py` `_ctx_here`, already used for `marvin-bot`/`ngrok`'s `needed`) — reused as-is to decide "which machine owns the sweep and may alert" (finding 7), instead of inventing a new ownership concept.
- `usage_report.default_ssh` (`lib/usage_report.py:61`) — reused directly for the MacBook's peer-read of `accounts-status.json` (finding 6), exactly the "existing peer-read path" the 2026-12-03 triage comment named, instead of writing a second ssh-cat helper.
- `HealthDashboard.jsx`'s `STALE_AFTER_MS = 30*60*1000` (ADR 0033, "Stale verdict" in `CONTEXT.md`'s Vitals section) — the constant is lifted into `accounts_view.js` and re-imported by `HealthDashboard.jsx`, so the Accounts staleness rule shares the one existing 2×-sweep tolerance instead of a second guessed number.
- `check_claude_login`'s presence-only keychain pattern (`security find-generic-password -s ...`, no `-w`) reused verbatim for the two new mail-sorter keychain checks (finding 8), and `lib/mail_sorter.py`'s own documented command (`install_mail_sorter.sh:6`, `security add-generic-password -s marvin-mail-<account> -a <address> -w`) reused for the renew instructions.
- `instance.path(...)` (`lib/instance.py`) reused to decide per-machine whether the mail accounts are "needed" (a config file actually exists there), instead of hardcoding a machine name.
- `accounts.js`'s existing `renewPlan` fallback (anything outside `RENEWABLE` renders as "run this command") is reused as-is for the two new mail accounts — no JS change needed there.

**Simplest sufficient approach:** every fix is a narrow correction at the exact place the audit pointed to (one `Ctx` field, one branch in one check, one gating condition, one pure function's math, one new small CLI verb) — no new service, no new file format, no new polling loop.

**Resources:** the MacBook's accounts view stays local-file-first (unchanged, instant); the Python peer-read only runs on the rare path where the local file is missing. The primary's sweep is unchanged. The SSH/keychain fix removes a wrong classification, not a new network call. No new background jobs.

**Phone-OS direction:** none of this is mobile-specific, but it's a straight input to "nothing may break silently" (north star 2's reliability precondition) — exactly what Vitals is for.

**More capable, not more passive:** this makes the dashboard trustworthy enough that Gil can act on red/green at a glance instead of learning to ignore it (the ticket's own stated risk). No behavior here does something *for* him that he'd rather do himself — it just makes the signal honest.

## Tests to write first

**`dashboard/test/accounts_view.test.js`** (pure `accountsSummary`/row-view logic)
1. Existing `expect(accountsSummary(null).headline).toBe('All signed in')` (line 19) is **wrong under the fix** and must be changed to assert non-green/"unverified" — this is the "verify fails when code doesn't change a test" tripwire for finding 1.
2. All rows `unreachable` across machines (no works/failed/expiring anywhere) → headline is not "All signed in", severity is not `green`.
3. `generatedAt` parseable and 2 h old, all rows `works` → headline/severity forced off green (ticket's exact break-it case + Purpose metric).
4. Same stale timestamp, but a `failed` row present → red stays red (staleness must not hide a worse truth).
5. Fresh `generatedAt` (within 30 min) + all `works` → still "All signed in"/green (no regression).
6. Missing/unparseable `generatedAt` (`null`, `"garbage"`) → **not** treated as stale (first-run/local-only safety: nothing to distrust yet).
7. A row with `state: 'works', live: false` (ngrok-shaped) → row view resolves to `unmonitored` severity, not green "Works"; and when it's the *only* non-failed/expiring evidence on a machine, the overall headline still isn't "All signed in" (closes finding 3 without weakening finding 1's fix).
8. Huge input (≥5,000 synthetic rows) and garbage entries (`[null, 5, {id:1}]`, already present) don't throw and return a sane shape (bad/huge-input misuse).

**`dashboard/test/accounts.test.js`** (electron `accounts.js`)
9. `readAccountsStatus`'s `problem:'missing'` case: `createAccounts().list()` falls back to `execFile(... 'status' ...)`; a well-formed peer payload becomes the saved view (finding 6, "shows the other machines").
10. Peer fetch itself fails (`execFile` rejects) → `list()` keeps `problem:'missing'`, no crash, no silent fake data (dependency-failure misuse + "says plainly it can't see them").
11. Peer fetch returns malformed JSON / an explicit `{problem:"missing"}` payload → treated as still-missing, not silently accepted as a false empty-but-fine view (malformed-input misuse).
12. Local status file **present** → peer `execFile('status', ...)` is never invoked (resource/regression check: no needless network call on the common path).

**`lib/tests/test_accounts.py`**
13. `check_gh_login` with `ctx.via_ssh=True` and a generic non-matching nonzero exit (not "not logged"/"rate limit"/"error connecting") → `unreachable`, detail mentions it can't verify over SSH (finding 5's exact break-it case).
14. Same inputs with `ctx.via_ssh=False` (local) → still `failed` (proves the fix is SSH-scoped, not a blanket weakening — this is also the ticket's "revoke it, it turns red" case for a *local* check).
15. `ctx.via_ssh=True` with output containing "not logged" → still `not_set_up` (the new branch doesn't swallow a genuinely conclusive signal).
16. `main()`'s `check --via-ssh` flag sets `ctx.via_ssh=True`; `REMOTE_COMMAND` carries `--via-ssh` (so the Mini's own SSH-driven remote checks get the right classification automatically).
17. `sweep_and_alert()` with `ctx.primary=True` (the Mini) → unchanged: full `sweep()`, `write_status`, `alert_changes` all run (regression guard).
18. `sweep_and_alert()` with `ctx.pull_only=False, ctx.primary=False` (the MacBook) → returns a **local-only** check (this machine's own `check_here()`), `write_status` and `alert_changes` are **not** called — called twice in a row asserts zero alert-fire calls both times (finding 7's "press Renew twice → no duplicate/no network-wide alert").
19. `ctx.pull_only=True` still short-circuits to `{}` (existing behavior, kept).
20. `read_local_or_peer_status()`: local file present → returned directly, no ssh call (resource check).
21. Local file absent, the registry's one `kind=="desktop"` peer answers with a valid status → that status is returned.
22. Local file absent, peer ssh raises/returns malformed JSON → falls back to `{"accounts": [], "problem": "missing"}`, no crash (dependency-failure + malformed-input misuse).
23. Local file absent, no registered remote devices at all → clean `problem: "missing"`, no crash (empty-registry misuse).
24. New `check_mail_keychain(service)`: item present (`ctx.run` returncode 0) → `works`; absent (nonzero) → `failed` with a renew-pointing detail; `ctx.run` raising → `unreachable`; non-darwin platform → `unreachable`, never `failed` (dependency/platform misuse).
25. The exact argv passed to `ctx.run` for `check_mail_keychain` and `check_gh_login` never contains `-w` or any password/interactive-read flag — direct assertion that no check can pop a keychain/password dialog when run from launchd (ticket's explicit "no check ever opens a keychain or password dialog").
26. `needed` for the two new mail accounts: `instance.path("config","mail", f"{name}.json")` absent → `not_needed`; present → the check actually runs (mocked `ctx.run`).
27. `_github_live`: empty `x-oauth-scopes` header (fine-grained token) on an otherwise-`works` result → detail now says the repo-scope couldn't be confirmed from headers, rather than silently claiming full verification (finding 11).

I checked `mr_notification.alert_on_change`'s existing dedupe/concurrency guarantees and `write_status`'s atomic tmp-file + `os.replace` — neither is touched by this ticket's changes, so I'm relying on their existing coverage for "repeats/concurrency" rather than re-testing it here.

## Decisions
<!-- marvin:decisions -->
### unverified-headline: Headline/wording when no account on the card has a live-verified works/failed/expiring row (e.g. everything unreachable or the file is empty)
- [ ] A: "Nothing verified yet"
- [ ] B: "Couldn't verify any account"
- [ ] C: "No live checks yet"

### stale-headline: Headline/wording when the saved check is older than 30 minutes (2× the 15-minute sweep) and would otherwise read "All signed in"
- [ ] A: "Stale — hasn't checked in a while"
- [ ] B: "Last check is stale"
- [ ] C: "Not refreshed recently"

### chrome-bridge: Finding 9 (Claude in Chrome bridge) has no existing local signal in this codebase to check it non-interactively — how should this ticket handle it?
- [ ] A: Implement a best-effort check now: presence of the Chrome native-messaging-host manifest file only (config-only, dimmed the same way as ngrok's config check), with the known caveat that it can't detect "extension signed in, native host not connected"
- [ ] B: Defer finding 9 to its own follow-up ticket; this PR covers findings 1–8, 10–11
- [ ] C: Drop finding 9 for now (won't-fix until a real signal exists)

### setup-token-estimate: Finding 10 (setup-token expiry estimate resets if the token file is touched/copied) — no alternative signal was found in Anthropic's API response headers or elsewhere in this codebase
- [ ] A: Leave as-is (already labeled `estimated`, already warns 30 days ahead) — no code change
- [ ] B: Research whether Anthropic's API exposes a real token-expiry signal and wire it in — as a follow-up ticket, not this one

## Task List

1. `lib/accounts.py`: add `Ctx.via_ssh: bool = False`; thread it through `main()`'s `check --via-ssh` flag; append `--via-ssh` to `REMOTE_COMMAND`.
2. `lib/accounts.py`: in `check_gh_login`, when the fallback-`failed` branch is reached and `ctx.via_ssh`, return `unreachable` ("can't verify over SSH: the login keychain is locked in this session") instead — leaves local and conclusive (`not logged`/rate-limit) branches untouched. *(Finding 5)*
3. `lib/accounts.py`: add `Account.live: bool = True`; set `live=False` on the `ngrok` entry; propagate `acc.live` into every row `check_one` returns. *(Finding 3, data side)*
4. `dashboard/src/lib/accounts_view.js`: move `STALE_AFTER_MS` here (export it), update `HealthDashboard.jsx` to import it instead of redefining it; add a `rowView(row)` helper that dims `works`+`live:false` rows to `unmonitored`/"Configured"; rewrite `accountsSummary` to (a) require genuine `works`(live)/`failed`/`expiring` evidence before claiming "All signed in", and (b) force the green branch off when a parseable `generatedAt` is older than `STALE_AFTER_MS`. Wire the chosen Decisions copy in for both new headline strings. *(Findings 1, 2, 3)*
5. `dashboard/src/components/AccountsCard.jsx`: pass `generatedAt`/`now` into `accountsSummary`; swap `STATE_VIEW[row.state]` for the new `rowView(row)` in `AccountRow`.
6. `lib/accounts.py`: gate `sweep_and_alert()` on `ctx.primary` instead of `ctx.pull_only` — primary unchanged (full `sweep`+`write_status`+`alert_changes`); non-primary, non-pull-only returns a local-only `check_here()` result, writes nothing, alerts nothing. *(Finding 7)*
7. `lib/accounts.py`: add `read_local_or_peer_status()` (local file if present; else the registry's `kind=="desktop"` peer via `usage_report.default_ssh`; else `{"accounts": [], "problem": "missing"}`) and a `status` CLI subcommand that prints it as JSON. *(Finding 6)*
8. `dashboard/electron/main/accounts.js`: factor `parseStatus(text)` out of `readAccountsStatus` (carrying through an explicit `problem` field from the parsed JSON); in `createAccounts().list()`, when the local read is `problem:'missing'`, call `accounts.py status --json` and adopt its result only if it's genuinely good.
9. `dashboard/src/components/AccountsPanel.jsx`: surface `view.problem` ("can't see any machine's accounts right now" / "the saved check is damaged") alongside the existing `freshProblem` note.
10. `lib/accounts.py`: add `check_mail_keychain(service)` (presence-only, no `-w`, Mac-only) and two new `Account` entries `mail-gmail`/`mail-icloud`, `needed` driven by `instance.path("config","mail", f"{name}.json").exists()`, renew pointing at the documented `security add-generic-password -s marvin-mail-<account> -a <address> -w` step. *(Finding 8)*
11. `lib/accounts.py`: in `_github_live`, when `x-oauth-scopes` is absent on an otherwise-working token, append a note that repo-scope coverage can't be confirmed from headers (fine-grained token). *(Finding 11)*
12. Resolve `chrome-bridge` and `setup-token-estimate` per the owner's answers once given; implement whichever option was chosen (or leave a tracking ticket, per the answer).
13. Run the full Python + dashboard test suites (per `feedback-full-suites-before-hand-merge`) before opening the PR, not just the touched files.