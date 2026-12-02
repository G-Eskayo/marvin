1. Add `OPEN_ISSUES_TOLERANCE_S`, `_open_issues_cache_path(repo)`, and a per-repo lock path constant to `lib/ticket_pipeline.py`.
2. Write the tests in the list above (all should fail against current code) in a new `lib/tests/test_open_issues_cache.py`, plus the `_fetch_open`-delegation tests added to `lib/tests/test_ticket_queue.py`.
3. Add the autouse `_isolate_open_issues_cache` fixture to `lib/tests/conftest.py` (tmp path for the new cache dir), matching `_isolate_board_registry`'s pattern.
4. Implement the cache-aware `_open_issues(repo)` in `lib/ticket_pipeline.py`: local stamped read → lock → re-check → primary direct-fetch-and-cache, or standby peer-read-via-`brief_fallback.read_remote`-and-cache-or-fall-through-to-own-fetch.
5. Update `lib/ticket_queue.py:_fetch_open` to delegate to `ticket_pipeline._open_issues`, removing its own `gh issue list` subprocess call.
6. Run the full existing `test_scan_unreadable_queue.py`, `test_ticket_queue.py`, `test_rework_status.py`, `test_scanner_handover.py` suites to confirm no regression.
7. Run the full Python test suite (merge-gate parity) before raising the PR.
8. Post-merge: run the 30-minute before/after `gh-calls.jsonl` comparison on both Macs and note the before/after counts in the PR evidence.