## North-star fit

**Reuses:** `skills/research-colony/scripts/sbir_monitor.py`'s whole shape — `SourceError`/`ProfileError`-style validation exceptions, `_write_json()`'s atomic tempfile+`os.replace` write, `tell()` wrapping `lib/notify.py`'s `notify()` (the one alert path, ADR 0083), the `run()` pattern of per-item state keyed by id with a `told` flag (so "seen twice → one alert" and "retry only what failed" fall out for free), and `show()`/`main()`'s CLI shape. `run_colony.py:main()` is reused unchanged in spirit: it already calls `source_monitor.main()` unconditionally and never gates on its return value — `model_watch.main()` slots in next to it the same way, so one broken step can't take down `correlate`/`research_digest`. Real, already-measured hardware facts come from `docs/research/local-models-review-2026-11-11.md` (Mac mini M4 16 GB, MacBook Pro M1 16 GB, mac-mini-2012 16 GB i7-3615QM, **no CUDA anywhere**) instead of guessing RAM sizes.

**Simplest sufficient approach:** no new timer (ticket says so explicitly, and north star 1 agrees — the daily colony trigger already exists); no model call (deterministic, matches the ticket and north star 1's compute-minimising); one HTTP call per watch-term for search, one recursive-tree call per surviving candidate for size — never per-file. No download, no code execution, ever.

**Resources:** spends a handful of bounded HF API calls per day, zero paid tokens. Saves a new cron/launchd entry and a new live cross-machine RAM-probing system — it reads the RAM figures MARVIN already measured and wrote down rather than building fresh plumbing to ask each machine.

**Phone-OS fit:** a proactive, tell-me-only-when-it-matters background watcher through the one alert path that ADR 0083 already means to grow multi-channel (desktop → dashboard → phone) without this script changing.

**Machine:** the Mini (`mac-mini-1`), same as the rest of research-colony — "one machine owns the job," matching `sbir_monitor.py`'s own siting rule, no new decision needed there.

**More capable or more passive:** more capable. It removes a repetitive manual HF-browsing chore Gil explicitly asked for, but never decides for him — nothing is downloaded, nothing uploaded code runs, and "unverified" uploads are alerted, not filtered out, so the choice to trust or download stays his.

## Decisions
<!-- marvin:decisions -->
### machine_registry: Where should model_watch read MARVIN's machines' memory from?
- [ ] A: Extend the existing device registry (`marvin-network.json`, read via `lib/machine_profile.py`) with a `memory_gb` field per device, and read it from there. Reuses the one real cross-machine device registry (also used by `pull_only()`, task-dispatch); risk: touches a schema other systems (health, task-dispatch) already depend on.
- [ ] B: A new, dedicated `instance/config/model-watch/machines.json` (small, static, Gil-maintained, same pattern as the watchlist and `sbir_monitor.py`'s `profile.json`). Fully isolated from other systems; costs one more small private-instance file.

## Tests to write first

Mirroring `skills/research-colony/scripts/tests/test_sbir_monitor.py`'s shape (fake HF via an injected `get_json`, `STATE_DIR`/`tell` monkeypatched to `tmp_path`):

From the ticket's "How we'll try to break it":
1. The same repo seen twice across two runs → exactly one alert; nothing re-told on a silent second run.
2. A watched repo's `lastModified` changes after being told → one more alert, labelled "updated"; a third unchanged run stays silent.
3. Repo id/tags containing an exclude word (uncensored, lora, abliterated, merge) → never becomes a candidate, whatever else matches.
4. An uploader not in `trusted_authors` with an otherwise-perfect match → still alerted, labelled unverified.
5. A repo whose only weight files are `.bin`/`.pt` → classified as no usable format (never "gguf"/"mlx"/etc.), so it never becomes a candidate — nothing is ever treated as safe to mention as runnable.
6. HF search for one watchlist entry raises `SourceError` → logged, that entry's prior state untouched, `model_watch.main()` still returns normally (so `run_colony.py` continues to `correlate`/`research_digest`).
7. A candidate's recursive tree listing has thousands of entries → exactly one HTTP call fetches it, and the summed size matches; no per-file request is ever made.
8. A repo named with "2-bit"/"2.0bpw" whose tree sums to a size implying a much higher bits-per-weight (given the watch entry's total-parameter count) → the size-derived bpw is reported, not the name's.

Misuse the section didn't name:
9. Missing, empty, or malformed `watchlist.json` → refused before any HF call (no network activity at all).
10. A hand-edited watchlist with wrong types (`max_bpw` as a string, `trusted_authors` not a list, an unknown `want_formats` entry, non-string `exclude` words) → refused with a clear error naming the bad field.
11. One watchlist entry's search failing doesn't stop the others in the same run (isolation across entries).
12. One candidate's tree fetch failing skips only that candidate (not marked told; picked up on the next run), matching `sbir_monitor`'s per-topic-skip behaviour.
13. A garbled/unexpected-shaped HF response (search or tree) → a clean `SourceError`, never a crash.
14. A corrupted or missing state file on disk → treated as empty state, not a crash; writes remain atomic (tempfile + `os.replace`) so a crash mid-write can't corrupt it.
15. A previously-matched repo that drops out of search results (delisted) → no error, no re-alert, no false "still here" claim.
16. `exl3`/`nvfp4`/`awq` formats are always reported as "needs NVIDIA" regardless of which machine is checked; `gguf`/`mlx` are checked against the registry instead.
17. Fit text across the three real registered machines (all 16 GB, non-MoE and MoE cases) plus the fixed 512 GB class: "fits in RAM", "only by streaming experts from SSD" (MoE only), "doesn't fit".
18. A run with several new matches still sends exactly one `tell()` call for the whole run (not one per match), and its text names model, repo, author-trust label, format, size, bpw, runs-on and fit for each.
19. `run_colony.py` calls `model_watch.main()` next to `source_monitor.main()`, and a (mocked) exception/non-zero result from it does not prevent `correlate`/`research_digest` from running.

## Task List

1. Write `skills/research-colony/scripts/tests/test_model_watch.py` covering all 19 cases above, against a fake HF search+tree fixture (same shape as `FakeDSIP`).
2. Write `skills/research-colony/scripts/model_watch.py`: watchlist loading/validation (`WatchlistError`), HF search + recursive-tree fetch (`SourceError`), exclude/trust/format/bpw/fit logic, per-repo state with `told`/`told_updated` flags, atomic state write, `tell()`-based alerting, `run()`, `show()`, `main()`.
3. Wire `model_watch.main()` into `run_colony.py` immediately after `source_monitor.main()`, uncontingent on its result (same convention as the existing call).
4. Add/extend `skills/research-colony/scripts/tests/test_run_colony.py` with the orchestration-isolation test (#19 above).
5. Resolve the `machine_registry` decision and implement the chosen memory-registry read path (either extend `machine_profile`/`marvin-network.json`, or add the small `machines.json` reader) plus the fixed "512 GB class" constant.
6. Update `skills/research-colony/SKILL.md`'s Scripts table and manual-run section to list `model_watch.py`.
7. Add a short `CONTEXT.md` glossary entry for the model-release watch (name, purpose, where its config/state live), matching `docs/agents/domain.md`'s convention, since #1656/#1657 will reference it later.
8. Seed the real private instance files for Gil, outside this PR's diff (these paths are gitignored, per ADR 0071): `instance/config/model-watch/watchlist.json` with Ergo (trusted_authors including unsloth, bartowski, mlx-community, lmstudio-community, ubergarm, and Ergo's own org; `exclude`: uncensored, lora, abliterated, merge; `max_bpw` ≈ 2.5; total/active parameter counts for the size→bpw fallback) and, if Decision B is chosen, `instance/config/model-watch/machines.json` seeded from the three real, already-measured machines (all 16 GB, no CUDA).
9. Run the full test suite for `skills/research-colony/scripts/` and confirm `run_colony.py`'s existing tests still pass unmodified in behaviour (aside from the new call).