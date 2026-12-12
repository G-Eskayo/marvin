## North-star fit

**Reuses:** `lib/disk_trim.py`'s `NEVER_TRIM` / TOCTOU re-check pattern (already imported and used by `disk_reclaim.re_validate_path`) stays untouched; the only new local pattern is `sys.stdin.isatty()` before deciding whether to read from stdin, which already has one precedent in this codebase (`lib/box_runner.py:307`) — I follow that same direct check rather than inventing a shared helper, since the need is local to one function. The tier vocabulary is ADR 0065's own three names ("disposable"/"costly"/"irreplaceable"), already used in prose by `lib/graphify_freshness.py:203`'s "Disposable tier:" comment; no new vocabulary is invented. Test shape reuses `lib/tests/test_disk_trim.py`'s `fixture_tree(tmp_path)` + `monkeypatch.setattr(dt, "HOME", ...)` pattern for building a real, controlled filesystem instead of mocking detectors.

**Simplest sufficient approach:** the whole fix stays inside `lib/disk_reclaim.py` — tagging the three existing candidate categories with an ADR-0065 tier string, hardening one default closure (`delete_with_confirmation`'s fallback `confirm_fn`), and fixing the `argparse` flags so `--dry-run` has a real off-switch. No new files, no touching `disk_trim.py`/`cleanup_sweep.py`, no new abstraction layer.

**Resources:** zero new dependencies or runtime cost; this is a correctness fix to a tool that already runs. It saves the resource actually lost on 2026-11-10 — a crashed tool and an unviewable disk listing on the Mini.

**Phone-OS direction:** indirect but real — a disk-hygiene tool that can run unattended over ssh/launchd/headless (not just interactively) is exactly the "proactive, reliable, works offline" shape north star 2 asks for; it also keeps the Mini's own headroom legible, supporting north star 5.

**More capable, not more passive:** yes — `--dry-run` becomes a trustworthy, scriptable listing Gil (or automation) can run anywhere without risking a hang, and the live-delete gating/judgment from ADR 0065 is unchanged — the tool still refuses to decide anything new on his behalf, it just stops crashing and starts saying what it would do.

I checked the ticket's stated purpose against the code: the real root cause is that `enumerate_candidates`/`delete_with_confirmation` were already being called during what the user runs as "a dry run" — `--dry-run` never actually gated the delete path *or* the prompt, it only skipped the final `unlink`/`rmtree`. That's the bug; the ticket's framing is correct and the fix target is exactly `lib/disk_reclaim.py`'s `__main__` block, `delete_with_confirmation`, and `enumerate_candidates`.

## Decisions

None needed. Tier mapping is fixed by ADR 0065's own examples (Ollama models and simulator runtimes are explicitly "costly"; a byte-identical duplicate file has nothing to lose, so "disposable"), and the flag fix is a direct, unambiguous correction of the bug the ticket itself names ("`--dry-run` ... no way to turn it off except `--confirm`").

## Tests (written first)

In `lib/tests/test_disk_reclaim.py`, using real files/dirs under `tmp_path` + `monkeypatch.setattr(dr, "HOME", ...)` (not mocked detectors):

1. **`--dry-run` never calls `input()`** — monkeypatch `builtins.input` to raise if called; run the dry-run path with a mix of all three real candidate types present; assert it still completes and exits 0.
2. **`--dry-run` prints every candidate with size and ADR-0065 tier** — assert output contains `disposable` for a duplicate-installer fixture and `costly` for an unused-Ollama-model fixture and an unavailable-simulator fixture.
3. **Stdin closed, no terminal → no crash** (ticket's explicit repro and required test) — `subprocess.run([..., "lib/disk_reclaim.py"], stdin=subprocess.DEVNULL, ...)` with no flags (default dry-run): exit code 0, no traceback/`EOFError` in stderr.
4. **Live run, no TTY, no `--confirm` → refuses and says so, never crashes** — same subprocess pattern with `--no-dry-run`, stdin closed: exit without traceback, stderr/stdout names the refusal, and the real candidate file on disk is untouched.
5. **`delete_with_confirmation` default `confirm_fn` refuses instead of blocking when `sys.stdin.isatty()` is False** — unit-level, calling the function directly with `confirm_fn=None`, asserting no `EOFError` and the file survives.
6. **`delete_with_confirmation` still prompts and deletes when a TTY is present** — monkeypatch `isatty` True and `input` to return `"y"`; real file actually removed with `dry_run=False`.
7. **Flags mean what the docstring says** — parsing `[]` → `dry_run is True`; parsing `["--no-dry-run"]` → `dry_run is False`; parsing `["--confirm"]` alone → `dry_run` still `True` (confirm never silently triggers a live run).
8. **Zero candidates** — empty fixture dirs: dry run prints "Would reclaim 0 MiB from 0 item(s)" and exits 0.
9. **A candidate disappears between listing and delete (TOCTOU)** — enumerate a real file, delete it out from under before calling `delete_with_confirmation` with an auto-confirm `confirm_fn`; assert `False` returned, no exception.
10. **Wrong permissions during delete** — real file under a directory `chmod`'d to block unlink; assert `delete_with_confirmation` returns `False`, not an unhandled `PermissionError` (restore permissions in teardown).
11. **Malformed/missing-field candidate prints without crashing** — a candidate dict shaped like the simulator type (no `path` key) goes through the listing formatter without `KeyError`.
12. **Dry run touches nothing, including the log** — assert `mr-pipeline-sweep.md` is not created/modified and no filesystem candidate is removed after a dry run (covers "a person's mistake" of running dry-run expecting safety).

## Task List

1. Add an ADR-0065 tier tag (`"disposable"` / `"costly"`) to each candidate in `enumerate_candidates` — duplicate-installer → disposable; unused-model and unavailable-simulator → costly (no category currently produces "irreplaceable", which is correct per ADR 0065).
2. Add a small formatter (e.g. `_format_candidate`) that renders type, label (from `path.name`, or `name`/`uuid` for simulators), size in MB, tier, and reason — tolerant of candidates missing a `path` key.
3. Add a `_list_candidates(candidates)` helper that prints each formatted line plus the existing `"Would reclaim ... MiB from ... item(s)"` summary; reuse it for both the `--dry-run` path and the no-TTY/no-`--confirm` safety-refusal path.
4. Harden `delete_with_confirmation`'s default `confirm_fn`: when none is passed, check `sys.stdin.isatty()` first — if not a TTY, default to refusing instead of calling `input()`; only build the real `input()`-based prompt when a TTY is present.
5. Replace the `--dry-run` `store_true`/`default=True` flag with `argparse.BooleanOptionalAction` (`--dry-run` / `--no-dry-run`, default `True`); keep `--confirm` as the separate "skip the per-item prompt" flag; update the module docstring to state the real semantics of both flags.
6. Extract the current inline `argparse.ArgumentParser` setup into a `_build_parser()` function so tests can parse argv directly without running the whole CLI block.
7. Rewrite the `__main__` block: dry-run → `_list_candidates` + `sys.exit(0)`, never touching `delete_with_confirmation`; live run with no TTY and no `--confirm` → print refusal, `_list_candidates`, exit without entering the delete loop; otherwise → existing per-candidate delete loop, unchanged.
8. Write `lib/tests/test_disk_reclaim.py` with the 12 tests above, before making the implementation changes in steps 1–7 (verify each test fails against current `main`/`origin/main` behavior, then passes after the fix).
9. Run `lib/tests/test_disk_reclaim.py` plus `lib/tests/test_disk_trim.py` and any other test importing `disk_reclaim`/`disk_trim`/`cleanup_sweep` to confirm no regression.