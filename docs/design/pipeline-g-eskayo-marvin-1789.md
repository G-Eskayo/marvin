Both ADRs check out. I have enough to write the final plan.

## North-star fit

- **Reuses (no new mover needed):** `lib/cold_store.py`'s `Drive` (copy → verify → delete, tar.zst, sha256 checked restore) and the `move_worktrees_to_cold` / `move_dev_clones_to_cold` pattern (marvin#1437); `cleanup_sweep.py`'s daily non-pull-only-node integration; `disk_ledger.py`'s `moved_to_cold_kb` tally pattern; the existing cold-mover Health card in `health_checks.py`; ADR 0065's replacement-cost tiers (disposable build output deleted outright, costly simulator erase, irreplaceable dirty worktrees backed up not deleted); ADR 0056's low-space gate for costly-tier actions. **All of this is already reused** — not by a plan, but by an already-open implementation, PR #1791 (branch `ticket/1789-cold-offload`), which I read file-by-file rather than trusting its own description.
- **Simplest sufficient approach:** re-authoring this ticket from scratch would be the *opposite* of sufficient — PR #1791 already is a single new module (`lib/cold_offload.py`, 468 lines) plus one CLI verb and small hooks into the four existing systems above, instead of three bespoke movers.
- **Resource cost:** redoing this ticket would burn a full flagship implementation+test pass (~1,000 lines, 48 tests, a real dry run on the Mini) to reproduce work that already exists, is already test-first, and is already dry-run-verified against df. That is pure waste against north star 1. The frugal move is to get the existing PR merged, not to duplicate it.
- **Phone-OS / capability:** neutral-positive — keeps mac-mini-1 healthy and autonomous (a precondition for north star 2's reliability requirement); it automates disk hygiene Gil was doing by hand (today's manual `.build` deletion, manual simulator erase), making him more free, not more passive.
- **Machine:** mac-mini-1 only, matching the ticket and `cold_store.json`'s per-Mac config — no change needed there.

## Finding: the ticket is already implemented and blocked by something outside its scope

PR #1791 (open, mergeable, branch `ticket/1789-cold-offload`) implements items 1–3 of "What to build" and all three acceptance criteria. Verified directly against its diff, not its description:

- **Item 1 (hand-made worktrees):** `test_merged_clean_pushed_hand_worktree_is_packed_then_removed`, `test_the_main_checkout_is_never_listed_even_when_its_branch_pr_merged`, `test_lsof_failing_moves_nothing_rather_than_guessing_no_one_is_inside`, `test_a_session_in_a_sibling_with_a_longer_name_does_not_protect_this_one`, `test_a_dirty_hand_worktree_is_never_backed_up_or_committed`, `test_a_symlink_in_developer_pointing_at_a_worktree_is_not_followed` — this is the acceptance criterion's named case ("a live session's cwd is never moved") plus the misuse cases it would have missed (lsof failure fails closed, prefix-name collision, symlinks).
- **Item 2 (build output):** `.build`/`DerivedData`/`node_modules`, idle-days gated, `test_a_tracked_build_folder_is_never_deleted`, `test_a_node_modules_link_is_never_followed_and_its_target_survives`.
- **Item 3 (simulators):** `test_idle_shut_down_simulators_are_erased_only_when_the_disk_is_short` (ADR 0056 gate), `test_a_booted_recent_tiny_or_unavailable_simulator_is_kept`, `test_simulator_dry_run_erases_nothing_and_a_failed_erase_is_reported`.
- **Acceptance criterion 2 (dry run, df not du):** `test_run_offload_measures_free_space_with_df_and_records_categories`, plus a real dry-run transcript in the PR body from mac-mini-1 itself.
- **Acceptance criterion 3 (Health card):** `test_health_cold_mover_card_counts_the_offload_categories`.

**What's actually blocking it is unrelated to this ticket.** CI's "Python tests" job failed on `lib/tests/test_model_registry.py::TestBootstrapDictVsRealConfig::test_bootstrap_matches_real_config_models`: `config/models.json` (auto-synced from the Mini's live Ollama state — two of the last three commits on `main` are `auto-sync (mac-mini)` touching exactly this file) now lists `Qwen2.5-7B-Instruct-Q4_K_M`, which `lib/model_registry.py`'s hardcoded bootstrap dict doesn't have. I confirmed this is still broken on current `main` right now (`config/models.json` has the model; `lib/model_registry.py` doesn't), so it will fail CI for **any** PR, not just #1791 — rebuilding PR #1791 on current `main` (as the automated send-back comment promises) will fail the same way again until this is fixed separately. Per "Main green: CI is the one judge," this is a real main-branch regression, not a flake to retry past.

