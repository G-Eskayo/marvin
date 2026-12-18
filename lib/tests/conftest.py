"""Suite-wide isolation for state files that production code writes under ~/.claude.

Any test that reaches run_ticket.run()/ticket_pipeline.main() would otherwise append
to the REAL pipeline-failures.jsonl and could trip the live circuit breaker (the same
pollution pattern hit repeatedly on 2026-10-01 with ticket stage files). Redirect by
default so a new call to a side-effecting module can never touch real state.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import readable_guard  # noqa: E402

# Tests that read the portfolio repo are left out where that repo can't be read from this process
# (and, always, inside the merge gate, MARVIN_MERGE_GATE=1: a PR must not be judged on another repo's data).
# On the mac-mini a launchd job opening files in iCloud-managed ~/Documents blocks forever, which hung
# the merge gate and the pipeline at collection, 2026-10-06). Checked once, in a child process.
_portfolio_blocked = None
_not_collected: list[str] = []


def pytest_ignore_collect(collection_path, config):
    global _portfolio_blocked
    if collection_path.suffix != ".py" or not collection_path.name.startswith("test_"):
        return None
    if _portfolio_blocked is None:
        _portfolio_blocked = readable_guard.exclude_portfolio_tests()
    if not _portfolio_blocked:
        return None
    try:
        source = collection_path.read_text(encoding="utf-8")
    except OSError:
        return None
    if readable_guard.reads_portfolio_repo(source):
        _not_collected.append(collection_path.name)
        return True
    return None


_GH_BLOCK_DIR: Path | None = None


def _gh_block_dir(tmp_path_factory) -> Path:
    """A `gh` that never reaches GitHub, first on every test's PATH. The merge gate's main-health check re-runs
    this suite each time main moves; tests that reached the real gh spent ~1,300 GitHub calls an hour on the
    mini (2026-10-08, found via the gh gate's log). It fails like an offline gh and records which test asked."""
    global _GH_BLOCK_DIR
    if _GH_BLOCK_DIR is None:
        d = tmp_path_factory.mktemp("no-github")
        fake = d / "gh"
        fake.write_text('#!/bin/sh\nprintf "%s|%s %s\\n" "$PYTEST_CURRENT_TEST" "$1" "$2" >> "$(dirname "$0")/calls.log"\n'
                        'echo "gh is blocked in tests (lib/tests/conftest.py): inject a fake" >&2\nexit 1\n')
        fake.chmod(0o755)
        _GH_BLOCK_DIR = d
    return _GH_BLOCK_DIR


@pytest.fixture(autouse=True)
def _no_real_github(tmp_path_factory, monkeypatch):
    import os
    d = _gh_block_dir(tmp_path_factory)
    monkeypatch.setenv("PATH", f"{d}:{os.environ.get('PATH', '')}")
    monkeypatch.delenv("GH_TOKEN", raising=False)


@pytest.fixture(autouse=True)
def _no_real_disk_housekeeping(request, monkeypatch):
    # cleanup_sweep.run_daily_sweep runs the real disk ledger and trim (dry_run=False) on whatever machine runs
    # the tests; a test must never trim the real machine's caches. (disk_ledger/disk_trim's own tests test them.)
    if request.module.__name__.rsplit(".", 1)[-1] in ("test_disk_ledger", "test_disk_trim"):
        return
    import disk_ledger
    import disk_trim
    monkeypatch.setattr(disk_ledger, "run_daily_ledger", lambda *a, **k: None)
    monkeypatch.setattr(disk_trim, "trim_with_logging", lambda *a, **k: {})


@pytest.fixture(autouse=True)
def _no_real_cold_drive(monkeypatch):
    # The instance's config/cold-drive.json names the real external drive (marvin#1420): with it, the health sweep and
    # the disk ledger would run diskutil and write a probe file on whatever Mac runs the tests. Tests pass their own
    # config and diskutil stand-in.
    import cold_drive
    monkeypatch.setattr(cold_drive, "load_config", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _no_du_on_the_real_home(tmp_path_factory, monkeypatch):
    # The hang behind the merge gate's 20-minute cuts (pipeline review 2026-10-21, F3): a test reached the real
    # disk_ledger.du on ~/Documents, which blocks forever under launchd (iCloud/TCC). du runs only on temp folders in
    # tests; anything else fails at once, naming the path. Tests that inject their own du are unaffected.
    import disk_ledger
    import real_home_guard
    real_du = disk_ledger._default_du_kb

    def du_temp_only(path):
        if not real_home_guard.outside_real_home(path):
            raise AssertionError(f"tests must not run du on the real home ({path}): pass du= or patch _default_du_kb")
        return real_du(path)
    monkeypatch.setattr(disk_ledger, "_default_du_kb", du_temp_only)
    # ticket 1574: the joint walk (du_many) too, and never the machine-wide folders it adds (/Applications, ...):
    # a test that reaches the daily run without its own stub fails at once instead of walking the real disk.
    real_many = disk_ledger.du_many
    system = [str(p) for p in disk_ledger.SYSTEM_PATHS.values()] + [str(disk_ledger.TEMP_ROOT)]

    base = str(tmp_path_factory.getbasetemp().resolve())

    def du_many_temp_only(paths):
        for p in paths:
            # A test's own tmp_path lives under /private/var/folders too: exempt this run's base temp, whatever its
            # name (the merge gate passes --basetemp, so it isn't always pytest's default pytest-of-<user>).
            under_system = any(str(p) == r or str(p).startswith(r + "/") for r in system) \
                and not (str(p) == base or str(p).startswith(base + "/"))
            if under_system or not real_home_guard.outside_real_home(p):
                raise AssertionError(f"tests must not run du on {p}: pass du= / du_batch= or patch du_many")
        return real_many(paths)
    monkeypatch.setattr(disk_ledger, "du_many", du_many_temp_only)


def pytest_terminal_summary(terminalreporter):
    if _GH_BLOCK_DIR is not None and (_GH_BLOCK_DIR / "calls.log").exists():
        calls = [l.split("|")[0].split(" ")[0] for l in (_GH_BLOCK_DIR / "calls.log").read_text().splitlines()]
        tests = sorted(set(calls))
        terminalreporter.write_line(f"{len(calls)} blocked gh call(s) from {len(tests)} test(s); give them a fake gh: "
                                    + ", ".join(t.split("::")[-1] for t in tests[:8]), yellow=True)
    if _not_collected:
        terminalreporter.write_line(
            f"portfolio repo is on this machine but not readable from this process: {len(_not_collected)} test "
            f"file(s) not collected ({', '.join(sorted(_not_collected))})", yellow=True)


@pytest.fixture(autouse=True)
def _isolate_failure_breaker_log(tmp_path_factory, monkeypatch):
    import failure_breaker
    monkeypatch.setattr(failure_breaker, "LOG_PATH", tmp_path_factory.mktemp("breaker") / "pipeline-failures.jsonl")


@pytest.fixture(autouse=True)
def _real_checkout_never_judged(request, monkeypatch):
    # marvin#458: the pipeline and Health read how current ~/.agents is. A test must never judge the real checkout
    # (it would pass or fail with the machine's sync state); test_code_stale_guard builds its own repos in a temp HOME.
    if request.module.__name__.rsplit(".", 1)[-1] == "test_code_stale_guard":
        return
    import failure_breaker
    monkeypatch.setattr(failure_breaker, "code_freshness", lambda *a, **k: {
        "state": "current", "detail": "test default", "behind": 0, "oldest_hours": None})


@pytest.fixture(autouse=True)
def _isolate_board_registry(tmp_path_factory, monkeypatch):
    # _claim() registers a dashboard board; tests must never write the real, synced registry.
    import board_registry
    monkeypatch.setattr(board_registry, "REGISTRY_PATH", tmp_path_factory.mktemp("boards") / "registry.json")
    import ticket_pipeline
    monkeypatch.setattr(ticket_pipeline, "_discover_boards", lambda: [])  # no real gh calls from tests
    monkeypatch.setattr(ticket_pipeline, "_refresh_catalog", lambda: None)
    monkeypatch.setattr(ticket_pipeline, "_local_busy", lambda: False)  # the real machine may be mid-ticket
    # the real machine may be mid-scan: its lock made main() skip in tests and main-health go red (2026-11-03)
    monkeypatch.setattr(ticket_pipeline, "SCAN_LOCK_PATH", tmp_path_factory.mktemp("scan") / "scan.lock")
    monkeypatch.setattr(ticket_pipeline, "_run_ticket_agents", lambda step, summary: None)  # no real gh calls


@pytest.fixture(autouse=True)
def _isolate_job_events(tmp_path_factory, monkeypatch):
    # Instrumented jobs write a run log; tests must never write the real ~/.claude/logs/jobs.
    import job_events
    monkeypatch.setattr(job_events, "JOBS_DIR", tmp_path_factory.mktemp("jobs"))


@pytest.fixture(autouse=True)
def _isolate_hold_info_cache(tmp_path_factory, monkeypatch):
    # rework_status persists hold lookups between runs; tests must never write the real var/ cache.
    import rework_status
    monkeypatch.setattr(rework_status, "_HOLD_INFO_CACHE_PATH", tmp_path_factory.mktemp("holdinfo") / "hold-info.json")


@pytest.fixture(autouse=True)
def _isolate_launch_log(tmp_path_factory, monkeypatch):
    # Every launched run is recorded for Metrics and Health; tests must never write the real launch log.
    import marvin_launcher
    monkeypatch.setattr(marvin_launcher, "LAUNCH_LOG", tmp_path_factory.mktemp("launches") / "launches.jsonl")


@pytest.fixture(autouse=True)
def _isolate_fit_check(monkeypatch):
    # Raising a PR posts a north-star fit check (gh); tests opt in by passing fit_check explicitly.
    import mr_raiser
    monkeypatch.setattr(mr_raiser, "_default_fit_check", lambda *a: None)


@pytest.fixture(autouse=True)
def _isolate_outcome_check(monkeypatch):
    # The daily sweep measures purpose metrics and comments on tickets; never from a test.
    import cleanup_sweep
    monkeypatch.setattr(cleanup_sweep, "_default_outcome_check", lambda: None)
    # ...and compresses the real ~/.claude/projects transcripts; never from a test.
    monkeypatch.setattr(cleanup_sweep, "_default_compress_transcripts", lambda: None)


@pytest.fixture(autouse=True)
def _isolate_sweep_home(tmp_path_factory, monkeypatch):
    # #629: the sweep backs up and removes worktrees under ~/.agents-pipeline-worktrees and every
    # ~/Developer/*/.claude/worktrees, and deletes old aerial videos under ~/Library. Never the real ones.
    import cleanup_sweep
    fake = tmp_path_factory.mktemp("sweep-home")
    monkeypatch.setattr(cleanup_sweep, "HOME", fake)
    monkeypatch.setattr(cleanup_sweep, "WORKTREES_ROOT", fake / ".agents-pipeline-worktrees")
    # #866: the sweep deletes old pytest basetemps under $TMPDIR; a test's sweep only ever sees a temp root of its own
    # (the suite itself writes its basetemps in the real $TMPDIR, which must never be trimmed from inside a test).
    tmp_root = fake / "tmpdir"
    tmp_root.mkdir()
    monkeypatch.setattr(cleanup_sweep, "TMP_ROOTS", [tmp_root])


@pytest.fixture(autouse=True)
def _no_real_gh_token(tmp_path_factory, monkeypatch):
    # #866: gh_env reads ~/.claude/.gh-token; a test must never pick up (or depend on) this machine's real token.
    import gh_env
    monkeypatch.setattr(gh_env, "TOKEN_FILE", tmp_path_factory.mktemp("gh-token") / ".gh-token")


@pytest.fixture(autouse=True)
def _isolate_session_work_state(tmp_path_factory, monkeypatch):
    # code_sync now reads session_work's live-session list; a test must never touch the real
    # ~/.claude/logs/sessions-active.json (a real live session on this machine could change outcomes).
    import session_work
    monkeypatch.setattr(session_work, "STATE_PATH", tmp_path_factory.mktemp("sessions") / "sessions-active.json")


@pytest.fixture(autouse=True)
def _isolate_project_profiles(tmp_path_factory, monkeypatch):
    # A real config/projects/*.json with dispatch "on" must never change what a test dispatches.
    import project_profile
    monkeypatch.setattr(project_profile, "PROFILES_DIR", tmp_path_factory.mktemp("profiles"))


@pytest.fixture(autouse=True)
def _isolate_ticket_stages_everywhere(tmp_path_factory, monkeypatch):
    # Tests use realistic ticket references (#9, #17...); recorded for real they pollute the account's actual
    # ticket-stages folder and show up as fake history on the dashboard (found 2026-10-05).
    import ticket_stages
    monkeypatch.setattr(ticket_stages, "STAGES_DIR", tmp_path_factory.mktemp("stages"))


@pytest.fixture(autouse=True)
def _no_real_auto_merge_shadow(monkeypatch):
    # The shadow step reads real PRs and writes the real shadow state; tests opt in by replacing it.
    import ticket_pipeline
    monkeypatch.setattr(ticket_pipeline, "_auto_merge_shadow", lambda step: None)
    monkeypatch.setattr(ticket_pipeline, "_auto_merge_execute", lambda step: None)   # #343: never the real queue


@pytest.fixture(autouse=True)
def _no_real_code_review(monkeypatch):
    # The build loop's code review calls a judge model; tests opt in by passing reviewer= or patching this.
    import sandbox_orchestration
    monkeypatch.setattr(sandbox_orchestration, "_default_reviewer",
                        lambda worktree, base: {"clean": True, "findings": [], "notes": []})


@pytest.fixture(autouse=True)
def _no_real_conflict_repair(monkeypatch):
    # The scan's conflict repair rebases, tests and force-pushes real branches; tests opt in by replacing it.
    import ticket_pipeline
    monkeypatch.setattr(ticket_pipeline, "_try_conflict_repair", lambda repo, pr: {"outcome": "rebuild", "files": [], "cost_usd": 0.0})
    monkeypatch.setattr(ticket_pipeline, "_flagged_before", lambda url, sha: False)
    monkeypatch.setattr(ticket_pipeline, "_mark_flagged", lambda url, sha: None)


@pytest.fixture(autouse=True)
def _isolate_ticket_evidence(monkeypatch):
    # The pre-dispatch "does work already exist" guard shells out to gh/git; tests opt in explicitly.
    import ticket_pipeline
    monkeypatch.setattr(ticket_pipeline, "_evidence_facts", lambda repo: None)
    monkeypatch.setattr(ticket_pipeline, "_requeue_all", lambda repos: [])
    monkeypatch.setattr(ticket_pipeline, "_background_checks", lambda: None)  # no background test runs from tests  # no real gh calls from the scan
    monkeypatch.setattr(ticket_pipeline, "_retry_not_before", lambda repo, ticket, now=None: None)  # reads comments (gh)


@pytest.fixture(autouse=True)
def _no_real_needs_you_notifications(request, monkeypatch):
    # A parked ticket notifies Gil (desktop banner + a phone push through a model call); never from a test.
    if request.module.__name__.rsplit(".", 1)[-1] == "test_mr_notification":
        return
    import mr_notification
    monkeypatch.setattr(mr_notification, "notify_needs_you", lambda *a, **k: {})


def pytest_configure(config):
    config.addinivalue_line("markers", "real_preflight: run sandbox_orchestration's real worktree preflight (git), not the stub")


@pytest.fixture(autouse=True)
def _no_real_github(tmp_path_factory, monkeypatch):
    # Tests must never reach real GitHub: a suite run was editing a real ticket's labels (marvin#20) and spending the
    # account's API budget (found 2026-10-08). A `gh` that refuses everything comes first on PATH; tests that need gh
    # behaviour mock it.
    import os
    bin_dir = tmp_path_factory.mktemp("no-gh")
    fake = bin_dir / "gh"
    fake.write_text("#!/bin/sh\necho 'gh is disabled in tests' >&2\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")


@pytest.fixture(autouse=True)
def _isolate_seal_beta(tmp_path_factory, monkeypatch):
    # The Seal Speak beta ingest reads ~/Library/Messages and writes testers' private reports; no test may touch either.
    import seal_beta_ingest
    monkeypatch.setattr(seal_beta_ingest, "ATTACHMENTS_DIR", tmp_path_factory.mktemp("seal-attachments"))
    monkeypatch.setattr(seal_beta_ingest, "STORE_DIR", tmp_path_factory.mktemp("seal-beta"))


@pytest.fixture(autouse=True)
def _isolate_error_log(tmp_path_factory, monkeypatch):
    # marvin#422: every failure path now records to errors.jsonl; no test may write the real ~/.claude/logs one.
    import error_log
    monkeypatch.setattr(error_log, "PATH", tmp_path_factory.mktemp("errors") / "errors.jsonl")


@pytest.fixture(autouse=True)
def _isolate_github_usage(tmp_path_factory, monkeypatch):
    # github_usage keeps an hourly cache beside the gate's logs; no test may write the real ~/.claude/logs.
    import github_usage
    d = tmp_path_factory.mktemp("gh-usage")
    monkeypatch.setattr(github_usage, "CALLS_PATH", d / "gh-calls.jsonl")
    monkeypatch.setattr(github_usage, "BUDGET_PATH", d / "gh-budget.jsonl")
    monkeypatch.setattr(github_usage, "HOURLY_PATH", d / "gh-usage-hourly.json")


@pytest.fixture(autouse=True)
def _isolate_gh_etag_cache(tmp_path_factory, monkeypatch):
    # marvin#1501: issue-list pages are saved with their ETags; each test gets its own empty cache, never the real one
    # and never a page another test saved.
    import gh_etag_cache
    monkeypatch.setattr(gh_etag_cache, "CACHE_DIR", tmp_path_factory.mktemp("gh-etag"))


@pytest.fixture(autouse=True)
def _isolate_node_modules_cache(tmp_path_factory, monkeypatch):
    # #687: worktree creation and the install sites seed node_modules from ~/.cache/marvin/node_modules. Never the real
    # cache from a test (and never a real `node --version` per call).
    import node_modules_seed
    monkeypatch.setattr(node_modules_seed, "CACHE_ROOT", tmp_path_factory.mktemp("node-modules-cache"))
    monkeypatch.setattr(node_modules_seed, "_runtime", lambda: "node-test")


@pytest.fixture(autouse=True)
def _isolate_session_report(tmp_path_factory, monkeypatch):
    # marvin#1675: session_start_report.main() always saves the full report. Three tests called it without moving
    # FULL_REPORT, so every suite run overwrote the real ~/.agents/var/session-start-report.md the hook points Gil to.
    # The env var also covers a test that reloads the module (a reload resets FULL_REPORT from it).
    import session_start_report
    path = tmp_path_factory.mktemp("session-report") / "session-start-report.md"
    monkeypatch.setenv("MARVIN_SESSION_REPORT", str(path))
    monkeypatch.setattr(session_start_report, "FULL_REPORT", path)


@pytest.fixture(autouse=True)
def _isolate_history_store(tmp_path_factory, monkeypatch):
    # #621: a no-argument history_store.connect() opens (and on first use migrates into) this Mac's real
    # ~/.agents/var/marvin.db from ~/.claude/history.db. A test must never open, create or migrate either.
    import history_store
    d = tmp_path_factory.mktemp("history-store")
    monkeypatch.setattr(history_store, "DB_PATH", d / "var" / "marvin.db")
    monkeypatch.setattr(history_store, "OLD_DB_PATH", d / "claude" / "history.db")


@pytest.fixture(autouse=True)
def _isolate_disk_triggers(tmp_path_factory, monkeypatch):
    # marvin#765: the trigger log and the download cache are real files under ~/.claude and ~/.cache; never from a test.
    import disk_triggers
    import download_cache
    d = tmp_path_factory.mktemp("disk-triggers")
    monkeypatch.setattr(disk_triggers, "LOG_PATH", d / "disk-triggers.jsonl")
    monkeypatch.setattr(download_cache, "CACHE_DIR", d / "marvin-downloads")


@pytest.fixture(autouse=True)
def _no_real_snapshots_or_attempts(request, monkeypatch):
    # marvin#1520: reclaim() deletes Time Machine snapshots and empty pipeline worktrees; no test may reach the
    # machine's real ones (preflight, helper_tab and health first aid all call it). Tests of those two parts mark
    # themselves real_reclaim_parts and pass fakes or temp folders in.
    if "real_reclaim_parts" in request.keywords:
        return
    import cleanup_sweep
    import disk_triggers
    monkeypatch.setattr(disk_triggers, "thin_backed_up_snapshots", lambda **k: {"freed_bytes": 0, "detail": "stubbed"})
    monkeypatch.setattr(cleanup_sweep, "remove_empty_attempts", lambda **k: {"freed_bytes": 0, "detail": "stubbed"})


@pytest.fixture(autouse=True)
def _full_node_by_default(request, monkeypatch):
    # marvin#911: the cleanup sweep and the health check skip GitHub and sync writes on a pull-only node, read from the
    # registry. The suite must give the same answers on any machine (mac-mini-2012 is the test machine, ADR 0069), so
    # every test sees a full node unless it says otherwise; test_pull_only_node tests the real lookup.
    if request.module.__name__.rsplit(".", 1)[-1] == "test_pull_only_node":
        return
    import machine_profile
    monkeypatch.setattr(machine_profile, "pull_only", lambda: False)


@pytest.fixture(autouse=True)
def _mock_disposable_basetemp(request, monkeypatch):
    # #866: disposable_basetemp() creates unique paths for test isolation, but this breaks
    # tests that check for command equality (test_build_type_measure's baseline assertions).
    # Skip mocking for basetemp-specific tests that need real behavior.
    module_name = request.module.__name__
    if any(name in module_name for name in ("test_pytest_basetemp_hygiene", "test_cleanup_sweep")):
        return

    import contextlib
    import cleanup_sweep

    @contextlib.contextmanager
    def mock_disposable():
        yield []

    monkeypatch.setattr(cleanup_sweep, "disposable_basetemp", mock_disposable)


@pytest.fixture(autouse=True)
def _no_real_alerts(tmp_path_factory, monkeypatch):
    # The one alert path (mr_notification._fire, #1123) shows a real banner, pings the real dashboard and writes the
    # real ~/.claude/logs/jobs/alerts.json. No test may do any of that: channels are inert and run logs go to tmp.
    # A test that checks a channel sets its own fake after this.
    import job_events
    import mr_notification
    monkeypatch.setattr(job_events, "JOBS_DIR", tmp_path_factory.mktemp("jobs"))
    monkeypatch.setattr(mr_notification, "desktop_notify", lambda *a, **k: None)
    monkeypatch.setattr(mr_notification, "dashboard_refresh_ping", lambda: None)
    monkeypatch.setattr(mr_notification, "phone_notify", None)


@pytest.fixture(autouse=True)
def _no_real_tmutil(monkeypatch):
    # The nightly sweep thins this Mac's local Time Machine snapshots (marvin#1439). No test may reach the real tmutil:
    # the stand-in answers every call with "no destinations", so the thin always skips. Tests inject run= instead.
    import cleanup_sweep
    monkeypatch.setattr(cleanup_sweep, "_tmutil", lambda *a: (1, "tests: no Time Machine destination\n"))


@pytest.fixture(autouse=True)
def _isolate_conflict_measure(tmp_path_factory, monkeypatch):
    # marvin#1678: the morning brief records today's open-PRs-conflicting count. No test may write the real
    # ~/.claude/logs/open-prs-conflicting.jsonl or count the real github-feed cache.
    import purpose_metrics
    d = tmp_path_factory.mktemp("conflict-measure")
    monkeypatch.setattr(purpose_metrics, "CONFLICT_LOG", d / "open-prs-conflicting.jsonl")
    monkeypatch.setattr(purpose_metrics, "FEED_PATH", d / "github-feed.json")


@pytest.fixture(scope="session", autouse=True)
def _temp_dir_leak_guard(tmp_path_factory):
    """Session-scoped guard that snapshots real $TMPDIR/CS_DARWIN_USER_TEMP_DIR top-level entries
    before the session, diffs after, excludes the session's own basetemp subtree, skips entirely
    under an xdist worker, and fails loudly naming any new folder left behind."""
    if hasattr(_temp_dir_leak_guard, "_worker_id"):
        # Under xdist: skip the guard on worker nodes
        return

    import os
    import tempfile
    from pathlib import Path

    # Snapshot real temp roots before the session
    real_roots = set()
    try:
        tmpdir = Path(tempfile.gettempdir())
        if tmpdir.exists():
            real_roots.add(tmpdir)
    except Exception:
        pass

    try:
        darwin_temp = os.confstr("CS_DARWIN_USER_TEMP_DIR")
        if darwin_temp:
            real_roots.add(Path(darwin_temp))
    except (ValueError, OSError, AttributeError):
        pass

    real_roots.add(Path("/tmp"))

    before = {}
    for root in real_roots:
        if not root.exists():
            continue
        try:
            before[str(root)] = set(e.name for e in root.iterdir())
        except OSError:
            pass

    # Get the session's basetemp to exclude it
    session_basetemp = str(tmp_path_factory.getbasetemp().resolve()).split("/")[0:7]  # Parent directories

    yield  # Run the session

    # Check for new entries after the session (excluding the session's own basetemp)
    leaked = {}
    for root, before_names in before.items():
        root_path = Path(root)
        if not root_path.exists():
            continue
        try:
            after_names = set(e.name for e in root_path.iterdir())
        except OSError:
            continue

        new_entries = after_names - before_names
        # Filter out entries that are part of this session's basetemp
        session_prefix = str(tmp_path_factory.getbasetemp().resolve()).split("/")[-2]
        new_entries = {e for e in new_entries if not str(root_path / e).startswith(str(tmp_path_factory.getbasetemp().resolve()))}

        if new_entries:
            leaked[root] = sorted(new_entries)

    if leaked:
        msg = "New temp directories left behind after test session: "
        for root, entries in leaked.items():
            msg += f"\n  {root}: {', '.join(entries)}"
        pytest.fail(msg)
