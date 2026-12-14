## North-star fit

**Reuses before adding anything new:**
- `cold_store.Drive.pack()`/`restore()` (lib/cold_store.py:965-1094) — copy→verify→delete and checksum-verified unpack already handle arbitrary `rels` inside a folder, the secret refusal (`SECRET_RE`), the in-use refusal (`files_in_use`/lsof), the free-space floor, and the per-mover lock (`mover_lock`). Packing a whole clone is just calling `pack()` with `rels = os.listdir(clone)` and `marker=True` — no new drive mechanics needed.
- `locations.Catalog` (lib/locations.py) — the per-machine SQLite + drive-copy location catalog already used by every `Drive.pack()` call; new `kind` values (`"clone"`, `"cache"`) need no schema change.
- `cleanup_sweep._decide_cold`/`move_worktrees_to_cold` (lib/cleanup_sweep.py:685-824) — the exact "idle N days, clean+pushed → whole move; else → leftovers-only" shape the ticket asks for already exists for worktrees. Per `config/cold_store.json`'s `drive.worktree_policy: "finished"` (the current default, superseding `parked`), pipeline worktrees whose run has ended **already** leave the machine wholesale regardless of PR state once clean/backed-up — this is a *stronger* version of the ticket's rule. **"parked pipeline worktrees: the same rule" needs no new code**; it's already shipped. The two genuinely new kinds are `~/Developer` clones and model/tool caches.
- `cleanup_sweep._ignored_paths`, `_unpushed`, `_cwds_in_use`/`_in_use`, `_default_running` (DISPATCH_TASKS), `GITHUB_REPO_RE`, `COLD_DAYS`, `MIN_MOVE_BYTES` — reused as-is for the clone mover's leftovers-only path, push check, in-use check, running-ticket check, repo resolution, and thresholds.
- `disk_triggers._list_worktrees` (lib/disk_triggers.py:220-236) — the exact `git worktree list --porcelain` parser the denial comment says must gate every clone move. I move this body into `cleanup_sweep.py` (as `linked_worktrees`) since `disk_triggers.py` already imports `cleanup_sweep`, not the reverse — `disk_triggers._list_worktrees` becomes a one-line delegate. No duplicate parser.
- `project_profile.resolve_clone`/`all_profiles`/`_catalog` — reused to compute "is this path any project's resolve_clone base" (the other must-have from the denial comment), and as the real "on first use" trigger for restoring a parked clone.
- `disk_trim.trim()`'s existing low-disk-triggered trimmer list (lib/disk_trim.py) — reused as the trigger for cache packing, replacing the current outright `NEVER_TRIM` protection for `~/.ollama`/`~/.cache/huggingface` with a cold-drive pack (ADR 0065 costly tier: moved only under disk pressure, never deleted).
- `cold_store.Store.ensure`'s shape ("no marker → return at once, no network") — mirrored as a new, small `Drive.ensure(path)`, reused by `resolve_clone` and exposed as `marvin-cold drive ensure PATH` for caches, rather than inventing a different restore trigger.

**Why this is the simplest sufficient approach:** every piece of actual drive mechanics (hashing, tar.zst, verify, delete, catalog, lock, secret/in-use/space refusals) is unchanged in `Drive`; all new code is *decision logic* (which paths qualify, which are protected) plus two new discovery/mover functions shaped exactly like the worktree mover they sit beside, plus one 10-line `Drive.ensure` and one call site in `resolve_clone`. No new file, no new storage format, no new CLI pattern.

**Where it spends/saves:** spends a few seconds of `git`/`lsof` calls per `~/Developer` entry once a day (cheap, no network); saves ~20 GB of lasting SSD headroom on the Mini per the ticket's purpose, and — because caches move only under disk pressure via the existing `disk_trim` hook — adds no new polling or scheduled job.

**Capability vs. passivity:** this is pure background housekeeping MARVIN already does for worktrees; extending it removes manual work Gil was doing by hand (the denial comment lists him moving Portfolio_Website, mitre-technique-prediction, the HF cache by hand). It leaves him more capable (less manual disk triage) without removing any judgment call that was his to make — the irreplaceable tier (dirty/unpushed/stashed clones) is never touched automatically.

**Which machine:** the Mac Mini, since it owns the cold drive (`config/cold-drive.json` `host`) and the ticket's purpose figures are Mini figures; the mover code itself is machine-agnostic (same as the worktree mover) and simply no-ops via `drive_root() is None` on any Mac without the drive.

---

## Decisions

