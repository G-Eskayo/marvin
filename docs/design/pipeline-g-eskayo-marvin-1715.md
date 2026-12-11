Clean — no leftover artifacts in the working tree. I have everything needed. Here's the plan.

## North-star fit

**Reuses** (no new test infra invented):
- `lib/tests/test_required_checks.py:76` `_jobs(ROOT)` — reads `.github/workflows/ci.yml`'s parsed YAML, to pull the real "Tools the tests declare" step's `run:` text (don't reimplement the step, execute the real text).
- `lib/tests/test_required_checks.py:120-122` `_run()`'s `subprocess.run([...], cwd=..., env={**os.environ, ...}, timeout=...)` shape — the pattern for executing shell text under a controlled `PATH`/env (new helper, same shape, since `_run` itself calls `run-check.sh` with args, not raw script text).
- `lib/tests/conftest.py:46-58` `_gh_block_dir` — the fake-executable-first-on-`PATH` pattern (`tmp_path_factory.mktemp`, write a `#!/bin/sh` script, `chmod(0o755)`, prepend to `PATH`) — reused to stub `apt-get`/`sudo`/`sleep`.
- `docs/adr/0012-semantic-scholar-rate-limit-handling.md` — the existing exponential-backoff schedule (1s/2s/4s/8s, 4 attempts) for a flaky external dependency; reused verbatim rather than inventing a new schedule.
- `CONTEXT.md:1649` `GATE_INFRA` — the established principle that a transient external failure is retried/re-approved, not read as a code regression. Same principle, applied to the one step that flaked.

**Verified, not guessed.** I independently re-derived this (an earlier interrupted attempt at this same ticket left a dangling WIP commit, `ce0940d4`, orphaned from the current branch, reaching the same diagnosis — I confirmed it myself from the raw evidence before relying on it):
- `git diff 72b5a487 94a1ee74 -- .github/workflows/ci.yml` is empty — no merge touched CI between the last green push and the red one.
- The failing run (`48626391794`) died in the "Tools the tests declare" step before `run-check.sh python`/pytest ever started: `sudo apt-get update -qq && sudo apt-get install -y -qq ripgrep zsh` → `E: Unable to locate package ripgrep` / `E: Package 'zsh' has no installation candidate`, exit 100.
- The immediately preceding push (`48621448732`, commit `72b5a487`, ~21h earlier/~13 min before the red run) ran the **identical command on the identical runner image** (`Image: ubuntu-26.04`, `Version: 20261207.23.1`) and both packages installed cleanly (`Setting up zsh-common ...`, `Setting up ripgrep (15.1.0-1ubuntu1) ...`).
- Conclusion: there is no breaking merge. Step 2 of the ticket ("find the breaking merge") doesn't apply, and I'm saying so rather than inventing one. Step 3's revert clause is moot.

**Simplest sufficient:** a bounded, backed-off retry wrapped around only the `apt-get update && apt-get install` line in the "Tools the tests declare" step — nothing else in that step (the gitleaks curl/checksum/tar lines) changes, since they never ran and aren't implicated. No shared `.github/retry.sh`: composability says don't abstract for a second call site that hasn't failed; if the gitleaks curl or the secret-scan job's own install ever flakes, that's its own ticket.

**Tokens/resources:** a 4-attempt retry with short exponential backoff (ADR 0012's own schedule) costs nothing on the common path (first attempt succeeds, loop exits at once) and at most ~15s on the rare flake — far cheaper than main staying red, which refuses every PR with `MAIN_RED` until this closes.

**More capable, not more passive:** removes a recurring manual "re-run CI by hand" step without hiding a real failure — the loop still fails loud (non-zero exit, after the bounded attempts) if `apt-get` is broken for a genuine reason, so an actual regression (e.g., a real package rename) still turns main red and still gets investigated, not silently retried forever.

**Machine:** GitHub-hosted `ubuntu-latest` runner, unchanged — existing CI job, no new infra, no local-machine work.

## Tests (write first)

All added to `lib/tests/test_required_checks.py`, near `test_ci_sets_the_runner_up_as_a_clean_marvin_machine_before_the_python_checks` (`:227`), using `_jobs(ROOT)` to pull the real step's `run:` text and a new small `_run_step_text()` helper (same `subprocess.run` shape as `_run`, `:120`) to execute that exact text under a stubbed `PATH` — so an edit to the real step is what's exercised, not a reimplementation:

1. **Happy path has zero overhead** — fake `apt-get` succeeds on the first call (stub from `conftest.py`'s `_gh_block_dir` pattern, `:46-58`). Assert exit 0, `apt-get install` invoked exactly once, `sleep` never invoked. Catches a retry that always sleeps even when nothing is wrong.
2. **Transient failure recovers** — fake `apt-get install` fails on its first 1–2 invocations (tracked via a `tmp_path`-scoped counter file) and succeeds after. Assert exit 0 and the expected call count — proves the retry recovers from exactly the flake seen in run `48626391794`.
3. **Persistent failure still turns main red, loudly** — same stub, `apt-get install` always fails. Assert the step exits non-zero, `apt-get` was called no more than the bounded max (not an infinite loop), and the failure is not swallowed — no widened tolerance, no silent skip, no `|| true` anywhere in the edited block (the ticket's own "don't just hide the failure" check).
4. **Exit-code-only, not output-parsing** — fake `apt-get` exits 0 while printing nothing one run, and prints noisy unrelated text while exiting non-zero another. Confirms the retry depends only on exit code, so it can't be fooled by a tool that logs loudly but exits wrong, or stays silent but exits right (misuse: output format drift).
5. **Permission/misuse edge** — fake `sudo` exits 1 immediately (simulates a permissions misconfiguration rather than a package-not-found flake). Assert this is treated identically to any other failure: bounded retries, then a loud non-zero exit — the retry can't tell flakes from permission errors, and shouldn't need to.
6. **Repeats and concurrency** — two tests run the extracted step text concurrently (this suite already runs under `pytest-xdist`, per `test_ci_runs_the_python_suite_in_parallel_without_leaking_it_into_nested_pytest_runs`, `:216`) against their own `tmp_path`-scoped counter files, not a shared path, so a sibling worker's attempt count can't corrupt another's assertion.
7. **Drift guard** — assert the step's `run:` text still contains the gitleaks curl, the `sha256sum -c` checksum-pin line, and `tar -xzf gl.tgz -C /usr/local/bin gitleaks && rm gl.tgz` unchanged, and contains a literal bounded-attempt construct (e.g. a loop with a fixed upper bound). A future edit that strips the retry back to a bare `apt-get install`, or that disturbs the checksum pin while touching the same block, fails this test — "verify fails when code changes without a test changing."

No existing test in the file is touched, skipped, or weakened.

## Decisions

None. Retry count and backoff schedule are not left to guesswork — they're taken directly from `docs/adr/0012-semantic-scholar-rate-limit-handling.md`'s existing 1s/2s/4s/8s (4-attempt) schedule rather than invented fresh. This is a small, reversible implementation detail with no real tradeoff worth putting in front of Gil.

## Task List

1. Add the stub-`PATH` fixtures and the 7 test cases above to `lib/tests/test_required_checks.py` (red first — they exercise retry behavior that doesn't exist yet in `ci.yml`).
2. Edit `.github/workflows/ci.yml`'s `python-tests` job, "Tools the tests declare" step (`:65-70`): wrap `sudo apt-get update -qq && sudo apt-get install -y -qq ripgrep zsh` in a bounded retry loop (4 attempts, 1s/2s/4s/8s backoff, ADR 0012's schedule), leaving the gitleaks curl/checksum/extract lines unchanged.
3. Run `~/.agents/venv/bin/python -m pytest lib/tests/test_required_checks.py -v` and confirm all pass, including every pre-existing test in the file.
4. Run the full Python suite (`run-check.sh python` or equivalent) to confirm nothing else regressed.
5. Confirm the working tree carries only this fix (already verified clean of any leftover artifacts from the earlier interrupted attempts at this ticket).
6. Open the PR naming this ticket ("Closes #1715"), stating plainly that no merge caused the red run — verified via the empty `git diff 72b5a487 94a1ee74 -- .github/workflows/ci.yml` and the identical command/image succeeding 25 minutes earlier in run `48621448732` — and that the fix is a bounded, backed-off retry at the exact step that failed, not a revert.
7. After merge, confirm the next CI push to main is green and that `lib/main_red.py`'s green path (`lib/main_red.py:126`) closes this ticket itself.