## Gap: item 4 (Ollama) is not in PR #1791

The ticket's "What to build" lists moving `~/.ollama/models` (6.4 GB) onto the cold volume via `OLLAMA_MODELS`, after measuring load-time cost. PR #1791 built the measurement tool (`lib/ollama_cold_bench.py`, read-only, numbers in the PR body: ~15x slower first load from the drive, ~50s vs ~3s for the 4.7 GB model) but explicitly did **not** move the models or set `OLLAMA_MODELS`, stating this was "decided by Gil on 2026-12-17 to be done by hand, outside this PR." That claim isn't corroborated anywhere in the issue or its comments — it's the PR's own (AI-authored) assertion. The acceptance criteria don't name Ollama explicitly, so this may be fine, but it's a real gap against "What to build" that shouldn't be waved through silently.

<!-- marvin:decisions -->
### ollama-scope: is Ollama model relocation (item 4) actually done, or does it still need code?
- [ ] Already done by hand on mac-mini-1 (per PR #1791's claim) — close item 4 as complete, no further PR needed
- [ ] Not done — add `OLLAMA_MODELS` cold-volume relocation to this ticket's scope, test-first, before merge
- [ ] Not done, but defer to a new follow-up ticket — merge PR #1791 for items 1–3 now, track item 4 separately

### registry-fix: how should the unrelated main-branch regression (`test_bootstrap_matches_real_config_models`) be handled?
- [ ] Fix it in a small separate PR first (sync `lib/model_registry.py`'s bootstrap dict with `config/models.json`), then rebase PR #1791
- [ ] File it as its own ticket for someone else to pick up; leave PR #1791 blocked until then
- [ ] Have this same agent run fix it inline as part of unblocking #1789, scoped as a one-line bootstrap-dict update, separate commit
<!-- /marvin:decisions -->

## Tests to write first (if item 4 is added to scope)

The ticket has no "How we'll try to break it" section, so these are derived from the acceptance criteria plus standard misuse categories, matching PR #1791's existing style:

1. A model load from the cold-volume `OLLAMA_MODELS` path still succeeds and returns correct output (not just "doesn't crash").
2. The cold drive is unreachable/unmounted at load time → falls back to the internal disk rather than failing the load silently (fail-safe, per `cold_store.py`'s existing `Drive.ensure()` contract).
3. A model file is mid-read by a running Ollama process when a move is attempted → the move is refused (same `lsof`-style guard as hand-made worktrees), never a partial copy.
4. Dry run reports the estimated load-time cost (from `ollama_cold_bench.py`'s numbers) and moves nothing.
5. Concurrent moves/loads (sweep runs while Ollama is mid-load) don't corrupt or double-copy a model.
6. Wrong permissions on the cold volume path → move fails closed, logged, internal disk untouched.
7. A model blob larger than remaining cold-drive space → refused up front, not a half-written file.

These extend rather than duplicate `test_cold_offload.py`'s 48 existing adversarial cases (lsof failure, dirty state never backed up, symlinks, tracked-vs-ignored, df-not-du, low-space gate, failed erase, dry run) and `test_ollama_bench_reads_without_writing_and_estimates_from_measured_speed`, which only covers the read-only benchmark, not an actual relocation.

## Task List

1. Decide `ollama-scope` and `registry-fix` (Decisions above) — these determine whether any code is written at all.
2. If `registry-fix` says fix inline: one-line sync of `lib/model_registry.py`'s bootstrap dict to add `Qwen2.5-7B-Instruct-Q4_K_M` (or whatever `config/models.json` currently lists), as its own commit, not mixed into the cold-offload diff.
3. Rebase PR #1791's branch (`ticket/1789-cold-offload`) onto current `main` and push, so CI reruns past the fixed registry test — do not reopen or recreate its existing work.
4. If `ollama-scope` says code is still needed: add `OLLAMA_MODELS` cold-volume relocation to `lib/cold_offload.py` (or a sibling function reusing `cold_store.Drive`), write the 7 tests above first, then the implementation, then wire it into the same dry-run/real-run CLI path and Health card category count PR #1791 already built.
5. Re-run `marvin-cold drive offload --dry-run` then the real run on mac-mini-1, recording `df` free space before/after (never `du`), and confirm the Health disk card's counts match.
6. Get PR #1791 (updated) through the merge gate; do not hand-merge past a red main.