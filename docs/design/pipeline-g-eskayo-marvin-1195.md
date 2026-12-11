## North-star fit

**Reuses, before adding anything new:**
- `lib/history_store.py:connect()`/`ensure_schema()` (ADR 0080) — the one-store-per-Mac, versioned-schema pattern. The new migration ledger is one more table in the same `~/.agents/var/marvin.db`, opened through `history_store.connect()`, not a new file or a new lock scheme.
- `lib/history_store.py:migrate()`'s `fcntl.flock` mutual-exclusion pattern — reused directly for "two runs at the same time."
- `lib/code_sync.py:peer_care_after_sync()` (called from `main()` at the end of every `pull`/`mirror`, line ~1494) — this is the *exact* existing precedent for "something that runs automatically right after an engine update is pulled, identically on macOS (launchd) and the Kali box (`marvin-mirror.service` → `code_sync.py mirror`), rides the sync instead of adding a clock, and never breaks the sync if it fails." The migration runner hooks in the same way, right beside it.
- `lib/health_checks.py`'s `default_checks()` list (~line 2040) + `_result()` helper + the `check_machine_state_everywhere()` / `check_repo_sync_everywhere()` per-machine SSH-probe pattern (line 1669) — reused for the Health card, including its existing Mac-only live-probe vs. Kali-box-local-sweep split (README `config/mac-mini-2012/README.md` §9/§10 — the box already feeds its own health state through `marvin-observer-feed.timer`; no new cross-machine channel needed).
- `lib/host_os.py:os_name()` ("macos"/"linux") — reused as the vocabulary for a migration's OS applicability, instead of inventing new constants.
- `lib/machine_profile.py:registry_id()` / `pull_only()` — unchanged, used only to decide what to report, not duplicated.
- `lib/addon_migrate.py:apply_legacy_grant()` and `lib/migrate_ticket_stages.py:plan()/main()` — called as library functions from thin migration wrappers, not reimplemented.

**Simplest sufficient approach:** no new database, no new lock file beyond one flock, no new scheduler (nothing is Mac-only in the runner because the hook point, `code_sync.py`, already is the one module that's invoked identically by launchd and systemd). One new table (`migrations_applied`), one new small runner module, one folder of thin wrapper scripts, one new Health check.

**Resource cost:** plain code, no tokens. The schema addition is `CREATE TABLE IF NOT EXISTS` (O(1) per connect, no version-gate machinery needed since there are no views to race on). Running the four folded-in migrations is O(1) after the first successful run on each machine forever after.

**Phone-OS direction:** this is squarely north star 2 — the same baseline runs the same way on every machine type, and a fresh machine reaching "every migration applied" is what lets a future `@factory` image exist.

**More capable or more passive:** this removes a human memory-dependent step ("someone remembers to run it") without removing judgment from anything a person should decide — unsafe migrations still wait for a person's Approve.

**Correction to the ticket's own stated fit:** the ticket's "North-star fit" line says the existing one-off steps listed in Purpose move in "as the first migrations," and lists `portfolio_migrate` among them. I checked `lib/portfolio_migrate.py` and `CONTEXT.md`'s entries 9–10: it rewrites specific WordPress pages on the shared **dev site** (not per-machine local state), takes a page URL as an argument, and is already reported "batch done" there (15/17 pages, 2026-10-05). Running it from the per-machine migration runner is architecturally wrong on two counts: (a) its "once-only check" is per-page content state on one external site, not per-machine state, so recording it "done" in each machine's own `marvin.db` doesn't mean what every other row in that table means; (b) it is **not safely repeatable** — a second machine calling it against an already-migrated page hits a real `MigrationError` ("not a WP Coder sandwich"), which would look like a genuine failure and (per the ticket's own "a failed migration stops the run there" rule) wrongly block every later migration on that machine forever. I'm excluding `portfolio_migrate` from the folded-in set. The other four ones named in Purpose (`install-gh-gate.sh`, `history_store`'s internal `migrate()`, `migrate_ticket_stages.py`, `addon_migrate.py`) are genuinely per-machine local-state steps and do fold in.

## Decisions