<!-- marvin:decisions -->
### cache_list: Which caches to cover in this first pass?
- [ ] A: Just the two named in the ticket — `~/.ollama`, `~/.cache/huggingface`
- [ ] B: Also add `~/Library/Caches/ms-playwright` (currently in disk_trim's NEVER_TRIM as "required for parity tests") — needs its own restore note since it's not a model cache
- [ ] C: A and also pip/npm wheel caches for large ML packages (torch, etc.) if `~/.cache/pip` grows past a size worth archiving instead of deleting

### cache_trigger: When should caches move to the cold drive?
- [ ] A: Same low-disk threshold disk_trim already uses for disposable caches (`DISK_YELLOW_BELOW_PCT`, 20% free) — caches pack alongside npm/pip/brew in one low-disk pass
- [ ] B: A stricter, later threshold than disposable caches (e.g. only once disposable trims already ran and disk is still short) — since re-downloading a model is much slower than re-fetching an npm package

### clone_auto: Should the idle-clone mover run automatically every day (like the worktree mover), or only on demand?
- [ ] A: Automatic daily, in `run_daily_sweep`, same as the worktree mover (no confirmation step)
- [ ] B: Shipped as `marvin-cold drive move-clones` only (manual/cron-later), until a few manual runs build trust — mirrors auto-merge's "trust ramp" idea
<!-- marvin:decisions -->

---

## Tests to write first

Mapped to the ticket's "How we'll try to break it" list, plus the denial comment's must-haves, plus misuse the section didn't name.

1. **Dirty clone (uncommitted/untracked work)** → `_decide_cold_clone` returns leftovers-only; `move_dev_clones_to_cold` packs only `_ignored_paths`, the clone's tracked/untracked files never leave the SSD.
2. **Unpushed clone (local commits, no matching remote branch)** → same leftovers-only outcome, verified via the reused `_unpushed()` helper.
3. **Stashed work (`git stash list` non-empty) on an otherwise clean, pushed clone** → still treated as not-clean; leftovers-only, not whole-move.
4. **Clean, fully-pushed, idle ≥ `COLD_DAYS`** → whole-move: `drive.pack(path, rels=<all top-level entries>, marker=True)` is called, the folder ends up holding only `.marvin-cold.json`, and a location-catalog record with `kind="clone"` exists.
5. **In use via lsof (`files_in_use`) or a bare shell/editor sitting in the directory (`_cwds_in_use`/`_in_use`)** → refused, nothing moved, no catalog record written.
6. **A running dispatch task for that clone's repo (`~/.claude/dispatch/tasks/*.json`)** → refused regardless of idle time/clean state.
7. **Secrets present anywhere in the tree (`.env`, `id_rsa`, `*.pem`)** → `Drive.pack`'s existing `SECRET_RE` refusal fires; clone untouched (regression test confirming the whole-clone manifest scan actually reaches nested paths, not just top-level).
8. **Restore gives a byte-identical tree and clean `git status`** → pack a clean clone, `drive.restore(item_id)`, compare full byte/symlink tree to the pre-pack snapshot, and assert `git status --porcelain` is empty after restore.
9. **Drive missing/unplugged during restore** → `ColdError(UNREACHABLE, ...)` naming the item, directory left exactly as it was (marker intact, no partial extraction) — exercised via `Drive._connected()`.
10. **Linked worktree present (`git worktree list --porcelain` non-empty, or a `.git/worktrees/*` entry survives a crashed prune)** → refused before any hashing starts — the regression test for the marvin-voice incident (`linked_worktrees(clone)` non-empty ⇒ `_decide_cold_clone` returns `None, "has a linked worktree"`).
11. **Clone currently resolved as a project's `resolve_clone` base on this machine** (via a fake catalog `localPaths` entry) → refused even when otherwise idle/clean/pushed.
12. **Repeat run / idempotency**: running the clone mover twice on an already whole-packed clone (no `.git`, marker present) → second run doesn't rediscover it as a clone at all (the `.git`-is-a-dir filter excludes it), no error, no duplicate catalog write.
13. **Concurrency**: a second `pack()` call while one is mid-flight on the same drive is refused via the existing `mover_lock()` (`ColdError(BUSY, ...)`) — confirms the new callers go through the same lock, not a parallel one.
14. **Permissions/malformed entries**: a `~/Developer` entry with no readable `.git` (or `.git` is a file, i.e. itself a worktree) is skipped, not crashed on; one bad entry among several doesn't abort the whole sweep (mirrors the existing `broken` worktree handling).
15. **Stale state**: a `.marvin-cold.json` marker present but its id is missing from the location catalog (lost/rebuilt-wrong catalog) → `Drive.ensure`/`resolve_clone` surfaces `ColdError(NOT_PARKED, ...)` rather than silently treating the empty marker folder as a real clone.
16. **A person's mistake**: `--keep <name>` protects a named clone even though it otherwise qualifies for a whole move; a `--keep` naming a clone that doesn't exist is a silent no-op, not an error.
17. **Caches — in use**: packing `~/.ollama` while a process has a model file open is refused (reuses `in_use`), nothing moved.
18. **Caches — drive unreachable at the low-disk moment**: `disk_trim.trim()`'s new cache trimmer catches `ColdError` and the *other* (disposable) trimmers in the same pass still run — one dependency failing doesn't abort the trim.
19. **`Drive.ensure(path)` fast path**: no marker at the path → returns the path unchanged with zero drive/network calls (cost claim, mirrors `Store.ensure`'s O(1) no-marker path).
20. **`resolve_clone(profile, catalog, ensure=True)` on a parked catalog `localPaths` entry** → transparently restores via `Drive.ensure`/`restore` and returns the real path; with `ensure=False` (today's default call sites that don't pass it) it still returns `None` without touching the drive, preserving the documented contract.

---

## Task List

1. **Refactor the reusable linked-worktree check**: move `disk_triggers._list_worktrees`'s body into `lib/cleanup_sweep.py` as `linked_worktrees(clone: Path) -> list[dict]`; update `disk_triggers.discover_clones`/`clean_merged_worktrees` call sites to `cs.linked_worktrees`, and `disk_triggers._list_worktrees` becomes a one-line delegate (kept for any other caller). Add/extend tests in `lib/tests/test_disk_triggers.py` to confirm behavior is unchanged.
2. **`Drive.ensure(path)`** in `lib/cold_store.py`: read `.marvin-cold.json` at `path` (reuse `Store.marker`'s read pattern but against `Drive`'s own catalog); if present and `drive: True`, call `self.restore(marker["id"])`; else return `path` unchanged. Add `drive ensure PATH` to `_drive_main`/`main()`'s argparse wiring.
3. **Clone discovery + decision logic** in `lib/cleanup_sweep.py`:
   - `_dev_clones() -> list[Path]`: walk `HOME/"Developer"` for entries with a `.git` *directory* (excludes worktrees, whose `.git` is a file).
   - `_resolve_clone_bases() -> set[Path]`: lazy-import `project_profile`, call `resolve_clone(profile, catalog)` for every `all_profiles()` entry, collect non-None resolved paths.
   - `_clone_git_state(path) -> dict`: `{"dirty": bool, "stashed": bool, "unpushed": bool}` via `git status --porcelain`, `git stash list --porcelain`, reused `_unpushed()`.
   - `_decide_cold_clone(path, age_hours, linked, is_resolve_base, repo_running, in_use) -> tuple[str|None, str]`: in_use → None; resolve-clone base → None; linked worktree → None; repo has a running dispatch task → None; idle < `COLD_DAYS` → None; clean+pushed+not-stashed → `"whole"`; else → `"leftovers"` (or None if nothing ignored to move).
4. **`move_dev_clones_to_cold(drive, ...)`** in `lib/cleanup_sweep.py`, mirroring `move_worktrees_to_cold`'s shape: for `"whole"`, `rels = sorted(os.listdir(path))`, `drive.pack(path, rels, item_id=f"clone:{slug(path.name)}", kind="clone", project=repo, source_of_truth=f"https://github.com/{repo}" if repo else None, marker=True)`; for `"leftovers"`, `rels = _ignored_paths(path)`, same `pack(..., marker=True)` without removing anything else; catch `ColdError` the same way the worktree mover does (keep + stop on drive-level failure codes). Log via the same `_log_cold_moves`-style append to `OUTPUT_PATH`.
5. **Wire into the daily sweep**: add `run_clone_mover()` (parallels `run_finished_mover`), called from `run_daily_sweep` under the existing `not pull_only` guard, wrapped in try/except so a mover failure only logs a note and never breaks the sweep.
6. **CLI**: add `drive move-clones [--dry-run] [--keep NAME]` to `cold_store.py`'s argparse/`_drive_main`, matching `move-worktrees`'s existing flags and print format.
7. **`resolve_clone` auto-restore** in `lib/project_profile.py`: when a candidate path has no `.git` but has `.marvin-cold.json`, and `ensure=True`, lazy-import `cold_store`, call `cold_store.default_drive().ensure(path)`, re-check `.git`. Preserve the no-`ensure` behavior exactly (return `None`, no drive/network touch).
8. **Caches config**: add a `caches` list under `config/cold_store.json`'s existing `"drive"` object (name, path, source_of_truth), seeded per the `cache_list` decision once answered.
9. **`move_caches_to_cold(drive, caches=None, ...)`** in `lib/cleanup_sweep.py`: for each configured cache folder that exists and isn't in use, `drive.pack(path, rels=sorted(os.listdir(path)), item_id=f"cache:{name}", kind="cache", source_of_truth=..., replacement_cost="costly", marker=True)`; idempotent via `Drive.pack`'s existing "already on the drive" guard.
10. **Wire caches into `disk_trim.py`**: remove `~/.ollama` and `~/.cache/huggingface` from `NEVER_TRIM`; add a new trimmer function calling `cleanup_sweep.move_caches_to_cold(cold_store.default_drive())` inside try/except (drive unreachable → skip, logged, other trimmers unaffected), placed in the trimmer list per the `cache_trigger` decision's ordering.
11. **Tests**: `lib/tests/test_cleanup_sweep.py` additions for items 1–16 above (clone discovery/decision/mover); `lib/tests/test_cold_drive_mover.py` additions for `Drive.ensure` (items 15, 19); `lib/tests/test_disk_trim.py`/new cache tests for items 17–18; a `project_profile` test for item 20.
12. **Docs**: extend CONTEXT.md's "Cold store" section with the new `clone`/`cache` kinds and the `ensure`-on-`resolve_clone` behavior, so the next reader doesn't have to re-derive it from code.