## North-star fit

- **Reuses:** the existing literal-dict-entry pattern already in `lib/model_registry.py:_ensure_exists()` (the other 10 model entries, lines 102–191) and the existing sync-guard test `lib/tests/test_model_registry.py::TestBootstrapDictVsRealConfig::test_bootstrap_matches_real_config_models` (lines 339–370). No new mechanism, script, or test design is needed — this is a one-entry data correction to a hand-maintained fallback dict.
- **Simplicity:** the failure is pure data drift, not a logic bug. `config/models.json` is the real config (ADR 0085: "`config/models.json` capabilities are the natural place to hold" the job×tier table) and is kept current by the mac-mini auto-sync ([[Marvin cross-machine sync]], settled 2026-10-26 — a legitimate, already-accepted mechanism, not something to undo). `lib/model_registry.py`'s `_ensure_exists()` bootstrap dict is a hand-written fallback seed used only when `config/models.json` doesn't exist yet (production always has the file checked in, so this only fires for `TemporaryRegistry` test fixtures). Two auto-sync commits (`21b58fe`, `f254a47`) added a new model, `Qwen2.5-7B-Instruct-Q4_K_M` (box-research reader, marvin#651), and updated `qwen2.5:7b`'s metadata — legitimate ops data, pushed straight to main by `code_sync.py`, bypassing PR-gated CI. The bootstrap dict's key-set assertion (`bootstrap_models == real_models`) then caught the drift, as designed, on the next `main-red` run. The smallest correct fix is adding the missing entry (and syncing `qwen2.5:7b`'s metadata while I'm there, since it's now also stale) — not touching the assertion, which the ticket explicitly forbids weakening.
- **No revert needed:** the "breaking merges" are legitimate machine-state syncs (a new locally-available model), not a bad human PR — reverting them would falsify the model inventory. Fix forward only.
- **Cost:** near-zero — a ~10-line dict literal addition plus one new unit test. Avoids re-running the 15-minute CI suite more than once.
- **User capability:** this is pure main-health plumbing; it doesn't touch anything Gil interacts with directly, but keeps the merge gate (and therefore every other PR) unblocked.
- **Recurrence risk (flagged below as a Decision, not acted on silently):** this exact failure mode will recur every time `code_sync.py` pushes a new/removed model key to `config/models.json`, since that push bypasses CI. Fixing that structurally is a bigger change than this P0 ticket's scope, so I'm surfacing it rather than silently expanding scope or silently leaving it.

## Tests to write first

From "How we'll try to break it":
1. **Run the failing test again on a clean checkout, not just the fix worktree.** → No new test needed; re-run `lib/tests/test_model_registry.py::TestBootstrapDictVsRealConfig::test_bootstrap_matches_real_config_models` after the fix, both in this worktree and via `.github/run-check.sh python` semantics (full suite), to confirm it's not an artifact of stale state in one checkout.
2. **Fix doesn't just hide the failure (skip/widened tolerance/deleted assertion).** → Diff-review check, not a new test: confirm the PR diff to `lib/tests/test_model_registry.py` is empty (assertion, message, and set-equality logic at lines 363–364 and 369–370 stay byte-for-byte unchanged) and the only change is to `lib/model_registry.py`'s data literal.

New test (the ticket's list didn't name this case, but it's the one misuse the aggregate key-set check actually misses):
3. **`test_bootstrap_box_research_model_metadata_matches_config`** (new, in `TestBootstrapDictVsRealConfig`): asserts the bootstrap dict's `models["Qwen2.5-7B-Instruct-Q4_K_M"]` entry equals `config/models.json`'s entry field-for-field (`heavy`, `location`, `reason`, `runtime`, `size_gb`, `used_by`). Reason: the existing guard only compares *key sets*, so a future edit that adds the right key with wrong metadata (e.g. wrong `size_gb`) would pass silently. This closes that gap without weakening anything.

Other misuse categories from the general checklist, checked and found not applicable to this change (a static dict-literal correction, no new branches/IO/concurrency):
- *Bad/empty/huge/malformed input:* `_ensure_exists()` takes no input; nothing to fuzz.
- *Dependency failure:* no new dependency introduced.
- *Repeats/concurrency:* `_ensure_exists()`'s first-write path already has a known pre-existing race (no flock on initial creation, unlike `register()`) — out of scope, since this fix doesn't touch that control flow and fixing it would exceed "small fix."
- *Wrong permissions / stale state / person's mistakes:* unchanged by this fix; `_write()`'s existing atomic-replace behavior is untouched.

## Decisions

<!-- marvin:decisions -->
### recurrence: this exact main-red pattern (auto-synced `config/models.json` drifting from the hardcoded bootstrap dict) will recur on the next model add/remove synced from a machine. Fix now, or track separately?
- [ ] Fix this occurrence only; open a new follow-up ticket for the structural fix (e.g., have `code_sync.py` run this test before pushing, or derive the bootstrap set from `config/models.json` at import time instead of hand-duplicating it) — keeps this P0 ticket small and fast.
- [ ] Also harden it in this same PR (small addition: a pre-push check in `code_sync.py` that runs `test_bootstrap_matches_real_config_models` before committing a `config/models.json` change, failing the sync instead of main).
- [ ] Leave as-is: treat each recurrence as its own `main-red` P0 ticket (current behavior) — no code change beyond today's fix.
<!-- /marvin:decisions -->

## Task List

1. Add `Qwen2.5-7B-Instruct-Q4_K_M` to the bootstrap `models` dict in `lib/model_registry.py:_ensure_exists()` (initial dict, ~line 191), copying the exact field values currently in `config/models.json` (`heavy: True`, `location: "mac-mini-2012:~/llm/models"`, `reason: "local research reader on the box: extracts quoted findings from fetched pages, CPU-only llama-server"`, `runtime: "llama-server"`, `size_gb: 4.7`, `used_by: "box-research (HomePod root research, marvin#651)"`, `last_used: None`).
2. While there, sync the bootstrap's `qwen2.5:7b` entry's `heavy`, `location`, `reason`, and `used_by` fields to match `config/models.json`'s current values (`heavy: True`, `location: "mac-mini-1:~/.ollama"`, `reason: "fast local research reader on the Mini (Metal); same Qwen2.5-7B as the box, ~25x faster"`, `used_by: "box-research runner (HomePod root research, marvin#651)"`) — not required to pass the failing assertion (it's key-set only), but prevents the metadata test added in step 3 from needing a second pass, and keeps the fallback honest.
3. Add `test_bootstrap_box_research_model_metadata_matches_config` to `TestBootstrapDictVsRealConfig` in `lib/tests/test_model_registry.py`, asserting field-for-field equality between the bootstrap entry and `config/models.json`'s entry for `Qwen2.5-7B-Instruct-Q4_K_M`.
4. Run `~/.agents/venv/bin/python -m pytest lib/tests/test_model_registry.py -v` locally; confirm all tests pass, same test count as before plus the one new test (no skips added).
5. Run the full suite (`.github/run-check.sh python`) once to confirm no other test depends on the old bootstrap state, matching the ticket's "run on a clean checkout" requirement.
6. Open the PR against `main`, name "Closes #1787", include the Decisions block above, and note in the PR body which of the two auto-sync commits (`21b58fe`, `f254a47`) caused the break and why no revert was used.