The ticket's own two Decisions are already answered (checked): migrations marked safe run automatically right after a pulled/mirrored update; the rest wait for Approve. Fresh machines run every migration rather than just marking it done. One further implementation-scope choice isn't covered by either and changes deliverable size, so it needs the owner's call:

<!-- marvin:decisions -->
### approve-mechanism: How does a person actually press "Approve" on a migration marked unsafe, for this ticket?
- [ ] Build a Health UI action now (a new dashboard/webhook route, mirroring the existing Safety-reviews Approve flow in `skills/safety-monitor`)
- [x] CLI only for v1 (`migration_runner.py run --allow <id>`); Health only *displays* pending/failed migrations (as the ticket's acceptance criteria literally ask); a dashboard button is a follow-up ticket

I made the CLI-only call myself (checked it) because the ticket's "What to build" only asks Health to *show* pending/failed migrations, not to add an approval control, and because none of the four migrations being folded in this round are actually marked unsafe (see below) — so no one will hit this path yet. Flagging it as a Decision anyway since a safety-gated migration will eventually need one.

**Safety marking of the four folded-in migrations:** all four (`install-gh-gate`, the `history_store` internal copy, `migrate_ticket_stages`, `addon_migrate`) are marked `SAFE = True`. None of their original scripts had an approval gate — each was already meant to "just run" — so gating them now would be a regression, not a safety improvement. `SAFE = False` exists in the runner for future migrations that need it.

## Tests (written first)

Against the ticket's "How we'll try to break it," plus misuse cases that section missed:

1. **A migration that fails halfway, then is retried.** `run()` raises on first call; the ledger records `failed` with the error detail; a second run attempts that same migration again (not skipped), and on success records `applied` with the commit it succeeded at.
2. **Later migrations never run past a failed one.** A failing migration 0002 followed by a never-attempted 0003: after the run, 0003 has no row at all (not even "pending" — pending is "absence of a row," not a stored state).
3. **Two runs at the same time** (an update and a session-start trigger together). One process holds the `fcntl.flock`; the second blocks or exits "already running," and no migration is double-applied (assert via a lock held in a thread/subprocess and a second runner call observing it).
4. **A migration renamed or changed after some machines ran it.** Same numeric id, different file content/hash than what's recorded as applied: the runner flags it (yellow in Health) rather than silently re-running or silently trusting it.
5. **A migration deleted after being applied.** Its ledger row stays; discovery (which only walks files on disk now) doesn't error on an orphaned row.
6. **A machine several migrations behind.** Starting from an empty-ish ledger with only 0001 applied, a run applies 0002, 0003, 0004 in order in one pass.
7. **An empty store.** First-ever connect on a machine with no `marvin.db`: the table is created and every applicable migration runs to completion in one pass (the "fresh" Decision).
8. **A corrupted store.** A `marvin.db` that fails `PRAGMA quick_check` / raises `sqlite3.DatabaseError` on open: the runner fails loudly (propagates, surfaces in Health as unmeasured/yellow via `_unknown()`), never silently starts an empty ledger over it.
9. **A migration for the wrong OS.** `OS = {"macos"}` on a Linux run: recorded as `skipped-os`, and the *next* migration (right OS) still runs in the same pass — a skip never stops the run the way a failure does.
10. **The box offline during an update.** `mirror()` simply never runs that cycle; no migration state changes; nothing in the runner needs to know the box exists (per-machine independence already holds).
11. **A precondition genuinely absent on this machine** (addon_migrate's `instance.json` doesn't exist — true by design on the Kali box, ADR 0071). The wrapper must record `skipped`, not `failed` — calling `addon_migrate.main()`'s raw exit code 1 here as a failure would permanently block every later migration on that machine. Test this exact case against the real `addon_migrate.apply_legacy_grant()` function, not a mock.
12. **A person's mistake: mismatched or duplicate ids.** A migration file `0005_x.py` whose `ID = 7`, or two files both declaring `ID = 3`: discovery refuses clearly at startup rather than silently misordering.
13. **Each dependency failing, tested against the real collaborator, not a mock:**
    - `migrate_ticket_stages` wrapper against real files in a temp `~/.claude/logs/ticket-stages`-shaped dir (old-name and merge-needed cases), using the real `plan()`/`main()` — a retried run after a partial move doesn't duplicate or drop events (reuses its existing merge-by-timestamp behavior).
    - `install-gh-gate.sh` wrapper actually invoked (subprocess) against a temp `HOME`, asserting idempotent re-run and macOS-only `OS`.
    - the `history_store.migrate()` wrapper against a real old-format db fixture (reusing `lib/tests/test_history_store.py`'s existing fixtures/approach) — its already-idempotent `{"status": "done"}` return becomes this migration's "applied, no-op" on repeat.
14. **Repeats and concurrency with an unrelated writer.** A plain `history_store.connect()` call from another "process" (thread) concurrently with a migration run — WAL + busy_timeout already cover this; a test asserts no deadlock/exception propagation either way.
15. **Wrong permissions.** The migrations folder or `marvin.db` not writable: the runner fails loudly for that machine's run, not silently as "all applied."
16. **Stale state.** A ledger row for a migration id the runner itself has never seen this run (engine rolled back to an older commit than when that migration was added): tolerated, ignored, not an error.
17. **`run_due_migrations_after_sync` must never break the sync it rides on** — mirrors `test_a_spawn_failure_never_breaks_the_sync` exactly: an exception inside the migration runner is caught and logged (`error_log.record`), and `code_sync.pull`/`mirror` still complete normally.
18. **Health never reports false green.** A `check_migrations()`/`check_migrations_everywhere()` call when the ledger can't be read returns `unknown`/yellow (never a stale cached green), and a genuinely all-applied, no-pending state returns green with the engine commit of the most recently applied row.

## Task List

1. Add `migrations_applied` table + accessors to `lib/history_store.py` (or a small sibling module that imports `history_store.connect()`): `migration_id INTEGER PRIMARY KEY`, `status`, `engine_commit`, `source_hash`, `detail`, `applied_at`. Write the ledger tests (items 1, 2, 4, 5, 7, 8, 16 above) first, against a real temp `marvin.db`.
2. Build `lib/migration_runner.py`: discovery of `lib/migrations/*.py` by filename-ordered `importlib` load (not a package import), the `fcntl.flock` single-run lock (item 3), id/duplicate validation at discovery (item 12), the per-migration execute-record-stop-on-failure loop respecting `OS` (item 9) and `SAFE` (auto vs. queued-for-approval), and a `status()`/`pending()` read API for Health. CLI: `run` (apply due-and-safe), `run --allow <id>` (the Approve path), `status --json`.
3. Write the four migration wrappers in `lib/migrations/`:
   - `0001_install_gh_gate.py` — `OS = {"macos"}`, `SAFE = True`, subprocess-runs `bin/install-gh-gate.sh`.
   - `0002_history_store_schema.py` — `OS = None`, `SAFE = True`, calls `history_store.migrate()`, treats `MigrationError` as this migration's failure.
   - `0003_ticket_stage_names.py` — `OS = None`, `SAFE = True`, calls `migrate_ticket_stages.plan()`/apply logic directly against `ticket_stages.STAGES_DIR`.
   - `0004_addon_legacy_grant.py` — `OS = None`, `SAFE = True`, calls `addon_migrate.apply_legacy_grant()` directly; records `skipped` (not `failed`) when `instance.json` doesn't exist (item 11) — the test I'd regress hardest against.
4. Hook `run_due_migrations_after_sync(action, repo)` into `lib/code_sync.py`, modeled line-for-line on `peer_care_after_sync` (same gating: `action in ("pull", "mirror")`, `repo == DEFAULT_REPO`; wrapped so a failure is logged via `error_log.record` and never raises past it), called from `main()` beside the existing `peer_care_after_sync(sys.argv[1], repo)` call. Write item 17's test against this first.
5. Add `check_migrations()` (local machine) and `check_migrations_everywhere(reachability)` (Mac-only live SSH probe, mirroring `check_machine_state_everywhere`) to `lib/health_checks.py`, registered in `default_checks()`. Surface: pending count, failed migration + its error, and the engine commit of the most recently applied row, per machine. Write item 18's tests first.
6. Update `CONTEXT.md` with a short new entry (the pattern: one runner, folder of numbered migrations, done-marker in `marvin.db`, Health visibility) once the above is implemented and tested, following the existing numbered-entry convention near items 9–10.