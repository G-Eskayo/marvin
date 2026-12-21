#!/usr/bin/env python3
"""Health-monitoring check framework (ADR 0033) -- absorbs cron_health.py's
existing job-log and repo-integrity checks into a general, extensible
registry, and adds the checks that would have caught 2026-10-01's incidents:
an empty ChromaDB collection, missing auth token files, a stale dispatch
lock, and a ticket's failure streak approaching the stuck-loop cap before
it actually parks.

Each check returns a dict shaped like RESULT_TEMPLATE below. `severity` is
one of "red"/"yellow"/"green" -- the UI-only grey staleness gradient and
the unmonitored marker are computed by the consumer (the dashboard, or
`coverage()` below), not stored on individual results.

Run standalone: ~/.agents/venv/bin/python health_checks.py [--json]
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import code_sync  # noqa: E402
import cron_health as ch  # noqa: E402
import machine_profile  # noqa: E402
import swap_growth  # noqa: E402
from machine_profile import machine_label  # noqa: E402
from task_dispatch import TAILSCALE_BIN, TAILSCALE_ENV  # noqa: E402  (absolute path -- launchd's PATH omits the shell's additions)

HOME = Path.home()
STATUS_PATH = HOME / ".claude" / "logs" / "health-status.json"
STATUS_TOLERANCE_S = 20 * 60
LAUNCHAGENTS_DIR = HOME / "Library" / "LaunchAgents"
SSH_OPTS = ["-o", "ConnectTimeout=5", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"]

RESULT_TEMPLATE = {"id": "", "label": "", "severity": "green", "detail": "", "reason": None, "fix": None,
                   "confidence": None, "tolerance_s": None, "machine": None, "checked_at": "", "value": None}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _result(id_, label, severity, detail, value=None, *, reason=None, fix=None, confidence=None,
            tolerance_s=None, machine=None) -> dict:
    return {"id": id_, "label": label, "severity": severity, "detail": detail, "reason": reason,
            "fix": fix, "confidence": confidence, "tolerance_s": tolerance_s, "machine": machine,
            "checked_at": _now().isoformat(), "value": value}


# A check that couldn't be measured this sweep (it raised, hung or returned nonsense). Never green, never old data shown
# as current: the card says why. Overall reads it as degraded (yellow), since nothing could be verified.
UNKNOWN = "unknown"


def _unknown(id_, label, why) -> dict:
    return _result(id_, label, UNKNOWN, f"couldn't measure: {why}", confidence="couldn't measure")


# ── tokens ──────────────────────────────────────────────────────────────

def check_token_files() -> list[dict]:
    """Local machine only -- same scoping reasoning as the dashboard's
    existing dispatch_status.js: checking the OTHER machine's token files
    needs SSH, a real extension not this cut. Both tokens found completely
    missing (laptop, found live 2026-10-01) blocked every dispatched
    ticket's claude auth and gh pr create respectively."""
    results = []
    for name, path in [("oauth-token", HOME / ".claude" / ".oauth-token"),
                        ("gh-token", HOME / ".claude" / ".gh-token")]:
        cid = f"token:{name}"
        label = f"Auth token: {name}"
        if not path.exists():
            results.append(_result(cid, label, "red", f"{path} does not exist",
                                 fix=f"mkdir -p {path.parent}; <paste your {name} here>"))
            continue
        content = path.read_text()
        if re.search(r"\s", content.strip()):
            results.append(_result(cid, label, "red", f"{path} contains embedded whitespace (corrupted — found live 2026-10-01: a copy-paste line break split a token in two)",
                                 fix=f"rewrite {path} with the token on one line, no extra newlines"))
            continue
        if not content.strip():
            results.append(_result(cid, label, "red", f"{path} is empty",
                                 fix=f"write your {name} to {path}"))
            continue
        results.append(_result(cid, label, "green", f"{path} present, {len(content.strip())} chars, no whitespace"))
    return results


# ── route.py's embedding classifier ────────────────────────────────────

def check_intent_routing_collection() -> dict:
    """The exact silent failure found live 2026-10-01: the collection
    existed (get_or_create_collection succeeds either way) but held zero
    documents, so every classify() call fell through to 'unavailable' and
    route.py silently ran on its 28%-accurate keyword fallback with no
    error anywhere."""
    cid = "route:intent-routing-collection"
    label = "route.py embedding classifier (ChromaDB)"
    try:
        import chromadb
        client = chromadb.PersistentClient(path=str(HOME / ".claude" / "chroma"))
        col = client.get_or_create_collection("intent-routing", metadata={"hnsw:space": "cosine"})
        count = col.count()
    except Exception as exc:
        return _result(cid, label, "red", f"could not query collection: {exc}")
    if count == 0:
        return _result(cid, label, "red",
                        "0 documents — route.py is silently running on keyword-only fallback",
                        fix="python3 ~/.agents/lib/intent_classify.py --seed", value=0)
    return _result(cid, label, "green", f"{count} reference examples indexed", value=count)


# ── model availability (ollama runtime) ──────────────────────────────────

def _query_ollama_models_remote(host: str) -> list[str] | None:
    """Query ollama models on a remote machine over SSH. Returns None on error."""
    script = "python3 -c \"import json,urllib.request; resp=urllib.request.urlopen('http://localhost:11434/api/tags', timeout=5); print(json.dumps([m['name'] for m in json.loads(resp.read()).get('models', [])]))\""
    cmd = ["ssh", *SSH_OPTS, host, script]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if proc.returncode == 0:
            return json.loads(proc.stdout)
    except Exception:
        pass
    return None


def check_model_availability(reachability: dict[str, str] | None = None) -> dict:
    """Check that all ollama models in the registry are available on at least one machine.

    For each (capability, model) pair where the model's runtime is "ollama", query the
    local machine and each reachable remote Mac to see if the model is installed.
    Green if present on ≥1 machine, yellow if absent everywhere but every machine answered,
    unknown if any machine's listing couldn't be read.
    """
    import model_registry as mr
    cid, label = "model:availability", "Model registry matches what's installed"

    registry = mr.ModelRegistry()
    data = registry.all()
    capabilities = data.get("capabilities", {})
    models = data.get("models", {})

    # Check for config drift: empty capabilities or unregistered models
    config_errors = []
    ollama_pairs = []
    for cap_name, model_list in capabilities.items():
        if not model_list:
            config_errors.append(f"capability '{cap_name}' is empty")
        for model_name in model_list:
            if model_name not in models:
                config_errors.append(f"capability '{cap_name}' references unregistered model '{model_name}'")
            else:
                model_meta = models[model_name]
                if model_meta.get("runtime") == "ollama":
                    ollama_pairs.append((cap_name, model_name))

    if config_errors:
        return _result(cid, label, "red",
                       f"Config drift: {'; '.join(config_errors[:3])}",
                       value=len(config_errors))

    if not ollama_pairs:
        return _result(cid, label, "green", "no ollama models in registry", value=0)

    # Gather available models from all reachable machines, tracking failures
    machines_queried = []
    machines_failed = []
    all_available = set()

    # Query local machine
    local_models = mr.pulled_models()
    if local_models is not None:
        machines_queried.append("local")
        all_available.update(local_models)
    else:
        machines_failed.append("local")

    # Query remote machines
    for device_id, info in machine_profile.remote_devices().items():
        host = info.get("tailscale_hostname")
        if not host or not _reachable(reachability, device_id):
            continue
        try:
            remote_models = _query_ollama_models_remote(host)
            if remote_models is not None:
                machines_queried.append(device_id)
                all_available.update(remote_models)
            else:
                machines_failed.append(device_id)
        except Exception:
            machines_failed.append(device_id)

    if not machines_queried:
        return _unknown(cid, label, "couldn't reach any machine to check ollama models")

    # Check each required model
    missing = []
    for cap_name, model_name in ollama_pairs:
        if not mr.model_present(list(all_available), model_name):
            missing.append(f"{model_name} (for {cap_name})")

    if not missing:
        machines_str = ", ".join(machines_queried)
        return _result(cid, label, "green", f"all {len(ollama_pairs)} ollama models present on {machines_str}", value=len(ollama_pairs))

    # Models are missing. If any machine couldn't be queried, we have incomplete evidence.
    if machines_failed:
        return _unknown(cid, label,
                       f"missing on {', '.join(machines_queried)} but couldn't verify {', '.join(machines_failed)}: "
                       f"{'; '.join(missing[:3])}")

    # All machines answered and the models are still missing
    return _result(cid, label, "yellow",
                   f"Missing on all queried machines ({', '.join(machines_queried)}): {'; '.join(missing[:3])}",
                   value=len(missing))


# ── dispatch lock ───────────────────────────────────────────────────────

MAX_DISPATCH_MINUTES_YELLOW = 45  # plan+exec timeouts sum to ~40min worst case per iteration
MAX_DISPATCH_MINUTES_RED = 120    # well past any legitimate single-ticket run


def check_dispatch_lock(state_path: Path | None = None) -> dict:
    """The exact lock that sat stuck 'busy: true' for 15 days after the
    mac-mini's crash (found live 2026-10-01), silently blocking the hourly
    ticket pipeline the whole time with no symptom other than 'nothing is
    happening,' which nobody could see without SSHing in and reading the
    raw file by hand."""
    cid = "dispatch:lock-age"
    label = "Local dispatch lock"
    import stamped
    path = state_path or (HOME / ".claude" / "dispatch-state.json")
    if not path.exists():
        return _result(cid, label, "green", "no lock file (idle)")
    copy = stamped.read(path)
    if copy.missing:
        return _result(cid, label, "red", "lock file unreadable (not a JSON object)")
    state = copy.value
    if not state.get("busy"):
        return _result(cid, label, "green", "idle")
    started_at = state.get("started_at")
    if not started_at:
        return _result(cid, label, "yellow", "busy with no started_at timestamp — can't judge age")
    try:
        started = datetime.fromisoformat(started_at)
    except ValueError:
        return _result(cid, label, "yellow", f"busy, unparseable started_at: {started_at}")
    age_min = (_now() - started).total_seconds() / 60
    task = state.get("task", "unknown task")
    if age_min >= MAX_DISPATCH_MINUTES_RED:
        return _result(cid, label, "red", f"busy {age_min:.0f}min on '{task}' — almost certainly stuck", value=age_min)
    if age_min >= MAX_DISPATCH_MINUTES_YELLOW:
        return _result(cid, label, "yellow", f"busy {age_min:.0f}min on '{task}' — longer than a normal single attempt", value=age_min)
    return _result(cid, label, "green", f"busy {age_min:.0f}min on '{task}' — normal range", value=age_min)



# ── conflict repair keeps failing (marvin#1683) ──────────────────────────
# Until #1670 the repair could not edit and failed 39 times with nothing red, so conflicts piled up for weeks.
REPAIR_ALARM_FAILURES = 3   # MARVIN_REPAIR_ALARM_FAILURES: this many failed repairs inside the window turns it red
REPAIR_ALARM_HOURS = 24     # MARVIN_REPAIR_ALARM_HOURS


def _positive_env(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def check_conflict_repair(state_path: Path | None = None, now: datetime | None = None) -> dict:
    """Red when conflict repair failed N or more times inside the window (all PRs together): a broken safety net is
    seen in hours, not weeks. The same reason across PRs is said once, with its count."""
    cid, label = "pipeline:conflict-repair", "Conflict repair is working"
    import conflict_repair
    now = now or _now()
    limit = int(_positive_env("MARVIN_REPAIR_ALARM_FAILURES", REPAIR_ALARM_FAILURES))
    hours = _positive_env("MARVIN_REPAIR_ALARM_HOURS", REPAIR_ALARM_HOURS)
    try:
        events, undated = conflict_repair.read_failures(state_path)
    except ValueError as exc:
        return _result(cid, label, "yellow", f"can't read the conflict-repair log: {exc}")
    recent = [e for e in events if e["at"] >= now - timedelta(hours=hours)]
    window = f"{hours:g} h"
    older = f"; {undated} older failure(s) recorded with no time" if undated else ""
    if len(recent) < limit:
        return _result(cid, label, "green", f"{len(recent)} failed repair(s) in the last {window}{older}",
                       value=len(recent))
    prs = sorted({e["pr"] for e in recent}, key=lambda p: max(e["at"] for e in recent if e["pr"] == p), reverse=True)
    reasons: dict[str, int] = {}
    for e in recent:
        first = e["reason"].strip().splitlines()[0].rstrip(":").strip()[:100] if e["reason"].strip() else "unknown"
        reasons[first] = reasons.get(first, 0) + 1
    why = "; ".join(f"{r} ×{n}" for r, n in sorted(reasons.items(), key=lambda kv: -kv[1]))
    if len(prs) == 1:
        head = f"{prs[0]} failed repair {len(recent)} times in the last {window}"
    else:
        shown = ", ".join(prs[:4]) + (f", +{len(prs) - 4} more" if len(prs) > 4 else "")
        head = f"{len(recent)} failed repairs in the last {window} across {len(prs)} PRs ({shown})"
    return _result(cid, label, "red", f"{head}: {why}{older}", value=len(recent))

# ── cron jobs (absorbed from cron_health.py -- literally the same
# check_job() + persistent offset-tracking state, not a reimplementation,
# per ADR 0033. Reimplementing the log-scan naively (whole-tail regex, no
# offset tracking) was tried first and rejected: it re-flagged every
# already-seen historical failure on every run, which is exactly the
# false-alarm problem check_job()'s state file already solved.) ─────────

def _plist_label_to_job_name(label: str) -> str:
    for prefix in ("com.marvin.", "com.giles.", "com.gileskayo."):
        if label.startswith(prefix):
            return label[len(prefix):]
    return label


def discover_launchd_jobs() -> list[str]:
    """The coverage fix (ADR 0033): enumerate real plists instead of
    trusting a hand-maintained list. cron_health.py's own JOBS dict was
    found live 2026-10-01 covering 5 of 14 real jobs -- ticket-pipeline,
    the subsystem that spent the whole session spiraling, wasn't in it."""
    if not LAUNCHAGENTS_DIR.exists():
        return []
    names = []
    for plist in LAUNCHAGENTS_DIR.glob("com.*.plist"):
        label = plist.stem
        if label in ("com.apple.BKAgentService",):
            continue
        names.append(_plist_label_to_job_name(label))
    return sorted(names)


def check_cron_job_log(job_name: str, state: dict, now: datetime) -> dict | None:
    """Thin wrapper over cron_health.check_job() -- same JOBS table, same
    offset-tracked state (mutates `state` in place; caller persists it via
    cron_health._save_state so this shares one state file with the
    existing session-start markdown consumer, not a second copy)."""
    cid = f"cron:{job_name}"
    label = f"Cron job: {job_name}"
    entry = ch.JOBS.get(job_name)
    if entry is None:
        return None  # has a plist but no known log-scan target yet -- not a failure, a coverage gap
    scheduled, log_paths = entry
    line = ch.check_job(job_name, scheduled, log_paths, state, now)
    if line is None:
        return _result(cid, label, "green", "no failure indicators since last check")
    severity = "yellow" if "may not have run" in line else "red"
    return _result(cid, label, severity, line)


# ── repo integrity (absorbed from cron_health.py) ───────────────────────

CONFLICT_MARKER_RE = re.compile(r"^(<{7}|={7}|>{7})(?: |$)", re.MULTILINE)
SYNCED_REPOS = {"~/.agents": ".agents", "~/.claude": ".claude"}


# ── sync log stuck detection (cross-machine) ───────────────────────────────

SYNC_LOG_STUCK_YELLOW_AFTER_HOURS = 0.5  # 30 minutes
SYNC_LOG_STUCK_RED_AFTER_HOURS = 4  # 4 hours


def _run_sync_log_remote(host: str) -> str:
    """Read sync-log.md directly from disk on a remote machine over SSH."""
    script = "cat \"$HOME/.claude/sync-log.md\" 2>/dev/null || echo"
    cmd = ["ssh", *SSH_OPTS, host, "bash -s"]
    proc = subprocess.run(cmd, input=script, capture_output=True, text=True, timeout=10)
    return proc.stdout if proc.returncode == 0 else ""


def _parse_sync_log_entries(text: str) -> list[tuple[str, str, str, datetime]]:
    """Parse sync-log.md entries. Returns [(machine, repo, status, datetime), ...].
    Format: ## YYYY-MM-DDTHH:MM:SS — action (machine) [repo]
            Summary line starting with REFUSING/CONFLICT or normal."""
    entries = []
    for m in re.finditer(r"^## (\S+) — ([^\n]+)\n(.*?)(?=\n## |\Z)", text, re.DOTALL | re.MULTILINE):
        ts_str, header, body = m.group(1), m.group(2), m.group(3)
        try:
            ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            continue
        # Parse header: "action (machine) [repo]"
        machine_match = re.search(r"\(([^)]+)\)", header)
        repo_match = re.search(r"\[([^\]]+)\]", header)
        machine = machine_match.group(1) if machine_match else "unknown"
        repo = repo_match.group(1) if repo_match else "unknown"
        status_line = body.strip().split("\n")[0] if body.strip() else ""
        entries.append((machine, repo, status_line, ts))
    return entries


STUCK_PREFIXES = ("REFUSING", "CONFLICT", "commit failed", "push failed")


def _sync_entries_with_action(text: str) -> list[tuple[str, str, str, str, datetime]]:
    """Like _parse_sync_log_entries, plus the action (pull/push): [(machine, repo, action, status, ts)]."""
    out = []
    for m in re.finditer(r"^## (\S+) — ([^\n]+)\n(.*?)(?=\n## |\Z)", text, re.DOTALL | re.MULTILINE):
        try:
            ts = datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            continue
        header, body = m.group(2), m.group(3)
        action = header.split(" ", 1)[0]
        machine = (re.search(r"\(([^)]+)\)", header) or [None, "unknown"])[1]
        repo = (re.search(r"\[([^\]]+)\]", header) or [None, "unknown"])[1]
        out.append((machine, repo, action, body.strip().split("\n")[0] if body.strip() else "", ts))
    return out


def check_sync_stuck_from_text(text: str, now: datetime | None = None, dev: str = "local", only_machine=None) -> list[dict]:
    """A (machine, repo, action) whose latest entries are failures, red after SYNC_LOG_STUCK_RED_AFTER_HOURS.
    Streaks are kept per action (marvin#422): on 2026-10-13/14 a stale git lock failed every pull for 26 hours, but
    the push job's optimistic "committed + pushed" line in between reset a per-repo streak, so Health stayed quiet."""
    now = now or _now()
    names = {only_machine} if isinstance(only_machine, str) else set(only_machine or ())
    # "skipping" (off main, marvin#440) is neither a failure nor a recovery: it must not end a failure streak.
    entries = [e for e in _sync_entries_with_action(text) if (not names or e[0] in names) and not e[3].startswith("skipping")]
    latest = {}
    for e in entries:
        key = e[:3]
        if key not in latest or e[4] > latest[key][4]:
            latest[key] = e
    results = []
    for (machine, repo, action), (_, _, _, status, ts) in latest.items():
        if not status.startswith(STUCK_PREFIXES):
            continue
        streak_start = ts
        for _, _, _, s, t in sorted((e for e in entries if e[:3] == (machine, repo, action)), key=lambda e: e[4], reverse=True):
            if s.startswith(STUCK_PREFIXES):
                streak_start = t
            else:
                break
        age_h = (now - streak_start).total_seconds() / 3600
        sev = "red" if age_h >= SYNC_LOG_STUCK_RED_AFTER_HOURS else "yellow" if age_h >= SYNC_LOG_STUCK_YELLOW_AFTER_HOURS else "green"
        if sev == "green":
            continue
        results.append(_result(f"sync:stuck:{machine}:{repo}:{action}", f"Code sync ({action}) — {machine} {repo}", sev,
                               f"{machine} {repo} {action} failing since {streak_start.isoformat()}: {status}",
                               machine=machine, tolerance_s=SYNC_LOG_STUCK_RED_AFTER_HOURS * 3600))
    return results


def check_union_merge_review() -> dict:
    """What this machine's union merges of the synced Claude dir left for a person (ADR 0076): a line one side had
    changed that came back, a doubled heading, a memory listed twice. Yellow while any still shows in its file; it
    clears by itself once the file is fixed. Exact duplicate index lines never get here: code sync removes them."""
    cid, label = "sync:union-review", "Code sync: merged lines to check"
    try:
        code_sync._review_items_raw()
    except (OSError, ValueError, AttributeError) as exc:
        return _result(cid, label, "yellow", f"couldn't read {code_sync._review_path().name}: {type(exc).__name__}")
    items = code_sync.union_review_open()
    if not items:
        return _result(cid, label, "green", "nothing a union merge left needs a look", value=0)
    shown = "; ".join(code_sync._item_text(i) for i in items[:3]) + (f"; +{len(items) - 3} more" if len(items) > 3 else "")
    return _result(cid, label, "yellow", f"{len(items)} merged line(s) to check in {Path(items[0]['repo']).name}: {shown}",
                   value=len(items))


def _reachable(reachability: dict[str, str] | None, dev: str) -> bool:
    """None = no reachability known (callers outside the sweep): try every device. Otherwise only devices the
    reachability check found answering. An asleep or unreachable Mac already has its own machine:<id> card."""
    return reachability is None or reachability.get(f"machine:{dev}") == "green"


def check_sync_stuck(reachability: dict[str, str] | None = None, remote=None) -> list[dict]:
    """Cross-machine: this machine's sync-log plus each reachable remote device's, read over SSH. A Mac that can't be
    read is one "couldn't measure" row for that Mac, never a crash: one ssh timeout to the laptop used to kill the
    whole sweep (3 of 20 runs on 2026-10-21)."""
    remote = remote or _run_sync_log_remote
    results = []
    me = machine_profile.registry_id()
    devices = [(me, None)] + [(dev, info.get("tailscale_hostname")) for dev, info in machine_profile.remote_devices().items()]
    for dev, host in devices:
        if host is None:
            p = HOME / ".claude" / "sync-log.md"
            text = p.read_text() if p.exists() else ""
        else:
            if not _reachable(reachability, dev):
                continue
            try:
                text = remote(host)
            except (subprocess.SubprocessError, OSError) as exc:
                results.append(_unknown(f"sync:stuck@{dev}", f"Code sync — {dev}", f"{dev}'s sync log: {type(exc).__name__}"))
                continue
        # sync-log.md is itself synced, so each copy holds the other Mac's entries too, as of its last sync. Trust each
        # Mac's entries only from that Mac's own copy: a stale copy turned a working sync red (2026-10-14).
        own = {dev, _remote_machine_label(dev)} | ({machine_label()} if host is None else set())
        results += check_sync_stuck_from_text(text, dev=dev, only_machine=own)
    return results


def _remote_machine_label(dev: str) -> str:
    """The name a remote device writes into sync-log headers (code_sync uses machine_profile.machine_label)."""
    return re.sub(r"-\d+$", "", dev)   # registry ids are the label plus a number: mac-mini-1 -> mac-mini


# ── pipeline circuit breaker ─────────────────────────────────────────────

def _run_failure_breaker_remote(host: str) -> list[dict]:
    """Query failure_breaker.py --json on a remote machine over SSH."""
    script = "python3 ~/.agents/lib/failure_breaker.py --json"
    cmd = ["ssh", *SSH_OPTS, host, script]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    if proc.returncode != 0:
        return []
    try:
        return json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        return []


def check_pipeline_breaker(reachability: dict[str, str] | None = None, remote=None) -> dict:
    """Red while the cross-ticket breaker (failure_breaker.py) has paused dispatch:
    the same failure hit several different tickets, i.e. the environment is
    broken, not the tickets. Cross-machine: queries local machine + each
    reachable remote device (SSH), merging trips from all machines."""
    import failure_breaker
    cid, label = "pipeline:breaker", "Ticket pipeline circuit breaker"

    # Local machine trips, plus this Mac's own stale code (marvin#458): a live reading, so it clears by itself.
    all_trips = failure_breaker.tripped()
    fresh = failure_breaker.code_freshness()
    stale = failure_breaker.code_trip(freshness=fresh)
    if stale:
        all_trips.append(stale)
    unknown_here = fresh["detail"] if fresh["state"] == "unknown" else None

    # Remote machine trips (only Macs answering: an asleep laptop is skipped, not waited on).
    remote = remote or _run_failure_breaker_remote
    unread = []
    for device_id, info in machine_profile.remote_devices().items():
        host = info.get("tailscale_hostname")
        if not host or not _reachable(reachability, device_id):
            continue
        try:
            all_trips.extend(remote(host))
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            unread.append(f"{device_id} ({type(exc).__name__})")

    if not all_trips:
        if unknown_here:
            return _unknown(cid, label, f"whether this Mac's code is current ({unknown_here}); dispatch carries on"
                            + (", and breaker state on " + ", ".join(unread) if unread else "") + "; not tripped otherwise")
        if unread:
            return _unknown(cid, label, "breaker state on " + ", ".join(unread) + "; not tripped on the rest")
        return _result(cid, label, "green", "not tripped")

    # Merge trips by (project, signature), keeping earliest first_seen for display. A stale-code trip is per Mac.
    trips_by_key = {}
    for t in all_trips:
        key = (t.get("project", "G-Eskayo/marvin"), t["signature"], t.get("machine") if t.get("fix") else None)
        if key not in trips_by_key or t["first_seen"] < trips_by_key[key]["first_seen"]:
            trips_by_key[key] = t

    trips = list(trips_by_key.values())
    detail_parts = []
    for t in trips:
        if t.get("fix"):
            detail_parts.append(f"{t.get('machine', '?')}: {t['fix']}")
            continue
        first_seen = t["first_seen"]
        tickets = t["tickets"]
        sig = t["signature"]
        detail_parts.append(f"{sig} across tickets {tickets} (since {first_seen})")
    counted = [t for t in trips if not t.get("fix")]
    detail = "dispatch paused by the circuit breaker — " + "; ".join(detail_parts)
    fix_text = "failure_breaker.py clear" if counted else None
    if counted:
        detail += ". Fix the cause, then run the command below"
    else:
        detail += ". Clears by itself once the checkout catches up"
    return _result(cid, label, "red", detail, fix=fix_text, value=len(trips))


CATALOG_YELLOW_AFTER_HOURS = 3
CATALOG_RED_AFTER_HOURS = 24


PIPELINE_RUNS_PATH = HOME / ".claude" / "logs" / "jobs" / "ticket-pipeline.json"
STALL_RED_AFTER = 2                         # blocked scans in a row: scans run every 20-60 min, so red within ~2 hours
STALL_NOT_SCANNER_AFTER = timedelta(hours=3)  # no scan here this long: another Mac scans, this card isn't ours


def check_pipeline_stalled(path: Path | None = None, now: datetime | None = None) -> dict | None:
    """Tickets are ready but no scan can start any, and nothing is being built (marvin#1421). The scan marks such a run
    "blocked" with its reason; two in a row turn this red, which alert_red_checks tells the owner once, daily while it
    lasts, and again when it clears. A failed scan is reported by its own error path and is skipped here. None on a Mac
    that isn't scanning."""
    cid, label = "pipeline:stalled", "Ticket pipeline is starting work"
    path = path or PIPELINE_RUNS_PATH
    now = now or _now()
    if not path.exists():
        return None
    try:
        runs = json.loads(path.read_text())["runs"]
        assert isinstance(runs, list)
    except (OSError, ValueError, KeyError, TypeError, AssertionError) as exc:
        return _unknown(cid, label, f"its run log is unreadable ({type(exc).__name__})")
    finished = [r for r in runs if isinstance(r, dict) and r.get("status") not in ("running", None)]
    latest = max((_parse_ts(r.get("finished_at")) for r in finished), default=None, key=lambda t: t or datetime.min.replace(tzinfo=timezone.utc))
    if latest is None or now - latest > STALL_NOT_SCANNER_AFTER:
        return None
    streak: list[dict] = []
    for r in reversed(finished):
        if r.get("status") == "failed":
            continue
        if r.get("status") != "blocked":
            break
        streak.append(r)
    if not streak:
        return _result(cid, label, "green", "the last scan started work, had nothing ready, or found the machines busy", value=0)
    since = _parse_ts(streak[-1].get("started_at"))
    hours = f" for {(now - since).total_seconds() / 3600:.1f}h" if since else ""
    why = str(streak[0].get("error") or "no reason recorded")[:240]
    n = len(streak)
    sev = "red" if n >= STALL_RED_AFTER else "yellow"
    return _result(cid, label, sev, f"No ticket started{hours} ({n} scan{'s' if n != 1 else ''} in a row): {why}", value=n)


def _parse_ts(v) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(v))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def check_catalog_fresh(path: Path | None = None, now: datetime | None = None) -> dict:
    """The project catalog (and so the master 'Where things are' doc) must keep refreshing on its own;
    it is rebuilt hourly by the ticket pipeline and daily by the tidy agent."""
    import project_catalog
    cid, label = "catalog:fresh", "Project catalog is current"
    path = path or project_catalog.catalog_path()
    now = now or _now()
    cat = project_catalog.read_catalog(path)
    gen = project_catalog._parse((cat or {}).get("generated_at"))
    if gen is None:
        return _result(cid, label, "yellow", "no catalog built on this machine yet")
    age_h = (now - gen).total_seconds() / 3600
    n = len(cat.get("projects", []))
    sev = "green" if age_h <= CATALOG_YELLOW_AFTER_HOURS else "yellow" if age_h <= CATALOG_RED_AFTER_HOURS else "red"
    return _result(cid, label, sev, f"{n} projects, built {age_h:.1f}h ago",
                   tolerance_s=CATALOG_RED_AFTER_HOURS * 3600, value=round(age_h, 1))


GRAPHIFY_REPO = HOME / ".agents"


def check_graphify_fresh() -> dict | None:
    """The graphify code graph agents are told to query first must match HEAD (marvin#691). Nothing to report on a
    machine where the repo or its graph doesn't exist."""
    import graphify_freshness
    if not (GRAPHIFY_REPO / graphify_freshness.OUT).is_dir():
        return None
    return graphify_freshness.check(GRAPHIFY_REPO)


GH_CALLS_PATH = Path.home() / ".claude" / "logs" / "gh-calls.jsonl"
GH_GATE_PATH = Path.home() / ".claude" / "logs" / "gh-gate.json"


def check_gh_gate(log_path: Path | None = None, state_path: Path | None = None, now: datetime | None = None) -> dict:
    """Every gh call on this Mac goes through the GitHub gate (bin/gh). Red while GitHub has us cooling down; yellow
    when calls were refused or held back in the last hour; always says who used GitHub most."""
    cid, label = "github:gate", "GitHub calls go through the gate"
    now = now or _now()
    t = now.timestamp()
    log = Path(log_path or GH_CALLS_PATH)
    if not log.is_file():
        return _result(cid, label, "yellow", "no gh calls logged on this Mac: the gate is not installed (bin/install-gh-gate.sh)")
    import history_store
    rows = history_store.tail_since(log, t - 3600)  # the last hour only, read from the end: O(k), not the whole log
    try:
        st = json.loads(Path(state_path or GH_GATE_PATH).read_text())
    except (OSError, ValueError):
        st = {}
    by: dict[str, int] = {}
    for r in rows:
        name = str(r.get("caller", "?")).replace("com.marvin.", "")
        by[name] = by.get(name, 0) + 1
    top = ", ".join(f"{k} {v}" for k, v in sorted(by.items(), key=lambda kv: -kv[1])[:4])
    refused = sum(1 for r in rows if r.get("refused"))
    deferred = sum(1 for r in rows if r.get("deferred"))
    base = f"{len(rows)} calls in the last hour" + (f" ({top})" if top else "")
    left = float(st.get("cooldown_until") or 0) - t
    if left > 0:
        return _result(cid, label, "red", f"cooling down for {left / 60:.0f} more min ({st.get('reason', '?')}): background calls wait, "
                       f"clicks wait up to 20 s. {base}", fix="wait for the cooldown to expire, or manually clear the gate", value=len(rows))
    if refused or deferred:
        return _result(cid, label, "yellow", f"{refused} refused by GitHub, {deferred} deferred by the gate. {base}", value=len(rows))
    return _result(cid, label, "green", base, value=len(rows))


PROJECT_TAGS_PATH = Path.home() / ".claude" / "logs" / "project-tags.json"
PROJECT_TAGS_RED_AT = 5
PROJECT_TAGS_STALE_HOURS = 3


def check_project_tags(path: Path | None = None, now: datetime | None = None) -> dict:
    """Tickets that look like another project's but carry no project: label (ADR 0060). Written hourly by the
    project_tag ticket agent: `pending` = clear ones not labelled yet, `unclear` = ones only Gil can place."""
    cid, label = "tickets:project-tags", "Tickets are on their project's board"
    now = now or _now()
    try:
        d = json.loads(Path(path or PROJECT_TAGS_PATH).read_text())
        at = datetime.fromisoformat(d["generated_at"])
    except (OSError, ValueError, KeyError):
        return _result(cid, label, "yellow", "the project tagger has not run on this machine yet")
    age_h = (now - at).total_seconds() / 3600
    if age_h > PROJECT_TAGS_STALE_HOURS:
        return _result(cid, label, "yellow", f"the project tagger last ran {age_h:.0f} hours ago (it runs hourly with the ticket agents)")
    unclear, pending = d.get("unclear") or [], int(d.get("pending") or 0)
    n = len(unclear) + pending
    if n == 0:
        return _result(cid, label, "green", "every ticket that names another project is labelled for it",
                     tolerance_s=PROJECT_TAGS_STALE_HOURS * 3600, value=0)
    parts = [f"{u['repo'].split('/')[-1]}#{u['number']} {u.get('title', '')} ({' or '.join(u.get('candidates', []))}?)" for u in unclear[:5]]
    detail = (f"{len(unclear)} to place: " + "; ".join(parts) if unclear else "")
    if pending:
        detail = (detail + ". " if detail else "") + f"{pending} clear one(s) waiting to be labelled"
    return _result(cid, label, "red" if n >= PROJECT_TAGS_RED_AT else "yellow", detail,
                 tolerance_s=PROJECT_TAGS_STALE_HOURS * 3600, value=n)


HOLD_REVISIT_PATH = Path.home() / ".claude" / "logs" / "hold-revisit.json"
HOLD_REVISIT_STALE_HOURS = 3


def check_hold_revisit(path: Path | None = None, now: datetime | None = None) -> dict:
    """Held tickets without a 'Revisit by:' line are waiting indefinitely. Written hourly by the revisit agent."""
    cid, label = "tickets:hold-revisit", "Hold tickets have revisit dates"
    now = now or _now()
    try:
        d = json.loads(Path(path or HOLD_REVISIT_PATH).read_text())
        at = datetime.fromisoformat(d["generated_at"])
    except (OSError, ValueError, KeyError):
        return _result(cid, label, "yellow", "the revisit agent has not run on this machine yet")
    age_h = (now - at).total_seconds() / 3600
    if age_h > HOLD_REVISIT_STALE_HOURS:
        return _result(cid, label, "yellow", f"the revisit agent last ran {age_h:.0f} hours ago (it runs hourly with the ticket agents)")
    without = d.get("without_revisit") or []
    if not without:
        return _result(cid, label, "green", "every held ticket has a 'Revisit by:' line",
                     tolerance_s=HOLD_REVISIT_STALE_HOURS * 3600, value=0)
    parts = [f"{w['repo'].split('/')[-1]}#{w['number']} {w.get('title', '')}" for w in without[:5]]
    detail = f"{len(without)} waiting indefinitely: " + "; ".join(parts)
    if len(without) > 5:
        detail += f" (+ {len(without) - 5} more)"
    return _result(cid, label, "yellow", detail, tolerance_s=HOLD_REVISIT_STALE_HOURS * 3600, value=len(without))


def check_label_conflicts(snapshot=None, repos=None, gh=None, now=None) -> dict:
    """Held tickets should not also be ready-for-agent or needs-reengagement. If they are, the agent will
    refuse to touch them (via is_held), but the state is contradictory and should be fixed."""
    cid, label = "tickets:conflicts", "Held tickets have no queue-state conflicts"
    try:
        import ticket_agents
        import ticket_policy
        if snapshot is None:
            snapshot = ticket_agents.collect(ticket_agents.board_repos(), gh or ticket_agents._gh)

        conflicts = set()
        queue_state_labels = {"ready-for-agent", "needs-reengagement"}

        for repo, repo_data in snapshot.items():
            if repo_data is None:
                continue
            issues = repo_data.get("issues", [])
            for issue in issues:
                label_names = {l["name"] if isinstance(l, dict) else l for l in issue.get("labels", [])}
                has_hold = bool(label_names & ticket_policy.HOLD_LABELS)
                has_queue_state = bool(label_names & queue_state_labels)
                if has_hold and has_queue_state:
                    conflicts.add(f"{repo}#{issue['number']}")

        if not conflicts:
            return _result(cid, label, "green", "no held tickets with conflicting queue states", value=0)

        conflicts_list = sorted(conflicts)
        detail = f"{len(conflicts)} held ticket{'s' if len(conflicts) != 1 else ''} also claim queue states: " + "; ".join(conflicts_list[:5])
        if len(conflicts) > 5:
            detail += f" (+ {len(conflicts) - 5} more)"
        return _result(cid, label, "red", detail, value=len(conflicts))
    except Exception as e:
        return _result(cid, label, "yellow", f"couldn't collect ticket states: {str(e)[:100]}")


MAIN_HEALTH_PATH = Path.home() / ".claude" / "logs" / "main-health.json"
MAIN_HEALTH_STALE_HOURS = 24


def check_main_health(path: Path | None = None, now: datetime | None = None) -> dict:
    """Is the base branch green? Recorded by lib/main_health.py whenever origin/main moves on this machine (nightly or on-demand).
    GitHub's CI check-runs are the authoritative judge of main's state; this is display-only and does not hold merges."""
    cid, label = "main:green", "The main branch passes its tests"
    path = path or MAIN_HEALTH_PATH
    now = now or _now()
    try:
        d = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return _result(cid, label, "yellow", "main has not been checked yet on this machine")
    when = datetime.fromisoformat(str(d.get("checked_at", "")).replace("Z", "+00:00")) if d.get("checked_at") else None
    if not d.get("ok"):
        machine = d.get("machine") or machine_label()
        names = ", ".join(d.get("failed", [])[:3]) or d.get("summary", "failing")
        return _result(cid, label, "yellow", f"main @ {d.get('sha', '?')} fails only on {machine}: {names}",
                     tolerance_s=MAIN_HEALTH_STALE_HOURS * 3600, value=len(d.get("failed", [])))
    if when is None or (now - when).total_seconds() > MAIN_HEALTH_STALE_HOURS * 3600:
        return _result(cid, label, "yellow", f"last check ({d.get('sha', '?')}) is more than a day old",
                     tolerance_s=MAIN_HEALTH_STALE_HOURS * 3600)
    outside = d.get("outside") or []
    if outside:     # marvin#1047: main's code passes; state outside it (another repo, a local service) has moved
        from collections import Counter
        by_what = Counter(o.get("what", "?") for o in outside)
        named = "; ".join(f"{w} ({n})" for w, n in by_what.items())
        return _result(cid, label, "yellow", f"main @ {d.get('sha', '?')}: its code passes, but {len(outside)} check(s) "
                       f"of state outside it fail: {named}", tolerance_s=MAIN_HEALTH_STALE_HOURS * 3600, value=len(outside))
    return _result(cid, label, "green", f"main @ {d.get('sha', '?')}: {d.get('summary', 'passing')}",
                 tolerance_s=MAIN_HEALTH_STALE_HOURS * 3600)


def check_site_published(gh=None, git=None) -> dict | None:
    """Is main's latest site change live on GitHub Pages (marvin#1122)? Read from the Pages deployments, so a publish
    that never ran shows too. Red never holds a merge (the gate reads main-red tickets and main-health.json only).
    Nothing to report for an instance with no site."""
    import site_deploy
    if not site_deploy.SITE_CONFIG.exists() or not site_deploy.WORKFLOW.exists():
        return None
    cid, label = "site:published", "The site is published"
    repo = json.loads(site_deploy.SITE_CONFIG.read_text()).get("repo", "")
    kw = {k: v for k, v in (("gh", gh), ("git", git)) if v is not None}
    r = site_deploy.health(repo, **kw)
    if r["severity"] == UNKNOWN:
        return _unknown(cid, label, r["detail"])
    return _result(cid, label, r["severity"], r["detail"])


def check_stale_relay(reachability: dict[str, str] | None = None) -> dict:
    """Stale claims caught by the resume check vs leaked to the owner this week, per Mac (marvin#1224). An asleep Mac is
    unknown for the week, not 0."""
    import stale_relay
    import purpose_metrics
    macs = [(d, h) for d, h in purpose_metrics._macs() if _reachable(reachability, d)]
    asleep = [d for d, _h in purpose_metrics._macs() if not _reachable(reachability, d)]
    per = stale_relay.everywhere(macs=macs) + [{"machine": d, "known": False, "error": "asleep"} for d in asleep]
    return stale_relay.row(per)


def check_parked() -> dict:
    """Parked choices (marvin#1222): every "until Gil decides" names a ticket with a Decisions block and a review-by
    date; yellow when one is due or garbled, unknown (never green) when GitHub can't be read."""
    import parked
    return parked.row(parked.report())


def check_memory_lint() -> dict:
    """Memory's [[links]], MEMORY.md index and frontmatter (marvin#695): red on git conflict markers, yellow on broken
    links, index drift or bad frontmatter. Reports only; memory_lint never edits a note."""
    import memory_lint
    return memory_lint.check()


def check_memory_claims() -> dict:
    """Memory notes that call finished work open (marvin#1225): once a day, a project or reference note saying
    "OPEN"/"QUEUED"/"URGENT"/"awaiting" has its refs checked; all closed means yellow with an invalid_at suggestion,
    and its MEMORY.md line gains "(closed <date>)". Never edits a note."""
    import memory_lint
    return memory_lint.check_claims()


def check_profile_parity() -> dict | None:
    """The owner's public profile facts (instance config/public-profile.json) match every surface: the live site, the
    resume PDF, the master resume, GitHub and the product sites (marvin#1038). Amber names the surface and field that
    drifted; a surface that couldn't be read is never a pass. Nothing to report when the instance keeps no facts file.
    The surfaces are read at most every few hours (profile_parity.REFRESH_HOURS); between reads the last report shows."""
    import profile_parity
    return profile_parity.check()


def check_features_coverage() -> dict | None:
    """The owner's product features (instance config/features-catalog.json) match every surface: the site, README,
    portfolio pages, etc. (marvin#1243). Amber names the surface and feature that drifted; a surface that couldn't be
    read is never a pass. Nothing to report when the instance keeps no catalogue. The surfaces are read at most every
    few hours (feature_parity.REFRESH_HOURS); between reads the last report shows."""
    import feature_parity
    return feature_parity.check()


SEAL_BETA_STATUS_PATH = Path.home() / ".claude" / "seal-beta" / "status.json"
SEAL_BETA_PLIST = "com.marvin.seal-beta-ingest.plist"
SEAL_BETA_STALE_MINUTES = 60      # the job runs every 10 minutes
SEAL_BETA_INVALID_RECENT_DAYS = 7  # Messages keeps attachments forever; an old bad file shouldn't stay yellow


def check_seal_beta_ingest(status_path: Path | None = None, installed: bool | None = None,
                           now: datetime | None = None) -> dict | None:
    """Seal Speak beta reports are picked up from Messages (lib/seal_beta_ingest.py, marvin#407). Only monitored on
    the machine where its launchd job is installed. A Homebrew Python upgrade silently resets Full Disk Access, so a
    denied read is red with the fix, never quiet."""
    if installed is None:
        installed = (LAUNCHAGENTS_DIR / SEAL_BETA_PLIST).exists()
    if not installed:
        return None
    cid, label = "seal:beta-ingest", "Seal Speak beta reports are picked up"
    now = now or _now()
    try:
        d = json.loads(Path(status_path or SEAL_BETA_STATUS_PATH).read_text())
        at = datetime.fromisoformat(d["generated_at"])
        ok = d["ok"]
    except (OSError, ValueError, KeyError, TypeError):
        return _result(cid, label, "yellow", "the beta report job has not run on this machine yet")
    if not ok:
        err = d.get("error") or {}
        return _result(cid, label, "red", f"can't pick up beta reports: {err.get('detail') or err.get('kind') or 'unknown error'}")
    age_min = (now - at).total_seconds() / 60
    if age_min > SEAL_BETA_STALE_MINUTES:
        return _result(cid, label, "yellow", f"the beta report job last ran {age_min / 60:.1f} hours ago (it runs every 10 minutes)",
                     tolerance_s=SEAL_BETA_STALE_MINUTES * 60)
    recent_bad = []
    for inv in d.get("invalid") or []:
        try:
            if (now - datetime.fromisoformat(inv["mtime"])).days < SEAL_BETA_INVALID_RECENT_DAYS:
                recent_bad.append(inv)
        except (KeyError, TypeError, ValueError):
            recent_bad.append(inv)
    total = d.get("total_conversations") or 0
    last = d.get("last_report_at")
    if total and last:
        try:
            ago = (now - datetime.fromisoformat(last)).total_seconds() / 86400
            when = "today" if ago < 1 else f"{ago:.0f} day(s) ago"
        except ValueError:
            when = last
        base = f"{total} conversations stored; last report {when}"
    else:
        base = "no reports yet"
    if recent_bad:
        names = "; ".join(f"{i.get('file')} ({i.get('reason')})" for i in recent_bad[:3])
        return _result(cid, label, "yellow", f"{base}. {len(recent_bad)} report file(s) couldn't be read: {names}",
                     tolerance_s=SEAL_BETA_STALE_MINUTES * 60)
    return _result(cid, label, "green", base, tolerance_s=SEAL_BETA_STALE_MINUTES * 60)


SEAL_GPU_POOL_STATUS_PATH = Path("/Volumes/MARVIN-Cold/cache/seal-engines/gpu-pool/status.json")
SEAL_GPU_POOL_SWEEP_S = 1800  # com.marvin.seal-gpu-pool StartInterval


def check_seal_gpu_pool(status_path: Path | None = None, now: datetime | None = None) -> list[dict] | None:
    """Seal Speak's free-GPU training jobs (clarity-captions #339, scripts/engine-eval/gpu_pool). Its sweep writes
    status.json with one row per job (already judged: red when a job stopped without finishing or ran without the
    GPU it needs) and the quota left per source. Not shown on machines where the pool has never run."""
    path = Path(status_path or SEAL_GPU_POOL_STATUS_PATH)
    if not path.exists():
        return None
    now = now or _now()
    tol = 2 * SEAL_GPU_POOL_SWEEP_S
    try:
        d = json.loads(path.read_text())
        at = datetime.fromisoformat(d["generated_at"])
        jobs = list(d.get("jobs") or [])
    except (OSError, ValueError, KeyError, TypeError) as e:
        return [_result("seal:gpu-pool", "Seal GPU jobs", "yellow", f"status file unreadable: {e}")]
    rows = []
    age_s = (now - at).total_seconds()
    stale = age_s > tol
    gpu = ((d.get("sources") or {}).get("kaggle") or {}).get("gpu") or {}
    if not d.get("ok", True):
        rows.append(_result("seal:gpu-quota", "Seal GPU quota", "yellow", f"couldn't read quota: {d.get('error')}"))
    elif gpu:
        rows.append(_result("seal:gpu-quota", "Seal GPU quota", "green",
                            f"Kaggle GPU: {gpu.get('remaining_h')} h of {gpu.get('total_h')} h left this week, "
                            f"refreshes {str(gpu.get('refresh_at', ''))[:10]}", value=gpu.get("remaining_h"),
                            tolerance_s=tol))
    for j in jobs:
        sev = j.get("severity") if j.get("severity") in ("green", "yellow", "red") else "yellow"
        detail = j.get("detail") or ""
        if stale and not j.get("finished"):
            sev = "red" if sev == "red" else "yellow"
            detail = f"no sweep for {age_s / 3600:.1f} h (it runs every 30 min); last seen: {detail}"
        if j.get("last_checkpoint_age_min") is not None and not j.get("finished"):
            detail += f"; last checkpoint step {j.get('last_checkpoint_step')}, {j['last_checkpoint_age_min']:.0f} min old"
        rows.append(_result(f"seal:gpu-job:{j.get('name')}", f"Seal GPU job {j.get('name')} ({j.get('source')})",
                            sev, detail, tolerance_s=tol))
    return rows


GITHUB_BUDGET_YELLOW_BELOW = 0.20   # fraction of the hourly allowance
GITHUB_BUDGET_RED_BELOW = 0.05


def _read_github_budget() -> dict:
    import subprocess
    p = subprocess.run(["gh", "api", "graphql", "-f", "query={ rateLimit { limit remaining resetAt } }"],
                       capture_output=True, text=True, timeout=20)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip()[:200] or "gh failed")
    return json.loads(p.stdout)["data"]["rateLimit"]


def check_github_budget(query=None) -> dict:
    """The pipeline, the merge gate and the dashboard all draw on ONE hourly GitHub allowance (5,000 GraphQL
    points). On 2026-10-05 it ran out mid-session and every `gh` call, including opening and merging a PR, was
    refused with no hint why. This makes the remaining budget visible before it hits zero."""
    cid, label = "github:budget", "GitHub request budget"
    try:
        b = (query or _read_github_budget)()
    except Exception as exc:  # noqa: BLE001
        if "rate limit" in str(exc).lower():  # the budget query itself was refused: that IS the answer
            return _result(cid, label, "red", "exhausted: GitHub is refusing requests until the hourly window resets",
                         fix="wait for the hourly window to reset, or reduce API call volume", value=0)
        return _result(cid, label, "yellow", f"could not read the budget: {str(exc)[:100]}")
    limit, left = int(b["limit"]), int(b["remaining"])
    frac = left / limit if limit else 1
    sev = "red" if frac < GITHUB_BUDGET_RED_BELOW else "yellow" if frac < GITHUB_BUDGET_YELLOW_BELOW else "green"
    try:
        when = datetime.fromisoformat(str(b["resetAt"]).replace("Z", "+00:00")).strftime("%H:%M UTC")
    except (KeyError, ValueError):
        when = str(b.get("resetAt", "?"))
    return _result(cid, label, sev, f"{left:,} of {limit:,} left, resets {when}", value=left)


def check_box_build_lane() -> dict:
    """Box lane health: pass/send-back rate, current lane-down reason, and visibility when no eligible tickets block it.
    Reads box_build.LOG_PATH (box-builds.jsonl) for recent outcomes (raised vs. sent-back vs. infra-excluded) and
    box_build.lane_down() for current rest state. When nothing is running, names why: idle (no eligible ticket now),
    or a lane-rest reason. This surfaces the root cause from #1276 / marvin#1242/#1231/#967 (ticket-state labels gate
    eligibility before box routing is consulted; the gap is visibility, not a routing bug)."""
    cid, label = "box:lane", "Box build lane"
    try:
        import box_build
    except (ImportError, AttributeError):
        return _unknown(cid, label, "box_build module not found")

    # Check if lane is resting (box-wide refusal).
    lane_rest = box_build.lane_down()
    if lane_rest:
        return _result(cid, label, "red", lane_rest)

    # Check if anything is currently running.
    try:
        in_flight = box_build.running()
    except Exception:
        in_flight = []

    # If nothing is running and no lane-rest, the box is idle with no eligible ticket (the visibility fix for #1276).
    if not in_flight:
        return _result(cid, label, "green", "box idle; no eligible linux-ok ticket or all slots busy", value=0)

    # Read recent outcomes from the log.
    try:
        log_lines = []
        if box_build.LOG_PATH.exists():
            for line in box_build.LOG_PATH.read_text().splitlines()[-50:]:
                try:
                    log_lines.append(json.loads(line))
                except (json.JSONDecodeError, ValueError):
                    pass
    except (OSError, ValueError):
        log_lines = []

    if not log_lines:
        # No builds yet, or log unreadable.
        return _result(cid, label, "green", "no box builds yet on this machine", value=0)

    # Count recent builds by status (exclude infra failures: they're not the ticket's fault).
    raised = sum(1 for entry in log_lines if entry.get("raised"))
    sent_back = sum(1 for entry in log_lines if not entry.get("raised") and entry.get("rest") != "infra"
                   and not entry.get("env_missing"))
    infra_issues = sum(1 for entry in log_lines if entry.get("rest") == "infra" or entry.get("env_missing"))
    total = len(log_lines)

    if total == 0:
        return _result(cid, label, "green", "no builds yet", value=0)

    # Build detail string.
    detail_parts = [f"{raised} passed"]
    if sent_back:
        detail_parts.append(f"{sent_back} sent back")
    if infra_issues:
        detail_parts.append(f"{infra_issues} infra-excluded")
    detail = ", ".join(detail_parts) + f" in last {total} builds"

    # Determine severity based on pass rate.
    # If only infra issues are present (no actual successes or failures), it's unknown/yellow, not red.
    if raised + sent_back == 0:
        # No actual ticket outcomes (all were infra-excluded or env-missing).
        severity = "yellow"
        detail = f"all {total} recent builds infra-excluded or env-missing; no ticket outcomes yet"
    elif raised == 0 and sent_back > 0:
        # Only failures, no passes.
        severity = "red"
    elif raised / (raised + sent_back) >= 0.9:
        severity = "green"
    elif raised / (raised + sent_back) >= 0.7:
        severity = "yellow"
    else:
        severity = "red"

    return _result(cid, label, severity, detail, value={"passed": raised, "sent_back": sent_back, "infra": infra_issues})


def check_missing_profiles(snapshot: dict | None = None, repos: list[str] | None = None, gh=None, profiles_dir: Path | None = None) -> list[dict]:
	"""Projects with ready-for-agent tickets but no execution profile will never dispatch.
	This check surfaces those projects so profiles can be created and dispatch turned on.
	Uses `ticket_agents.ready_elsewhere()` to find projects with unclaimed, unblocked,
	non-pinned ready-for-agent tickets, then checks if each has a profile."""
	if snapshot is None:
		import ticket_agents
		repos = repos or ticket_agents.board_repos()
		if not repos:
			return []
		gh = gh or ticket_agents._gh
		snapshot = ticket_agents.collect(repos, gh=gh)

	import ticket_agents
	import project_profile

	ready = ticket_agents.ready_elsewhere(snapshot)  # {repo: count}
	results = []
	for repo, count in sorted(ready.items()):
		profile = project_profile.load_profile(repo, directory=profiles_dir)
		if profile is not None:
			continue  # profile exists, nothing to report

		cid = f"profile:missing:{repo}"
		label = repo
		detail = f"{count} ready-for-agent ticket(s) waiting to dispatch; no execution profile in config/projects/ — pipeline will not attempt these tickets until the profile is created and dispatch is switched on"
		results.append(_result(cid, label, "red", detail, value=count))

	return results


def check_unrunnable_profiles(profiles_dir: Path | None = None) -> list[dict]:
	"""Profiles with dispatch on but no machines listed: none of their tickets can ever run. One line each, here, instead
	of the scan logging "no suitable machine" for every ticket every hour (P6, 2026-10-21)."""
	import project_profile
	out = []
	for repo in project_profile.unrunnable_repos(directory=profiles_dir):
		name = repo.split("/")[-1]
		out.append(_result(f"profile:no-machines:{repo}", f"{name}: not set up for agents", "yellow",
		                   f"dispatch is on but config/projects/{name}.json lists no machines, so the pipeline never runs this "
		                   f"project's tickets. Add the machines that can build it, or switch dispatch off."))
	return out


# ── parallel dispatch: keeping up with the queue ───────────────────────────

_GUARD_MARKERS = ("disk ", "GitHub request budget", "circuit breaker tripped", "lacks tools")


def _classify_stall_reason(refusals: list[str]) -> str:
	"""Classify why a ticket cannot be dispatched based on refusal reasons from the guards."""
	if any(any(m in r for m in _GUARD_MARKERS) for r in refusals):
		return "guard refusal"
	if not refusals or any(" is full:" in r for r in refusals):
		return "no suitable machine"
	return "nothing eligible"


def evaluate_parallel_dispatch(settings: dict, pools: dict[str, list], inflight: dict[str, int],
                               local_base: int, select_for_profile) -> tuple[str, str]:
	"""(severity, detail) for the parallel dispatch queue. Evaluation order:
	1. Parallel dispatch is off -> green
	2. All slots are in use -> green
	3. Nothing waiting -> green
	4. Repos at their per-project limit -> yellow
	5. No suitable machine available -> yellow
	6. Ready ticket and idle slot -> green
	Pools maps repo -> list of ready tickets. Inflight maps repo -> count of running tickets.
	select_for_profile(profile, settings, taken, local_base, refusals) -> machine or None."""
	cid, label = "dispatch:parallel", "Parallel dispatch keeping up"

	if not settings.get("parallel"):
		return "green", "parallel dispatch is off"

	total_inflight = sum(inflight.values())
	max_total = settings.get("max_total", 2)
	if total_inflight >= max_total:
		return "green", f"{total_inflight} of {max_total} slots in use"

	if not any(pools.values()):
		return "green", "nothing waiting"

	waiting_repos = sorted([r for r in pools if pools[r]])
	max_per_project = settings.get("max_per_project", 1)

	at_limit = []
	eligible = []
	for repo in waiting_repos:
		if inflight.get(repo, 0) >= max_per_project:
			at_limit.append(repo)
		else:
			eligible.append(repo)

	if at_limit and not eligible:
		detail = "project at its limit: " + "; ".join(f"{r} ({inflight[r]} of {max_per_project})" for r in at_limit)
		return "yellow", detail

	if not eligible:
		return "green", "idle slot and ready ticket, awaiting the next scan"

	for repo in eligible:
		profile = {"machines": []}
		try:
			import project_profile
			prof = project_profile.load_profile(repo)
			if prof:
				profile = prof
		except Exception:  # noqa: BLE001
			pass

		refusals = []
		machine = select_for_profile(profile, settings, taken={}, local_base=local_base, refusals=refusals)
		if machine is not None:
			return "green", "idle slot and ready ticket, awaiting the next scan"

		reason = _classify_stall_reason(refusals)
		return "yellow", reason

	return "green", "idle slot and ready ticket, awaiting the next scan"


def check_missed_purposes(list_missed=None) -> list[dict]:
    """Tickets that promised a measurable effect and missed it (marvin#304): red until someone decides
    (fix, accept or revert; the diagnosis is on the ticket)."""
    import purpose_metrics as pm
    try:
        missed = (list_missed or (lambda: pm.labelled_issues("G-Eskayo/marvin", pm.MISSED_LABEL)))()
    except Exception as exc:  # noqa: BLE001
        return [_result("purpose:missed", "Purpose metrics", "yellow", f"couldn't read missed purposes: {exc}")]
    return pm.health_findings(missed)  # closed or not: red until the label comes off (accepted, fixed or reverted)


def check_output_contracts() -> list[dict]:
    """Every producer's output gets consumed in time, or it shows here (marvin#305, ADR 0059)."""
    import output_contracts
    return output_contracts.health_findings()


def check_parallel_dispatch() -> dict:
	"""Check if parallel dispatch is keeping up with the queue."""
	cid, label = "dispatch:parallel", "Parallel dispatch keeping up"

	import dispatch_concurrency
	import project_profile as pp

	settings = dispatch_concurrency.load()
	if not settings.get("parallel"):
		return _result(cid, label, "green", "parallel dispatch is off")

	import ticket_pipeline as tp
	import failure_breaker

	repos = [tp.REPO, *pp.runnable_repos()]
	breaker_trips = failure_breaker.tripped()
	repos = [r for r in repos if r not in {t.get("project", tp.REPO) for t in breaker_trips}]

	pools = {r: tp._unclaimed_ready_tickets(repo=r) for r in repos}
	inflight = tp._inflight_by_repo(repos)
	local_base = tp._local_slots_used()

	def select_for_profile_impl(profile, settings, taken=None, local_base=0, refusals=None):
		return tp._select_for_profile(profile if profile else {"machines": list(tp.MARVIN_MACHINES)},
		                               settings, taken=taken, local_base=local_base, refusals=refusals)

	severity, detail = evaluate_parallel_dispatch(settings, pools, inflight, local_base, select_for_profile_impl)
	return _result(cid, label, severity, detail)


TRIGGER_MISS_LOG = Path.home() / ".claude" / "logs" / "trigger-misses.jsonl"
TRIGGER_MISS_WINDOW_HOURS = 24


def check_trigger_coverage(log_path: Path | None = None, now: datetime | None = None) -> dict:
    """Yellow when the dashboard's slow backstop poll found changes no trigger announced
    (logged by the app's reconciler): a place state changes that has no trigger yet."""
    cid, label = "triggers:missed", "Dashboard triggers cover every change"
    log_path = log_path or TRIGGER_MISS_LOG
    now = now or _now()
    cutoff = now - timedelta(hours=TRIGGER_MISS_WINDOW_HOURS)
    misses = []
    try:
        lines = log_path.read_text().splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            m = json.loads(line)
            if datetime.fromisoformat(m["at"]) >= cutoff:
                misses.append(m)
        except (ValueError, KeyError, TypeError):
            continue
    if not misses:
        return _result(cid, label, "green", f"no unannounced changes in {TRIGGER_MISS_WINDOW_HOURS}h")
    where = ", ".join(sorted({f"{m['topic']}:{m['key']}" for m in misses}))
    return _result(cid, label, "yellow", f"{len(misses)} change(s) found by polling that no trigger announced ({where})", value=len(misses))


# ── sync / parity health (both machines, measured in time) ───────────────

# Drift is normal for a few minutes between sync cycles, so staleness is judged
# by the AGE of the oldest commit a machine is missing (or hasn't pushed), not
# by a raw commit count.
SYNC_YELLOW_AFTER_HOURS = 2
SYNC_RED_AFTER_HOURS = 24

_REPO_STATE_BODY = r'''
cd "$HOME/$REPO_REL" 2>/dev/null || { echo "fetch_ok=0"; echo "head="; exit 0; }
if [ "$FETCH" = 1 ]; then git fetch -q origin >/dev/null 2>&1 && echo "fetch_ok=1" || echo "fetch_ok=0"; fi
echo "head=$(git rev-parse --short HEAD 2>/dev/null)"
git rev-parse -q --verify origin/main >/dev/null 2>&1 && echo "origin_ok=1" || echo "origin_ok=0"
echo "stashes=$(git stash list 2>/dev/null | wc -l | tr -d ' ')"
# Extract tracked files from stash@{0}
if git rev-parse stash@{0} >/dev/null 2>&1; then
  tracked=$(git diff-tree --no-commit-id --name-only -r stash@{0}^..stash@{0} 2>/dev/null | tr '\n' '|')
  untracked=$(git ls-tree -r --name-only stash@{0}^3 2>/dev/null | tr '\n' '|')
  echo "stash_files=${tracked}${untracked}"
else
  echo "stash_files="
fi
echo "conflicts=$(git status --porcelain 2>/dev/null | grep -cE '^(UU|AA|DD) ')"
echo "behind=$(git rev-list --count HEAD..origin/main 2>/dev/null)"
# --first-parent: when each change LANDED on main (the merge commit), not when its branch commits were written; a PR
# whose commits are days old must not read as "days behind" in the minutes before the next sync pulls it (marvin#458).
echo "behind_oldest_ts=$(git log --first-parent --format=%ct HEAD..origin/main 2>/dev/null | tail -1)"
echo "ahead=$(git rev-list --count origin/main..HEAD 2>/dev/null)"
echo "ahead_oldest_ts=$(git log --format=%ct origin/main..HEAD 2>/dev/null | tail -1)"
'''


def repo_state_script(rel_path: str, fetch: bool = True) -> str:
    """The one script that reads a repo's sync state. Run as-is locally or piped
    to `ssh host bash -s`, so both machines are judged by identical logic.
    fetch=False reads origin/main as the last fetch left it: no network (the
    ticket pipeline's stale-code guard, failure_breaker.code_freshness)."""
    return f"REPO_REL={shlex.quote(rel_path)}\nFETCH={1 if fetch else 0}\n" + _REPO_STATE_BODY


def parse_repo_state(text: str) -> dict:
    raw = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)

    def num(key):
        v = raw.get(key, "").strip()
        return int(v) if v.isdigit() else None

    # Parse stash_files from pipe-delimited list, filtering empty strings
    stash_files_str = raw.get("stash_files", "").strip()
    stash_files = [f for f in stash_files_str.split("|") if f]

    return {
        "head": raw.get("head", "").strip(),
        "stashes": num("stashes") or 0,
        "stash_files": stash_files,
        "conflicts": num("conflicts") or 0,
        "fetch_ok": raw.get("fetch_ok", "0").strip() == "1",
        "origin_ok": raw.get("origin_ok", "0").strip() == "1",
        "behind": num("behind") or 0,
        "behind_oldest_ts": num("behind_oldest_ts"),
        "ahead": num("ahead") or 0,
        "ahead_oldest_ts": num("ahead_oldest_ts"),
    }


_SEV_RANK = {"green": 0, "yellow": 1, "red": 2}


def evaluate_repo_sync(state: dict, now: datetime) -> tuple[str, str, int | None]:
    """(severity, detail, value) for one repo on one machine. Reports the worst
    condition found; a failed fetch is yellow, never silently green."""
    findings: list[tuple[str, str]] = []

    def age_finding(count, oldest_ts, noun):
        if not count or oldest_ts is None:
            return
        hours = (now - datetime.fromtimestamp(oldest_ts, tz=timezone.utc)).total_seconds() / 3600
        sev = "red" if hours >= SYNC_RED_AFTER_HOURS else "yellow" if hours >= SYNC_YELLOW_AFTER_HOURS else "green"
        if sev != "green":
            findings.append((sev, f"{count} commit(s) {noun}, oldest {hours:.0f}h ago"))

    if state["conflicts"]:
        findings.append(("red", "unresolved merge conflict in working tree"))
    if state["stashes"]:
        files = state.get("stash_files", [])
        if files:
            files_str = ", ".join(files[:5])
            if len(files) > 5:
                files_str += f" + {len(files) - 5} more"
            msg = f"{state['stashes']} stash(es) block code-sync -- Affected files: {files_str}"
        else:
            msg = f"{state['stashes']} stash(es) block code-sync"
        findings.append(("red", msg))
    if not state["fetch_ok"]:
        findings.append(("yellow", "git fetch failed -- cannot verify convergence"))
    age_finding(state["behind"], state["behind_oldest_ts"], "behind origin")
    age_finding(state["ahead"], state["ahead_oldest_ts"], "not yet pushed")

    if not findings:
        return "green", f"converged with origin ({state['head'] or '?'}), clean", state["stashes"]
    worst = max(findings, key=lambda f: _SEV_RANK[f[0]])[0]
    return worst, "; ".join(d for _, d in findings), state["stashes"] or None


def _run_repo_state(target: str | None, rel_path: str, fetch: bool = True) -> str:
    """target None = this machine, else an ssh host."""
    script = repo_state_script(rel_path, fetch)
    cmd = ["bash", "-s"] if target is None else ["ssh", *SSH_OPTS, target, "bash -s"]
    proc = subprocess.run(cmd, input=script, capture_output=True, text=True, timeout=60)
    return proc.stdout


def check_repo_sync_everywhere(reachability: dict[str, str], runner=_run_repo_state) -> list[dict]:
    """Sync health of every synced repo on this machine AND every remote Mac.
    `reachability` maps machine:<id> -> severity from the reachability check:
    an asleep device is reported asleep (neutral), any other unreachable device
    is yellow ('cannot verify'), never skipped. Pull-only nodes (mac-mini-2012)
    get lib/mirror_health.py's row instead: this probe re-runs the remote's own
    fetch, which on the box is the very path that broke (marvin#910)."""
    results = []
    me = machine_profile.registry_id()
    devices = [(me, None, "local")] + [
        (dev, info.get("tailscale_hostname"), reachability.get(f"machine:{dev}", "yellow"))
        for dev, info in machine_profile.remote_macs().items()
    ]
    for display_name, rel in SYNCED_REPOS.items():
        for dev, host, reach in devices:
            cid = f"repo:sync:{display_name}@{dev}"
            label = f"{display_name} sync -- {dev}"
            if reach == "asleep":
                results.append(_result(cid, label, "asleep", "cannot check while the machine is asleep"))
                continue
            if reach not in ("local", "green"):
                results.append(_result(cid, label, "yellow", f"machine unreachable ({reach}) -- sync state unverifiable"))
                continue
            try:
                state = parse_repo_state(runner(host, rel))
            except Exception as exc:  # ssh/git failure: surface it, don't skip silently
                results.append(_result(cid, label, "yellow", f"could not read sync state: {str(exc)[:120]}"))
                continue
            sev, detail, value = evaluate_repo_sync(state, _now())
            # Downgrade stash severity for remote machines: they don't block local sync
            if sev == "red" and reach != "local" and state["stashes"] and not state["conflicts"]:
                sev = "yellow"
            results.append(_result(cid, label, sev, detail, value=value, machine=dev,
                                 tolerance_s=SYNC_RED_AFTER_HOURS * 3600))
    return results


# ── per-machine state that silently rots: dashboard build + GitHub credential ──

# macOS ps has no `etimes` (seconds), so asking for it printed an error and nothing: Health said "webhook-server is not
# running" on both Macs while it served (pipeline review 2026-10-21, F14). `etime` is [[dd-]hh:]mm:ss on every ps;
# this turns it into seconds.
_ETIME_AWK = r'''{s=$1; d=0; if (index(s, "-")) {split(s, a, "-"); d=a[1]; s=a[2]} n=split(s, t, ":"); e=0; for (i=1; i<=n; i++) e=e*60+t[i]; print d*86400+e}'''

# One script, run locally or piped over ssh, so every machine is judged by the same
# logic. Absolute paths throughout (launchd/ssh PATHs omit /opt/homebrew/bin).
_MACHINE_STATE_SCRIPT = r'''
APP="/Applications/MARVIN.app/Contents/Resources/app.asar"
if [ -f "$APP" ]; then echo "app_built_ts=$(stat -f %m "$APP")"; else echo "app_built_ts="; fi
git -C "$HOME/.agents" fetch -q origin >/dev/null 2>&1
echo "dashboard_commit_ts=$(git -C "$HOME/.agents" log -1 --format=%ct origin/main -- dashboard/src dashboard/electron dashboard/index.html dashboard/package.json dashboard/package-lock.json dashboard/electron.vite.config.js dashboard/tailwind.config.js dashboard/postcss.config.js dashboard/resources 2>/dev/null)"
echo "webhook_commit_ts=$(git -C "$HOME/.agents" log -1 --format=%ct origin/main -- dashboard/webhook-server dashboard/electron/main 2>/dev/null)"
WEBHOOK_PID=$(/bin/launchctl list 2>/dev/null | /usr/bin/awk '$3 ~ /com\.marvin\.dashboard-webhook/ {print $1}')
if [ -n "$WEBHOOK_PID" ] && [ "$WEBHOOK_PID" != "-" ] && [ "$WEBHOOK_PID" -gt 0 ] 2>/dev/null; then
  ELAPSED=$(/bin/ps -o etime= -p "$WEBHOOK_PID" 2>/dev/null | /usr/bin/awk '__ETIME_AWK__')
  if [ -n "$ELAPSED" ] && [ "$ELAPSED" -gt 0 ] 2>/dev/null; then
    echo "webhook_server_start_ts=$(($(date +%s) - ELAPSED))"
  else echo "webhook_server_start_ts="
  fi
else echo "webhook_server_start_ts="
fi
TOK="$HOME/.claude/.gh-token"
if [ -s "$TOK" ]; then
  if GH_TOKEN="$(tr -d '[:space:]' < "$TOK")" /opt/homebrew/bin/gh api user --jq .login >/dev/null 2>&1; then echo "gh_token=ok"; else echo "gh_token=invalid"; fi
else echo "gh_token=missing"; fi
if /usr/bin/pgrep -x DesktopLive >/dev/null 2>&1; then echo "desktoplive=running"; else echo "desktoplive=stopped"; fi
# label:pid:last-exit for every MARVIN job (com.giles.* is the tidy agent), so a job failing on a machine health-check doesn't run on is still seen
echo "job_exits=$(/bin/launchctl list 2>/dev/null | /usr/bin/awk '$3 ~ /^com\.(marvin|giles)\./ {printf "%s:%s:%s,", $3, $1, $2}')"
echo "jobs=$(/bin/launchctl list 2>/dev/null | /usr/bin/awk '{print $3}' | /usr/bin/grep '^com\.marvin\.' | /usr/bin/sed 's/^com\.marvin\.//' | /usr/bin/sort | /usr/bin/tr '\n' ',')"
/bin/df -k "$HOME" | /usr/bin/awk 'NR==2 {print "disk_total_kb=" $2; print "disk_free_kb=" $4}'
WT="$HOME/.agents-pipeline-worktrees"
if [ -d "$WT" ]; then echo "worktrees_kb=$(/usr/bin/du -sk "$WT" 2>/dev/null | /usr/bin/cut -f1)"; echo "worktrees_n=$(/bin/ls -1 "$WT" | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; fi
LEDGER="$HOME/.claude/logs/disk-ledger.jsonl"
if [ -f "$LEDGER" ]; then echo "disk_ledger=$(tail -14 "$LEDGER" | /usr/bin/tr '\n' '|')"; fi
# marvin#765: what the disk triggers freed (one JSON line each, joined by the unit separator, which JSON never holds
# unescaped and str.splitlines doesn't split on), and this Mac's free space at the previous check, remembered here so "used since the last check" is per Mac.
TRIG="$HOME/.claude/logs/disk-triggers.jsonl"
if [ -f "$TRIG" ]; then echo "disk_triggers=$(tail -300 "$TRIG" | /usr/bin/tr '\n' '\037')"; fi
LASTCHK="$HOME/.claude/logs/disk-last-check"
if [ -f "$LASTCHK" ]; then echo "disk_last_check=$(cat "$LASTCHK")"; fi
/bin/df -k "$HOME" | /usr/bin/awk -v t="$(date +%s)" 'NR==2 {print t " " $4}' > "$LASTCHK" 2>/dev/null
# marvin#845: the kernel's memory pressure level, what the memory guard holds back and what it refused/resumed today
MG="$HOME/.agents/lib/memory_guard.py"
if [ -f "$MG" ]; then echo "memory_guard=$("$HOME/.agents/venv/bin/python" "$MG" status 2>/dev/null | /usr/bin/tail -1)"; fi
'''.replace("__ETIME_AWK__", _ETIME_AWK) + swap_growth.SCRIPT


# Which machine is meant to run each com.marvin.* launchd job: "both", "mini" (the primary automation host, ADR 0032,
# 0033) or "laptop" (only where Gil sits). Derived from lib/job_catalog.py, which also says what each job is for; edit
# it there. A loaded job that is not listed is reported as unplaced, so a new job cannot silently run on one machine.
import job_catalog as _job_catalog  # noqa: E402

JOB_PLACEMENT = {n: j["machine"] for n, j in _job_catalog.JOBS.items()
                 if j.get("label", f"com.marvin.{n}").startswith("com.marvin.") and j["machine"] != "none"}


def evaluate_job_placement(jobs: list[str], role: str) -> tuple[str, str]:
    """role: "mini" or "laptop". (severity, detail) comparing the loaded jobs with JOB_PLACEMENT."""
    loaded = set(jobs)
    missing = sorted(j for j, where in JOB_PLACEMENT.items() if where in ("both", role) and j not in loaded)
    extra = sorted(j for j in loaded if JOB_PLACEMENT.get(j) not in (None, "both", role))
    unplaced = sorted(j for j in loaded if j not in JOB_PLACEMENT)
    parts = []
    if missing:
        parts.append("missing: " + ", ".join(missing))
    if extra:
        parts.append("running here but meant for the other machine: " + ", ".join(extra))
    if unplaced:
        parts.append("not in the placement table: " + ", ".join(unplaced))
    if not parts:
        return "green", f"all {len([j for j, w in JOB_PLACEMENT.items() if w in ('both', role)])} jobs meant for this machine are loaded, none stray"
    return "yellow", "; ".join(parts)


def _parse_last_check(v: str) -> tuple[int, int] | None:
    parts = v.split()
    return (int(parts[0]), int(parts[1])) if len(parts) == 2 and all(p.isdigit() for p in parts) else None


def parse_machine_state(text: str) -> dict:
    raw = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)

    def num(key):
        v = raw.get(key, "").strip()
        return int(v) if v.isdigit() else None

    # Parse disk-ledger entries (pipe-separated JSON lines)
    disk_ledger = []
    ledger_raw = raw.get("disk_ledger", "").strip()
    if ledger_raw:
        for entry_str in ledger_raw.split("|"):
            if entry_str.strip():
                try:
                    disk_ledger.append(json.loads(entry_str))
                except (json.JSONDecodeError, ValueError):
                    pass

    return {"app_built_ts": num("app_built_ts"), "dashboard_commit_ts": num("dashboard_commit_ts"),
            "webhook_server_start_ts": num("webhook_server_start_ts"), "webhook_commit_ts": num("webhook_commit_ts"),
            "gh_token": raw.get("gh_token", "").strip(),
            "desktoplive": raw.get("desktoplive", "").strip(),
            "disk_free_kb": num("disk_free_kb"), "disk_total_kb": num("disk_total_kb"),
            "worktrees_kb": num("worktrees_kb"), "worktrees_n": num("worktrees_n"),
            "disk_ledger": disk_ledger,
            "disk_triggers": [l for l in raw.get("disk_triggers", "").strip().split("\x1f") if l.strip()],
            "disk_last_check": _parse_last_check(raw.get("disk_last_check", "")),
            "jobs": [j for j in raw.get("jobs", "").strip().split(",") if j],
            "job_exits": _parse_job_exits(raw.get("job_exits", "")),
            "memory_guard": _parse_memory_guard(raw.get("memory_guard", "")),
            **swap_growth.parse(text)}   # marvin#1788: swap, its last readings, swapfiles, top RSS, Ollama's clients


def _parse_memory_guard(text: str) -> dict | None:
    """memory_guard.py status's one JSON line, or None when it is missing or unreadable (then no card)."""
    try:
        v = json.loads(text.strip())
    except (ValueError, TypeError):
        return None
    return v if isinstance(v, dict) else None


def _parse_job_exits(text: str) -> list[tuple[str, int | None, int]]:
    """'label:pid:status,...' from `launchctl list` -> [(label, pid or None, last exit status)]."""
    out = []
    for item in text.strip().split(","):
        parts = item.rsplit(":", 2)
        if len(parts) != 3:
            continue
        label, pid, status = parts
        try:
            out.append((label, int(pid) if pid.isdigit() else None, int(status)))
        except ValueError:
            continue
    return out


# Free-space thresholds (share of the disk). Found 2026-10-06: the mac-mini at 6% free; below ~10% macOS
# evicts iCloud files aggressively, and background jobs then block reading them.
DISK_YELLOW_BELOW_PCT = 20
DISK_RED_BELOW_PCT = 10


# marvin#1556: within this much of the dispatch floor, one more build (or a merge-gate leak) stops the Mac taking work.
BUILD_FLOOR_MARGIN_GB = 5


def _dispatch_min_disk_gb() -> float:
    try:
        import dispatch_concurrency
        return float(dispatch_concurrency.load()["guards"]["min_disk_gb"])
    except Exception:
        return 15.0


def build_floor_check(free_kb: float | None, min_disk_gb: float | None = None) -> tuple[str, str] | None:
    """(severity, detail) for free space against dispatch's floor (guards.min_disk_gb), or None with no reading.

    Measured as dispatch measures it (decimal GB, ticket_pipeline._free_disk_gb), so "red" here is exactly "dispatch
    is refusing this Mac". marvin#1556: on 2026-12-03 the Mini sat below it for ~7.5 h and nothing said so.
    """
    if free_kb is None:
        return None
    floor = _dispatch_min_disk_gb() if min_disk_gb is None else float(min_disk_gb)
    free_gb = free_kb * 1024 / 1e9
    if free_gb < floor:
        return ("red", f"{free_gb:.0f} GB free, under dispatch's {floor:g} GB floor: this Mac takes no tickets until space is freed"
                       " -- check $TMPDIR/mr-merge-gate-* and local Time Machine snapshots (tmutil listlocalsnapshots /)")
    if free_gb < floor + BUILD_FLOOR_MARGIN_GB:
        return ("yellow", f"{free_gb:.0f} GB free, within {BUILD_FLOOR_MARGIN_GB} GB of dispatch's {floor:g} GB floor: one more build could stop this Mac taking tickets")
    return ("green", f"{free_gb:.0f} GB free, above dispatch's {floor:g} GB floor")


def headroom_detail_with_growth(detail: str, ledger: list[dict]) -> str:
    """The forecast plus the week's top 3 growing categories (ticket 1574), so a shrinking disk names its cause."""
    try:
        import disk_categories as dc
        grew = dc.what_grew(ledger, (ledger[-1] or {}).get("device"))
    except Exception:  # noqa: BLE001 - the growth line never costs the forecast
        return detail
    if not grew:
        return detail
    label = lambda k: dc.CATEGORY_INFO.get(k, {}).get("label", k)  # noqa: E731
    return detail + "; grew this week: " + ", ".join(f"{label(k)} +{kb / 1048576:.1f} GB" for k, kb in grew)


def forecast_days_to_critical(ledger: list[dict], critical_kb: int = 15 * 1048576) -> tuple[str, float, str] | None:
    """Linear-regress free KB over ledger entries, forecast days until critical.

    Returns (severity, days_forecast, detail) or None if insufficient history.
    Green ≥30d; yellow <30d with expansion warning; red <7d.
    """
    if not ledger or len(ledger) < 2:
        return None

    import statistics

    # Extract (timestamp_days_since_epoch, free_kb) tuples
    points = []
    for entry in sorted(ledger, key=lambda e: e.get("date", "")):
        try:
            free_kb = entry.get("free_kb")
            if free_kb is not None:
                points.append(free_kb)
        except (KeyError, TypeError):
            pass

    if len(points) < 2:
        return None

    # Linear regression: least-squares fit of free_kb over day index
    n = len(points)
    x = list(range(n))  # day index 0..n-1
    y = points

    x_mean = statistics.mean(x)
    y_mean = statistics.mean(y)

    numerator = sum((x[i] - x_mean) * (y[i] - y_mean) for i in range(n))
    denominator = sum((x[i] - x_mean) ** 2 for i in range(n))

    if denominator == 0:
        return None

    slope = numerator / denominator
    intercept = y_mean - slope * x_mean

    # If slope >= 0, we're gaining or flat -- no forecast needed
    if slope >= 0:
        return ("green", float("inf"), f"{points[-1] / 1048576:.0f} GiB free (stable or growing)")

    # Forecast: how many days from today (index n-1) until free_kb reaches critical?
    # free_kb = slope * day_index + intercept
    # critical_kb = slope * day_index_critical + intercept
    # day_index_critical = (critical_kb - intercept) / slope
    # days_forward = day_index_critical - (n - 1)

    current_free = points[-1]
    if current_free <= critical_kb:
        days_forecast = 0.0  # Already critical
    else:
        day_index_critical = (critical_kb - intercept) / slope
        days_forecast = max(0.0, day_index_critical - (n - 1))

    sev = "red" if days_forecast < 7 else "yellow" if days_forecast < 30 else "green"
    detail = f"{days_forecast:.0f}d forecast to 15 GiB threshold"
    if sev != "green":
        detail += " -- see docs/plans/storage-and-distribution-2026-10-06.md item E2 (external SSD)"

    return (sev, days_forecast, detail)


def memory_pressure(mg: dict | None) -> tuple[str, str] | None:
    """(severity, detail) for the memory:pressure card from memory_guard.py status (marvin#845), or None.
    Red at critical, yellow at warn or when work still waits at normal (the notification should have started it)."""
    if not mg or not mg.get("level"):
        return None
    level, waiting = mg["level"], [str(w) for w in mg.get("waiting") or []]
    sev = "red" if level == "critical" else "yellow" if level == "warn" or waiting else "green"
    swap = mg.get("swap_used")
    parts = [f"Pressure {level}" + (f", {swap / 2**30:.1f} GB of swap in use" if swap else "")]
    if waiting:
        parts.append(f"{len(waiting)} waiting: {', '.join(waiting[:5])}" + (" ..." if len(waiting) > 5 else ""))
    refused, resumed = len(mg.get("refused_24h") or []), int(mg.get("resumed_24h") or 0)
    if refused or resumed:
        parts.append(f"{refused} refused and {resumed} resumed in 24 h")
    parts.append("nothing was stopped to make room" if refused or waiting else "new helpers start")
    detail = "; ".join(parts)
    if sev == "yellow" and level == "normal":
        detail += " -- the queue starts on the next pressure change or finished job; `memory_guard.py drain` starts one now"
    return sev, detail


def evaluate_machine_state(state: dict, now: datetime, min_disk_gb: float | None = None) -> list[tuple[str, str, str]]:
    """[(check_key, severity, detail)] for one machine. The dashboard app is a native
    build that only rebuilds where a merge happened, so it silently drifts behind the
    code (found 2026-10-02: a month behind, routing Approve to the wrong webhook);
    and a GitHub credential can expire without anything noticing."""
    out = []
    built, newest = state["app_built_ts"], state["dashboard_commit_ts"]
    if built is None:
        out.append(("dashboard:build", "yellow", "dashboard app is not installed"))
    elif newest is None or built >= newest:
        out.append(("dashboard:build", "green", "installed app is at least as new as the latest dashboard change"))
    else:
        behind_h = (newest - built) / 3600
        age = (now - datetime.fromtimestamp(built, tz=timezone.utc)).total_seconds() / 86400
        sev = "red" if behind_h >= SYNC_RED_AFTER_HOURS else "yellow" if behind_h >= SYNC_YELLOW_AFTER_HOURS else "green"
        detail = f"installed app built {age:.0f}d ago, {behind_h:.0f}h older than the latest dashboard change -- run dashboard/scripts/rebuild_and_install.sh"
        out.append(("dashboard:build", sev, detail if sev != "green" else "installed app is current"))
    server_start, webhook_newest = state["webhook_server_start_ts"], state["webhook_commit_ts"]
    if webhook_newest is None:
        pass  # no webhook commits, no check
    elif server_start is None:
        out.append(("webhook:build", "yellow", "webhook-server is not running"))
    elif server_start >= webhook_newest:
        out.append(("webhook:build", "green", "webhook-server is at least as new as the latest webhook code change"))
    else:
        behind_h = (webhook_newest - server_start) / 3600
        age = (now - datetime.fromtimestamp(server_start, tz=timezone.utc)).total_seconds() / 86400
        sev = "red" if behind_h >= SYNC_RED_AFTER_HOURS else "yellow" if behind_h >= SYNC_YELLOW_AFTER_HOURS else "green"
        detail = f"webhook-server started {age:.0f}d ago, {behind_h:.0f}h older than the latest webhook code change -- run launchctl kickstart -k gui/$(id -u)/com.marvin.dashboard-webhook"
        out.append(("webhook:build", sev, detail if sev != "green" else "webhook-server is current"))
    tok = state["gh_token"]
    if tok == "ok":
        out.append(("auth:gh", "green", "shared GitHub token (~/.claude/.gh-token) authenticates"))
    elif tok == "invalid":
        out.append(("auth:gh", "red", "shared GitHub token is INVALID -- dashboard merges and ticket-pipeline gh/git calls on this machine will fail"))
    else:
        out.append(("auth:gh", "yellow", "no ~/.claude/.gh-token on this machine"))
    live = state.get("desktoplive")
    if live == "running":
        out.append(("desktoplive:running", "green", "the desktop brain-map background is running"))
    elif live:
        out.append(("desktoplive:running", "yellow", "the desktop brain-map background (DesktopLive) is not running"))
    free, total = state.get("disk_free_kb"), state.get("disk_total_kb")
    if free is not None and total:
        pct = 100 * free / total
        sev = "red" if pct < DISK_RED_BELOW_PCT else "yellow" if pct < DISK_YELLOW_BELOW_PCT else "green"
        detail = f"{free / 1048576:.0f} GiB free of {total / 1048576:.0f} ({pct:.0f}%)"
        if state.get("worktrees_kb") is not None:
            detail += f"; {state.get('worktrees_n') or 0} pipeline worktrees use {state['worktrees_kb'] / 1048576:.1f} GiB"
        if sev != "green":
            detail += " -- check ~/.claude/logs/mr-pipeline-sweep.md and docs/plans/storage-and-distribution-2026-10-06.md"
        out.append(("disk:space", sev, detail))
        floor = build_floor_check(free, min_disk_gb)
        if floor:
            out.append(("disk:build-floor", *floor))
    activity = disk_activity(state, now)
    if activity:
        out.append(("disk:activity", *activity))
    ledger = state.get("disk_ledger")
    if ledger:
        forecast = forecast_days_to_critical(ledger, critical_kb=15 * 1048576)
        if forecast:
            sev, days, detail = forecast
            out.append(("disk:headroom", sev, headroom_detail_with_growth(detail, ledger)))
    memory = memory_pressure(state.get("memory_guard"))
    if memory:
        out.append(("memory:pressure", *memory))
    swap = swap_growth.evaluate(state, now)
    if swap:
        out.append(("memory:swap-growth", *swap))
    if state.get("job_exits"):
        # A running job's status is its previous instance's (a KeepAlive restart shows -15), so only idle jobs count.
        failed = [(label, status) for label, pid, status in state["job_exits"] if pid is None and status != 0]
        if failed:
            out.append(("jobs:exit", "red", "last run failed: " + ", ".join(f"{label} (exit {status})" for label, status in failed)
                        + " -- read the job's log on this machine (tidy-agent: ~/.claude/logs/tidy-agent-error.log)"))
        else:
            out.append(("jobs:exit", "green", f"all {len(state['job_exits'])} scheduled jobs last exited cleanly or are running"))
    if state.get("jobs"):
        role = "laptop" if "macbook" in state.get("_device", "") else "mini"
        sev, detail = evaluate_job_placement(state["jobs"], role)
        out.append(("jobs:placement", sev, detail))
    return out


_TRIGGER_LABELS = {"preflight": "pre-flight", "after-merge": "after merge", "download-cache": "download cache",
                   "aerial-watch": "aerial watch"}


def disk_activity(state: dict, now: datetime) -> tuple[str, str] | None:
    """(severity, detail) for one Mac's disk:activity card (marvin#765): what work wrote since the previous check
    (the fall in free space plus what the triggers gave back meanwhile), what each trigger freed, and the last 24 h.
    Yellow when a pre-flight refused work for space in the last 24 h; None without a free-space reading."""
    free_kb = state.get("disk_free_kb")
    if free_kb is None:
        return None
    import disk_triggers
    lines = state.get("disk_triggers") or []
    gb = lambda n: f"{n / 2**30:.1f} GB"  # noqa: E731
    day = disk_triggers.summarize(lines, now - timedelta(hours=24))
    last = state.get("disk_last_check")
    if last:
        then = datetime.fromtimestamp(last[0], tz=timezone.utc)
        since = disk_triggers.summarize(lines, then)
        wrote = max(0, (last[1] - free_kb) * 1024 + since["freed_bytes"])
        mins = max(0, int((now - then).total_seconds() // 60))
        ago = f"{mins} min ago" if mins < 120 else f"{mins // 60} h ago"
        parts = ", ".join(f"{_TRIGGER_LABELS.get(t, t)} {gb(n)}" for t, n in sorted(since["by_trigger"].items(),
                                                                                      key=lambda kv: -kv[1]))
        head = f"since the last check ({ago}): work wrote {gb(wrote)}, triggers freed {gb(since['freed_bytes'])}"
        head += f" ({parts})" if parts else ""
    else:
        head = "first reading on this Mac: what work wrote shows from the next check"
    detail = f"{head}; last 24 h: triggers freed {gb(day['freed_bytes'])}"
    if day["refused"]:
        names = sorted(set(day["refused"]))
        detail += f"; refused for space: {', '.join(names[:3])}" + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        return "yellow", detail
    return "green", detail


def _run_machine_state(target: str | None, script: str = _MACHINE_STATE_SCRIPT) -> str:
    cmd = ["bash", "-s"] if target is None else ["ssh", *SSH_OPTS, target, "bash -s"]
    return subprocess.run(cmd, input=script, capture_output=True, text=True, timeout=60).stdout


def _run_errors_remote(host: str) -> list[dict]:
    """The other Mac's recent errors (lib/error_log.py recent --json), over SSH. Raises on any failure so the caller
    can say "can't read", never "no errors"."""
    cmd = ["ssh", *SSH_OPTS, host, "$HOME/.agents/venv/bin/python $HOME/.agents/lib/error_log.py recent --json --hours 24"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    if proc.returncode != 0:
        raise OSError((proc.stderr or proc.stdout).strip()[:200] or f"ssh exit {proc.returncode}")
    data = json.loads(proc.stdout or "[]")
    if not isinstance(data, list):
        raise ValueError("not an error list")
    return data


def _local_errors() -> list[dict]:
    import error_log
    return error_log.recent(hours=24)


def check_recent_errors(reachability: dict[str, str], local=_local_errors, remote=_run_errors_remote,
                        now: datetime | None = None) -> tuple[list[dict], list[dict]]:
    """marvin#422: one "Recent errors" check per Mac (red while an error keeps repeating within the hour, yellow for
    anything in the last day), plus every folded error from both Macs, newest first, for the Health list."""
    import error_log
    now = now or _now()
    me = machine_profile.registry_id()
    devices = [(me, None, "local")] + [(dev, info.get("tailscale_hostname"), reachability.get(f"machine:{dev}", "yellow"))
                                       for dev, info in machine_profile.remote_devices().items()]
    results, groups = [], []
    for dev, host, reach in devices:
        cid, label = f"errors@{dev}", f"Recent errors -- {dev}"
        if reach == "asleep":
            results.append(_result(cid, label, "asleep", "cannot check while the machine is asleep"))
            continue
        if reach not in ("local", "green"):
            results.append(_result(cid, label, "yellow", f"can't read this Mac's errors (unreachable: {reach})"))
            continue
        try:
            mine = local() if host is None else remote(host)
        except Exception as exc:  # noqa: BLE001
            results.append(_result(cid, label, "yellow", f"can't read this Mac's errors: {exc}"))
            continue
        mine = [{**g, "machine": g.get("machine") or dev, "severity": error_log.severity(g, now)} for g in mine if isinstance(g, dict)]
        groups += mine
        if not mine:
            results.append(_result(cid, label, "green", "no errors in the last 24 hours", value=0))
            continue
        sev = "red" if any(g["severity"] == "red" for g in mine) else "yellow"
        top = "; ".join(f"{g['cause']} ({g['source']}, ×{g['count']})" for g in mine[:3])
        results.append(_result(cid, label, sev, f"{len(mine)} kind(s) of error in the last 24 hours: {top}", value=len(mine)))
    groups.sort(key=lambda g: g.get("last_t", ""), reverse=True)
    return results, groups


MACHINE_STATE_LABELS = {
    "dashboard:build": "Dashboard app build", "webhook:build": "Webhook server build", "auth:gh": "GitHub credential",
    "desktoplive:running": "Desktop brain-map background", "jobs:placement": "Scheduled jobs vs. placement",
    "disk:space": "Disk space", "disk:build-floor": "Room to take tickets", "disk:headroom": "Disk headroom forecast", "jobs:exit": "Scheduled jobs' last run",
    "memory:pressure": "Memory pressure", "disk:activity": "Disk writes by work",
    "memory:swap-growth": "Swap growth"}


def check_machine_state_everywhere(reachability: dict[str, str], runner=_run_machine_state) -> list[dict]:
    results = []
    me = machine_profile.registry_id()
    devices = [(me, None, "local")] + [
        (dev, info.get("tailscale_hostname"), reachability.get(f"machine:{dev}", "yellow"))
        for dev, info in machine_profile.remote_macs().items()   # Mac-only state (dashboard, launchd); ADR 0069
    ]
    labels = MACHINE_STATE_LABELS
    for dev, host, reach in devices:
        if reach == "asleep":
            for key, label in labels.items():
                results.append(_result(f"{key}@{dev}", f"{label} -- {dev}", "asleep", "cannot check while the machine is asleep"))
            continue
        if reach not in ("local", "green"):
            for key, label in labels.items():
                results.append(_result(f"{key}@{dev}", f"{label} -- {dev}", "yellow", f"machine unreachable ({reach}) -- unverifiable"))
            continue
        try:
            state = parse_machine_state(runner(host, _MACHINE_STATE_SCRIPT))
        except Exception as exc:
            for key, label in labels.items():
                results.append(_result(f"{key}@{dev}", f"{label} -- {dev}", "yellow", f"could not read machine state: {str(exc)[:100]}"))
            continue
        state["_device"] = dev
        for key, sev, detail in evaluate_machine_state(state, _now()):
            # A key with no label yet shows under its own id instead of failing every card of this machine.
            results.append(_result(f"{key}@{dev}", f"{labels.get(key, key)} -- {dev}", sev, detail, machine=dev))
    return results


# ── machine reachability ─────────────────────────────────────────────────

# How long a laptop may be offline on Tailscale and still read as "asleep"
# (lid closed / carried away) rather than a problem worth looking at.
ASLEEP_MAX_HOURS = 72


def _tailscale_peer(host: str) -> dict | None:
    """Tailscale's own view of one peer: {"online": bool, "last_seen": datetime|None},
    or None if Tailscale can't be asked or doesn't know the host. An *online*
    peer reports a zero LastSeen, which is treated as 'no timestamp'."""
    try:
        proc = subprocess.run([TAILSCALE_BIN, "status", "--json"],
                              capture_output=True, text=True, timeout=10, env=TAILSCALE_ENV)
        if proc.returncode != 0:
            return None
        peers = json.loads(proc.stdout).get("Peer") or {}
    except Exception:
        return None
    want = host.lower()
    for peer in peers.values():
        names = {str(peer.get("HostName", "")).lower(),
                 str(peer.get("DNSName", "")).lower().split(".")[0]}
        if want in names:
            raw = peer.get("LastSeen") or ""
            last_seen = None
            if raw and not raw.startswith("0001-"):
                try:
                    last_seen = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                except ValueError:
                    last_seen = None
            return {"online": bool(peer.get("Online")), "last_seen": last_seen}
    return None


def classify_unreachable(kind: str, peer: dict | None, now: datetime, grace_hours: float = 0.0) -> tuple[str, str]:
    """Severity for a device we could not reach over ssh. 'red' is reserved for
    "needs your immediate attention", so a normal lid-close must not be red.
    A laptop that Tailscale reports OFFLINE recently is `asleep` (neutral);
    online-but-unreachable is a real fault; an always-on desktop being down is
    red; and when Tailscale can't say, a laptop is `yellow` (unknown), never
    silently asleep. Remotely, sleep and a crash look the same -- this is a
    heuristic keyed on device kind + how long it has been gone.

    grace_hours allows always-on devices a grace period: within grace, yellow;
    past grace, red. Clamped to >= 0 to guard against clock skew."""
    if kind != "laptop":
        if grace_hours > 0 and peer is not None:
            last = peer.get("last_seen")
            if last is not None:
                hours = max(0, (now - last).total_seconds() / 3600)
                if hours <= grace_hours:
                    return "yellow", "unreachable (always-on, within grace period)"
        return "red", "unreachable (always-on device)"
    if peer is None:
        return "yellow", "unreachable and cannot tell if it is asleep (Tailscale state unavailable)"
    if peer["online"]:
        return "red", "on the network but not answering ssh"
    last = peer["last_seen"]
    if last is None:
        return "asleep", "offline (lid closed or away); last-seen time unknown"
    hours = (now - last).total_seconds() / 3600
    if hours <= ASLEEP_MAX_HOURS:
        return "asleep", f"offline (lid closed or away) for {hours:.0f}h"
    return "yellow", f"offline for {hours / 24:.0f} days -- longer than a normal lid-close"


def overall_severity(severities: list[str]) -> str:
    """`asleep` is neutral: it never raises the overall status above green. A check that couldn't be measured is
    degraded (yellow): Health can't say it's fine."""
    return "red" if "red" in severities else "yellow" if ("yellow" in severities or UNKNOWN in severities) else "green"


def check_machine_reachability() -> list[dict]:
    results = []
    for device_id, info in machine_profile.remote_devices().items():
        cid = f"machine:{device_id}"
        label = f"Machine: {device_id}"
        host = info.get("tailscale_hostname")
        if not host:
            results.append(_result(cid, label, "yellow", "no tailscale_hostname registered", machine=device_id))
            continue
        try:
            proc = subprocess.run(["ssh", *SSH_OPTS, host, "echo ok"],
                                  capture_output=True, text=True, timeout=8)
            if proc.returncode == 0:
                results.append(_result(cid, label, "green", f"reachable ({host})", machine=device_id))
                continue
            why = proc.stderr.strip()[:200]
        except subprocess.TimeoutExpired:
            why = "timed out"
        severity, detail = classify_unreachable(info.get("kind", "desktop"), _tailscale_peer(host), _now())
        results.append(_result(cid, label, severity, f"{detail} ({host}: {why})", machine=device_id))
    return results


# ── coverage ─────────────────────────────────────────────────────────────

def coverage(results: list[dict]) -> dict:
    """What fraction of real, discovered infrastructure has a check at
    all. Jobs with a plist but no entry in JOB_LOG_PATHS show up as
    explicitly unmonitored rather than silently absent."""
    discovered = discover_launchd_jobs()
    checked_ids = {r["id"] for r in results}
    unmonitored = [j for j in discovered if f"cron:{j}" not in checked_ids]
    n_covered = len(discovered) - len(unmonitored)
    return {
        "known_jobs": discovered,
        "unmonitored_jobs": unmonitored,
        "covered": n_covered,
        "total": len(discovered),
        "fraction": round(n_covered / len(discovered), 2) if discovered else 1.0,
    }


# ── orchestration ────────────────────────────────────────────────────────

# Per-check wall-clock budgets (seconds). The default covers a local check plus a few gh calls; the cross-machine ones get
# room for three Macs, each behind its own 60 s ssh timeout. A check over budget is cut off and reported, and the sweep
# moves on (its thread is a daemon, so a hung ssh can't hold the process open either).
CHECK_BUDGET_S = 60
CROSS_MACHINE_BUDGET_S = 200

# Mapping from check_id prefix to job_name for checks that map 1:1 to a cataloged job (ADR for job_healthy_wiring option A).
# sync:stuck IDs are dynamically generated as sync:stuck:{machine}:{repo}:{action}, so we match by prefix.
CHECK_ID_PREFIX_TO_JOB = {
    "cron:ticket-pipeline": "ticket-pipeline",
    "cron:dashboard-webhook": "dashboard-webhook",
    "cron:dispatch-scan": "dispatch-scan",
    "cron:tidy-agent": "tidy-agent",
    "seal:beta-ingest": "seal-beta-ingest",
    "cron:seal-transcriber": "seal-transcriber",
    "sync:stuck:": "code-sync-push",  # prefix: sync:stuck:{machine}:{repo}:{action}
    "pipeline:stalled": "ticket-pipeline",
    "pipeline:breaker": "ticket-pipeline",
}


def _normalize_result(r: dict) -> dict:
    """Backfill and validate the new schema fields (reason, fix, confidence, tolerance_s, machine) with sane defaults.

    Invalid enum values or types are reported as 'unknown' (same path as 'garbage' handling).
    Applies "red + fix in (None, '', 'none') → yellow" coercion.
    Returns the normalized result dict. Any failure during normalization (e.g., disk read, bad data type)
    becomes an 'unknown' result, never crashes."""
    if not isinstance(r, dict):
        return {}
    r = dict(r)      # never rewrite the caller's row: a cached or module-level dict would gain the prefix again

    try:
        # Backfill defaults for fields that weren't set
        if r.get("reason") is None:
            r["reason"] = r.get("detail", "")

        if r.get("fix") is None:
            r["fix"] = "none"
        elif r["fix"] == "" or r["fix"] == None:  # noqa: E712 (handle both None and empty string)
            r["fix"] = "none"

        if r.get("confidence") is None:
            r["confidence"] = "measured" if r.get("severity") != UNKNOWN else "couldn't measure"

        if r.get("tolerance_s") is None:
            r["tolerance_s"] = STATUS_TOLERANCE_S

        if r.get("machine") is None:
            r["machine"] = machine_profile.registry_id()

        # Validate enum values
        valid_confidences = {"measured", "inferred", "couldn't measure"}
        if r["confidence"] not in valid_confidences:
            # Validation failure: return normalized unknown result
            unknown_r = _unknown(r.get("id", "?"), r.get("label", "?"),
                                f"invalid confidence value: {r['confidence']}")
            return _normalize_result(unknown_r)

        # Validate tolerance_s
        try:
            tol = float(r["tolerance_s"])
            if tol <= 0:
                unknown_r = _unknown(r.get("id", "?"), r.get("label", "?"),
                                    f"invalid tolerance_s: {tol} (must be positive)")
                return _normalize_result(unknown_r)
            r["tolerance_s"] = int(tol) if tol == int(tol) else tol
        except (TypeError, ValueError):
            unknown_r = _unknown(r.get("id", "?"), r.get("label", "?"),
                                f"invalid tolerance_s type: {type(r['tolerance_s']).__name__}")
            return _normalize_result(unknown_r)

        # Apply job_healthy_wiring option A: prepend healthy text to reason if mapped
        check_id = r.get("id", "")
        for prefix, job_name in CHECK_ID_PREFIX_TO_JOB.items():
            if check_id.startswith(prefix):
                try:
                    healthy_text = _job_catalog.JOBS.get(job_name, {}).get("healthy", "")
                    prefix_text = f"healthy means: {healthy_text}. "
                    if healthy_text and not str(r["reason"]).startswith(prefix_text):    # idempotent (tests-first #12)
                        r["reason"] = f"{prefix_text}{r['reason']}"
                except Exception:
                    pass  # job catalog issue; continue without it (NameError if import fails, KeyError/AttributeError/TypeError from catalog data)
                break

        # Apply "red + fix in (None, '', 'none') → yellow" coercion
        if r.get("severity") == "red" and r.get("fix") == "none":
            r["severity"] = "yellow"

        return r
    except Exception as exc:  # noqa: BLE001 -- any failure during normalization becomes unknown
        # Return a normalized unknown result for the error
        try:
            return _result(r.get("id", "?"), r.get("label", "?"), UNKNOWN,
                          f"couldn't normalize result: {type(exc).__name__}: {str(exc)[:160]}",
                          confidence="couldn't measure", machine=machine_profile.registry_id(),
                          tolerance_s=STATUS_TOLERANCE_S, fix="none")
        except Exception:
            # Last-resort fallback if even creating the error result fails
            return {"id": r.get("id", "?"), "label": r.get("label", "?"), "severity": UNKNOWN,
                   "detail": "couldn't normalize result", "reason": "couldn't normalize result",
                   "fix": "none", "confidence": "couldn't measure", "tolerance_s": STATUS_TOLERANCE_S,
                   "machine": "unknown", "checked_at": "", "value": None}


def guarded(check_id: str, label: str, fn, budget_s: float = CHECK_BUDGET_S) -> list[dict]:
    """Run one check so that nothing it does can take the sweep down: an exception, a hang past its budget or a
    malformed return becomes one "couldn't measure" row with the reason, under the check's own id. Good results pass
    through unchanged; None means the check has nothing to report on this machine."""
    box: dict = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 -- any failure of one check is reported, never fatal
            box["error"] = exc

    t = threading.Thread(target=run, name=f"check:{check_id}", daemon=True)
    t.start()
    t.join(budget_s)
    if t.is_alive():
        return [_normalize_result(_unknown(check_id, label, f"timed out after {budget_s:g} s"))]
    if "error" in box:
        exc = box["error"]
        return [_normalize_result(_unknown(check_id, label, f"{type(exc).__name__}: {str(exc)[:160]}"))]
    value = box.get("value")
    if value is None:
        return []
    rows = value if isinstance(value, list) else [value]
    if all(isinstance(r, dict) and r.get("id") and r.get("severity") for r in rows):
        return [_normalize_result(r) for r in rows]
    return [_normalize_result(_unknown(check_id, label, f"the check returned something that isn't a result ({type(value).__name__})"))]


def run_checks(specs) -> list[dict]:
    """specs: [(id, label, fn, budget_s)], run in order, each guarded."""
    results: list[dict] = []
    for check_id, label, fn, budget in specs:
        results += guarded(check_id, label, fn, budget)
    return results


def _cron_job_logs() -> list[dict]:
    cron_state = ch._load_state()
    cron_now = datetime.now().astimezone()
    out = [r for r in (check_cron_job_log(job, cron_state, cron_now) for job in discover_launchd_jobs()) if r]
    ch._save_state(cron_state)
    return out


def check_brief_builder() -> dict:
    """Did the morning brief get built today, and which machine built it?
    Green: brief exists with builder info. Yellow: no brief built yet (may still be pending)."""
    import morning_brief
    cid, label = "brief:builder", "Morning brief builder"
    now = _now()
    day = now.astimezone().strftime("%Y-%m-%d")

    builder_info = morning_brief.builder_of(day)
    if builder_info:
        return _result(cid, label, "green", f"Built by: {builder_info}")

    brief_path = morning_brief.BRIEFS / f"{day}.md"
    if brief_path.exists():
        # Brief exists but no sidecar — shouldn't happen, but we can read it
        return _result(cid, label, "green", "Brief exists (legacy, no builder info)")

    return _result(cid, label, "yellow", "No brief built yet today")


# ── merge service (marvin#762) ───────────────────────────────────────────

# Approvals go to the primary's webhook (the Mac mini) and, when it can't be reached, to this Mac's own
# (dashboard/electron/main/merge_failover.js). This answers the same question the dashboard does on a click: which
# machine takes the next approval. Each probe is one GET with a short timeout: any HTTP answer is "up".
MERGE_PORT = 7878
MERGE_PROBE_TIMEOUT_S = 3
APPROVALS_PATH = HOME / ".claude" / "logs" / "approvals.json"
_WORDS = {"mac": "Mac", "mini": "mini", "macbook": "MacBook", "pro": "Pro", "air": "Air", "studio": "Studio"}


def machine_words(device_id: str | None) -> str:
    """Same as the dashboard's machineLabel(): "mac-mini-1" -> "Mac mini", "macbook-pro-1" -> "MacBook Pro"."""
    if not device_id:
        return "Mac"
    words = re.sub(r"-1$", "", device_id).split("-")
    if not all(w in _WORDS or w.isdigit() for w in words):
        return device_id
    return " ".join(_WORDS.get(w, w) for w in words)


def merge_machines() -> list[dict]:
    """[{id, label, host, here}] in the order the dashboard tries them: the primary (first "desktop" in the registry,
    as device_identity.js picks it), then this Mac. On the primary itself, only itself."""
    registry = machine_profile._load_registry()
    me = machine_profile.registry_id()
    primary = next((i for i, info in registry.items() if (info or {}).get("kind") == "desktop"), None)
    here = {"id": me, "label": machine_words(me), "host": "localhost", "here": True}
    if not primary or primary == me:
        return [here]
    return [{"id": primary, "label": machine_words(primary), "host": registry[primary].get("tailscale_hostname") or primary, "here": False}, here]


def merge_service_reachable(host: str, port: int = MERGE_PORT, timeout: float = MERGE_PROBE_TIMEOUT_S) -> bool:
    import urllib.error
    import urllib.request
    try:
        urllib.request.urlopen(f"http://{host}:{port}/merge-history", timeout=timeout).close()
        return True
    except urllib.error.HTTPError:
        return True  # it answered
    except (OSError, ValueError):
        return False


INTERRUPTED_RETRIES = 3  # approval_ledger.js INTERRUPTED_RETRIES


def _is_waiting(a: dict) -> bool:
    """approval_ledger.js isWaiting: queued, or interrupted on a known Mac and sent fewer than 3 times (#766)."""
    if a.get("outcome") == "queued":
        return True
    return a.get("outcome") == "interrupted" and bool(a.get("machine")) and (a.get("attempts") or 0) < INTERRUPTED_RETRIES


def waiting_approvals(path: Path | None = None) -> int:
    """Approvals saved for a retry (dashboard/electron/main/approval_ledger.js): none could take them, or interrupted."""
    try:
        items = json.loads(Path(path or APPROVALS_PATH).read_text()).get("approvals") or []
        return sum(1 for a in items if isinstance(a, dict) and _is_waiting(a))
    except (OSError, ValueError, AttributeError):
        return 0


def merge_service_result(machines: list[dict], waiting: int = 0, reachable=merge_service_reachable) -> dict:
    cid, label = "merge:service", "Merge service reachable"
    def name(m):
        return f"this {m['label']}" if m.get("here") else f"the {m['label']}"
    up, down = None, []
    for m in machines:
        if reachable(m["host"], m.get("port", MERGE_PORT)):
            up = m
            break
        down.append(m)
    saved = f" {waiting} approval{'s' if waiting != 1 else ''} saved, they merge by themselves when one comes back." if waiting else ""
    if up is None:
        why = " and ".join(f"{name(m)}'s merge service isn't running" if m.get("here") else f"{name(m)} is offline" for m in down)
        return _result(cid, label, "red", f"No Mac can merge: {why}.{saved}",
                     fix="bring the primary Mac online, or restart its merge service (launchctl kickstart gui/$(id -u)/com.marvin.dashboard-webhook)",
                     value=None)
    who = name(up)
    who = who[0].upper() + who[1:]
    if down:
        offline = ", ".join(f"{name(m)}" for m in down)
        detail = f"{offline[0].upper()}{offline[1:]} is offline; {name(up)} will merge approvals instead."
    else:
        detail = f"{who} will merge approvals."
    return _result(cid, label, "yellow" if down or waiting else "green", detail + saved, value=up["id"])


def check_merge_service() -> dict:
    return merge_service_result(merge_machines(), waiting_approvals())


def _run_webhook_version(target: str | None = None) -> dict:
    """Run webhook_restart.py --status-json locally (target=None) or on a remote machine (target=hostname).
    Returns the JSON output as a dict. Raises on any failure."""
    if target is None:
        cmd = ["bash", "-c", "$HOME/.agents/venv/bin/python $HOME/.agents/lib/webhook_restart.py --status-json"]
    else:
        cmd = ["ssh", *SSH_OPTS, target, "$HOME/.agents/venv/bin/python $HOME/.agents/lib/webhook_restart.py --status-json"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    if proc.returncode != 0:
        raise OSError((proc.stderr or proc.stdout).strip()[:200] or f"exit {proc.returncode}")
    return json.loads(proc.stdout or "{}")


def merge_server_version_result(machines: list[dict], runner=_run_webhook_version) -> dict:
    """Check webhook-server version on each machine. Pure; testable. Reports when server is behind its code."""
    cid, label = "merge:server-version", "Webhook server code currency"
    def name(m):
        return f"this {m['label']}" if m.get("here") else f"the {m['label']}"

    stale = []
    errors = []
    unverifiable = []
    for m in machines:
        try:
            target = None if m.get("here") else m["host"]
            result = runner(target)
            server_start_ts = result.get("server_start_ts")
            webhook_commit_ts = result.get("webhook_commit_ts")
            merge_inflight = result.get("merge_inflight", False)

            if merge_inflight:
                # Merge in flight; server can't restart safely now
                continue
            if webhook_commit_ts is None or server_start_ts is None:
                unverifiable.append(m)
                continue
            if server_start_ts < webhook_commit_ts:
                stale.append((m, server_start_ts, webhook_commit_ts))
        except Exception as exc:
            errors.append((m, str(exc)[:100]))

    if errors:
        who = ", ".join(f"{name(m)}" for m, _ in errors)
        return _result(cid, label, "yellow", f"Couldn't check on {who} (network or timeout); restart may be delayed there")

    if unverifiable:
        who = ", ".join(f"{name(m)}" for m in unverifiable)
        return _result(cid, label, "yellow", f"Can't verify webhook server currency on {who} (couldn't read timestamps); restart status is unknown")

    if stale:
        machines_str = ", ".join(f"{name(m)}" for m, _, _ in stale)
        behind_hours = max((wct - sst) / 3600 for _, sst, wct in stale)
        return _result(cid, label, "yellow",
                       f"{machines_str} webhook server is {behind_hours:.0f}h behind its code; restart is pending",
                       value=[(m["id"], wct - sst) for m, sst, wct in stale])

    return _result(cid, label, "green", "All webhook servers are current with their code")


def check_merge_server_version() -> dict:
    return merge_server_version_result(merge_machines())


def _cold_drive_check() -> dict | None:
    import cold_drive  # lib/cold_drive.py: the external cold-storage drive (marvin#1420); None on a Mac without one
    return cold_drive.check()


def check_cold_mover_backups() -> dict | None:
    """Check the status of the finished-worktree mover on this Mac (if it owns a cold drive).
    Returns None if this Mac doesn't own a cold drive. Otherwise returns status based on the mover's last run."""
    import cold_drive
    try:
        cfg = cold_drive.load_config()
    except Exception:
        return None
    if not cfg:
        return None
    here = machine_profile.registry_id()
    if cfg.get("host") != here:
        return None
    import cleanup_sweep
    try:
        status_text = cleanup_sweep.MOVER_STATUS_PATH.read_text()
        status = json.loads(status_text)
    except (OSError, ValueError, TypeError):
        return {"severity": "yellow", "detail": "mover status hasn't been written yet"}
    try:
        last_run = datetime.fromisoformat(status.get("timestamp", ""))
        age = _now() - last_run
        if age > timedelta(days=7):
            return {"severity": "yellow", "detail": f"mover hasn't run in {age.days} days"}
    except (ValueError, TypeError):
        pass
    refused = status.get("refused_backups", [])
    if refused:
        detail_lines = [f"{r.get('name')}: {r.get('reason')}" for r in refused[:3]]
        more = f", +{len(refused) - 3} more" if len(refused) > 3 else ""
        return {"severity": "yellow", "detail": f"refused backups: {'; '.join(detail_lines)}{more}"}
    return {"severity": "green", "detail": f"moved {status.get('moved', 0)} worktree(s) in last run"
                                           + _offload_detail()}


def _offload_detail() -> str:
    """The cold offload's last run (marvin#1789): hand-made worktrees, build output, simulators, and df's change."""
    import cold_offload
    return cold_offload.status_summary()


def check_migrations() -> dict:
    """Local machine: status of pending, applied, and failed migrations."""
    cid, label = "migrations:local", "Schema migrations"
    try:
        import migration_runner
        status = migration_runner.status()

        if status.get("failed"):
            detail = f"failed: {', '.join(m['id'] for m in status['failed'][:3])}"
            return _result(cid, label, "red", detail)

        pending_count = len(status.get("pending", []))
        applied_count = len(status.get("applied", []))

        if status.get("changed"):
            return _result(cid, label, "yellow", "changed after applying: "
                           + ", ".join(m["id"] for m in status["changed"][:3]))
        if pending_count:
            return _result(cid, label, "yellow", f"{applied_count} applied, {pending_count} pending")
        last = next((m.get("engine_commit") for m in status.get("applied", []) if m.get("engine_commit")), None)
        return _result(cid, label, "green", f"{applied_count} applied" + (f" (engine {last[:8]})" if last else ""))
    except Exception as exc:  # noqa: BLE001
        return _unknown(cid, label, str(exc))


def check_migrations_everywhere(reachability: dict[str, str]) -> list[dict]:
    """Cross-machine: migration status on each Mac. Yellow if any are pending or failed."""
    results = []

    def _run_on_machine(device_id: str, host: str) -> dict | None:
        if reachability.get(f"machine:{device_id}") == "red":
            return None

        cmd = f"cd ~/.agents && venv/bin/python lib/migration_runner.py status --json"
        try:
            result = subprocess.run(["ssh", *SSH_OPTS, host, cmd], capture_output=True, timeout=30, check=False)
            if result.returncode == 0:
                try:
                    status = json.loads(result.stdout)
                    return {"device": device_id, "status": status}
                except (ValueError, json.JSONDecodeError):
                    return None
        except (subprocess.TimeoutExpired, OSError):
            pass
        return None

    for device_id, label_str in [("mac-mini-1", "Mini"), ("macbook-pro-1", "Laptop")]:
        host_info = machine_profile.remote_devices().get(device_id, {})
        host = host_info.get("tailscale_hostname")

        if not host:
            if device_id == machine_profile.registry_id():
                result = check_migrations()
                results.append({
                    **result,
                    "id": f"migrations:{label_str.lower()}",
                    "label": f"Schema migrations ({label_str})",
                })
            continue

        mig_status = _run_on_machine(device_id, host)
        if mig_status:
            status = mig_status["status"]
            failed = status.get("failed", [])
            pending = status.get("pending", [])
            applied = status.get("applied", [])

            severity = "red" if failed else ("yellow" if pending else "green")
            detail_parts = []
            if failed:
                detail_parts.append(f"failed: {', '.join(m['id'] for m in failed[:2])}")
            if pending:
                detail_parts.append(f"pending: {len(pending)}")
            detail_parts.append(f"applied: {len(applied)}")

            results.append(_result(
                f"migrations:{label_str.lower()}",
                f"Schema migrations ({label_str})",
                severity,
                "; ".join(detail_parts)
            ))
        else:
            results.append(_unknown(
                f"migrations:{label_str.lower()}",
                f"Schema migrations ({label_str})",
                f"couldn't connect to {device_id} or parse response"
            ))

    return results


def _mirror_health():
    import mirror_health  # lib/mirror_health.py: the pull-only node's mirror, read from this Mac (marvin#910)
    return mirror_health


def _check_capture_fresh() -> dict:
    import portfolio_parity      # imported here: it pulls in the portfolio modules, which the rest of the sweep never needs
    return portfolio_parity.check_capture_fresh()


def default_checks(reach: dict[str, str] | None = None, reach_results: list[dict] | None = None) -> list[tuple]:
    """Every check the sweep runs, in the order the Health tab shows them. `reach` maps machine:<id> -> severity from
    the reachability check, which runs first; `reach_results` are its rows, listed where they always appeared."""
    reach = reach or {}
    return [
        ("token", "Auth tokens", check_token_files, CHECK_BUDGET_S),
        ("route:intent-routing-collection", "route.py embedding classifier (ChromaDB)", check_intent_routing_collection, CHECK_BUDGET_S),
        ("model:availability", "Model registry matches what's installed", lambda: check_model_availability(reach), CROSS_MACHINE_BUDGET_S),
        ("dispatch:lock-age", "Local dispatch lock", check_dispatch_lock, CHECK_BUDGET_S),
        ("pipeline:breaker", "Ticket pipeline circuit breaker", lambda: check_pipeline_breaker(reach), CROSS_MACHINE_BUDGET_S),
        ("pipeline:stalled", "Ticket pipeline is starting work", check_pipeline_stalled, CHECK_BUDGET_S),
        ("pipeline:conflict-repair", "Conflict repair is working", check_conflict_repair, CHECK_BUDGET_S),
        ("portfolio:capture-fresh", "Portfolio element captures match the dev site", _check_capture_fresh, CHECK_BUDGET_S),
        ("sync:stuck", "Code sync", lambda: check_sync_stuck(reach), CROSS_MACHINE_BUDGET_S),
        ("sync:union-review", "Code sync: merged lines to check", check_union_merge_review, CHECK_BUDGET_S),
        ("dispatch:parallel", "Parallel dispatch keeping up", check_parallel_dispatch, CHECK_BUDGET_S),
        ("box:lane", "Box build lane", check_box_build_lane, CHECK_BUDGET_S),
        ("purpose:missed", "Purpose metrics", check_missed_purposes, CHECK_BUDGET_S),
        ("freshness:stale-relay", "Stale claims: caught vs leaked", lambda: check_stale_relay(reach), CROSS_MACHINE_BUDGET_S),
        ("parked:overdue", "Parked choices come back when due", check_parked, CHECK_BUDGET_S),
        ("contract", "Output contracts", check_output_contracts, CHECK_BUDGET_S),
        ("profile:missing", "Projects without an execution profile", check_missing_profiles, CHECK_BUDGET_S),
        ("profile:no-machines", "Projects with no machines", check_unrunnable_profiles, CHECK_BUDGET_S),
        ("triggers:missed", "Dashboard triggers cover every change", check_trigger_coverage, CHECK_BUDGET_S),
        ("catalog:fresh", "Project catalog is current", check_catalog_fresh, CHECK_BUDGET_S),
        ("graphify:fresh", "Code graph is current", check_graphify_fresh, CHECK_BUDGET_S),
        ("drive:cold", "Cold drive", _cold_drive_check, CHECK_BUDGET_S),
        ("drive:cold-mover", "Finished worktrees moved to the cold drive", check_cold_mover_backups, CHECK_BUDGET_S),
        ("tickets:project-tags", "Tickets are on their project's board", check_project_tags, CHECK_BUDGET_S),
        ("tickets:hold-revisit", "Hold tickets have revisit dates", check_hold_revisit, CHECK_BUDGET_S),
        ("tickets:conflicts", "Held tickets have no queue-state conflicts", check_label_conflicts, CHECK_BUDGET_S),
        ("github:budget", "GitHub request budget", check_github_budget, CHECK_BUDGET_S),
        ("github:gate", "GitHub calls go through the gate", check_gh_gate, CHECK_BUDGET_S),
        ("main:green", "The main branch passes its tests", check_main_health, CHECK_BUDGET_S),
        ("memory:lint", "Memory links and index are sound", check_memory_lint, CHECK_BUDGET_S),
        ("memory:claims", "Memory doesn't call finished work open", check_memory_claims, CHECK_BUDGET_S),
        ("profile:parity", "Public profile matches everywhere", check_profile_parity, CHECK_BUDGET_S),
        ("features:coverage", "Features shown correctly on all surfaces", check_features_coverage, CHECK_BUDGET_S),
        ("site:published", "The site is published", check_site_published, CHECK_BUDGET_S),
        ("seal:beta-ingest", "Seal Speak beta reports are picked up", check_seal_beta_ingest, CHECK_BUDGET_S),
        ("seal:gpu-pool", "Seal GPU jobs", check_seal_gpu_pool, CHECK_BUDGET_S),
        ("brief:builder", "Morning brief builder", check_brief_builder, CHECK_BUDGET_S),
        ("merge:service", "Merge service reachable", check_merge_service, CROSS_MACHINE_BUDGET_S),
        ("merge:server-version", "Webhook server code currency", check_merge_server_version, CROSS_MACHINE_BUDGET_S),
        ("cron", "Cron job logs", _cron_job_logs, CHECK_BUDGET_S),
        ("machine", "Machine reachability", lambda: list(reach_results or []), CHECK_BUDGET_S),
        ("repo:sync", "Repo sync", lambda: check_repo_sync_everywhere(reach), CROSS_MACHINE_BUDGET_S),
        ("mirror:sync", "Mirror sync on pull-only nodes", lambda: _mirror_health().check_mirror_sync_everywhere(reach),
         CROSS_MACHINE_BUDGET_S),
        ("machine-state", "Machine state", lambda: check_machine_state_everywhere(reach), CROSS_MACHINE_BUDGET_S),
        ("migrations", "Schema migrations", lambda: check_migrations_everywhere(reach), CROSS_MACHINE_BUDGET_S),
    ]


def run_all(checks=None, recent_errors=None) -> dict:
    """One sweep. `checks` / `recent_errors` replace the defaults (tests); the defaults run the reachability check
    first, so the cross-machine checks skip a Mac that is asleep instead of waiting on it."""
    results: list[dict] = []
    if checks is None:
        reach_results = guarded("machine", "Machine reachability", check_machine_reachability, CROSS_MACHINE_BUDGET_S)
        reach = {r["id"]: r["severity"] for r in reach_results}
        results += run_checks(default_checks(reach, reach_results))
        box: dict = {}

        def errors():
            rows, box["groups"] = check_recent_errors(reach)
            return rows

        results += guarded("errors", "Recent errors", errors, CROSS_MACHINE_BUDGET_S)
        recent_errors = box.get("groups", [])
    else:
        results += run_checks(checks)
        recent_errors = recent_errors or []

    cov = coverage(results)
    return {
        "generated_at": _now().isoformat(),
        "overall": overall_severity([r["severity"] for r in results]),
        "coverage": cov,
        "checks": results,
        "recent_errors": recent_errors[:100],
    }


def _own_status_path() -> Path:
    """Where this machine's own sweep goes. On a pull-only node (mac-mini-2012, ADR 0069) health-status.json is the
    Mini's whole-network view, which marvin-observer-feed copies there every 2 minutes for the box's dashboard; the
    box's own sweep (marvin#911) is written beside it as health-status.local.json so the two never overwrite each
    other. If the registry can't be read, a non-Mac takes the local file."""
    try:
        pull_only = machine_profile.pull_only()
    except Exception:  # noqa: BLE001
        pull_only = sys.platform != "darwin"
    return STATUS_PATH.with_name("health-status.local.json") if pull_only else STATUS_PATH


def write_status(status: dict | None = None) -> dict:
    """Written whole or not at all (temp file + rename): a reader never sees half a file."""
    import stamped
    status = status if status is not None else run_all()
    # Stamped (marvin#1223): which Mac made it, and how old it may get (the sweep runs every 15 min; boot_data's 20).
    return stamped.write(_own_status_path(), status, tolerance_s=STATUS_TOLERANCE_S)


# A low disk result is the trigger for the cleanup sweep's rebuildable trims (2026-10-28: macOS's aerial wallpaper
# refilled the Mac mini between daily sweeps and the merge gate refused two Approves). This check already runs on its
# schedule; reacting to its result adds no loop of its own. Only a real measurement counts (an unreachable or asleep
# Mac is never "low"), each Mac at most once per DISK_FIRST_AID_EVERY, through the registered first-aid step.
DISK_FIRST_AID_STEP = "disk-clear-rebuildable"
DISK_FIRST_AID_EVERY = timedelta(hours=1)
DISK_FIRST_AID_STAMP = HOME / ".claude" / "logs" / "disk-first-aid.json"
_MEASURED_DISK = re.compile(r"^(?P<free_gib>\d+) GiB free of (?P<total_gib>\d+) \((?P<percent>\d+)%\)")
WORKTREE_MOVER_FLOOR_GIB = 25
WORKTREE_MOVER_EVERY = timedelta(hours=1)
WORKTREE_MOVER_STAMP = HOME / ".claude" / "logs" / "worktree-mover.json"


def react_to_low_disk(checks: list[dict], run=None, stamp_path: Path | None = None, now: datetime | None = None) -> list[dict]:
    """Run the disk first aid on each Mac whose disk:space result is a measured yellow or red. Never raises."""
    stamp_path = stamp_path or DISK_FIRST_AID_STAMP
    now = now or _now()
    if run is None:
        import purpose_metrics as pm
        run = lambda dev: pm.first_aid_everywhere(DISK_FIRST_AID_STEP, only={dev})  # noqa: E731
    try:
        stamps = json.loads(stamp_path.read_text())
        stamps = stamps if isinstance(stamps, dict) else {}
    except (OSError, ValueError):
        stamps = {}
    out = []
    for r in checks:
        rid = str(r.get("id", ""))
        if not rid.startswith("disk:space@") or r.get("severity") not in ("yellow", "red"):
            continue
        if not _MEASURED_DISK.match(str(r.get("detail") or "")):
            continue
        dev = rid.split("@", 1)[1]
        try:
            last = datetime.fromisoformat(stamps[dev])
            if now - last < DISK_FIRST_AID_EVERY:
                continue
        except (KeyError, TypeError, ValueError):
            pass
        stamps[dev] = now.isoformat()
        try:
            res = run(dev) or []
            ok = all(x.get("ok") for x in res) if res else True
            detail = "; ".join(str(x.get("detail", "")) for x in res)[:300] or "ran"
        except Exception as exc:  # noqa: BLE001 -- first aid failing must not break the health check
            ok, detail = False, f"{type(exc).__name__}: {str(exc)[:200]}"
        out.append({"device": dev, "ok": ok, "detail": detail})
    try:
        stamp_path.parent.mkdir(parents=True, exist_ok=True)
        stamp_path.write_text(json.dumps(stamps))
    except OSError:
        pass
    return out


def react_to_worktree_pileup(checks: list[dict], run=None, stamp_path: Path | None = None, now: datetime | None = None) -> list[dict]:
    """Run the finished-worktree mover on each Mac whose disk has less than WORKTREE_MOVER_FLOOR_GIB free, at most
    once per WORKTREE_MOVER_EVERY. Never raises."""
    stamp_path = stamp_path or WORKTREE_MOVER_STAMP
    now = now or _now()
    if run is None:
        import purpose_metrics as pm
        run = lambda dev: pm.first_aid_everywhere("cold-move-finished-worktrees", only={dev})  # noqa: E731
    try:
        stamps = json.loads(stamp_path.read_text())
        stamps = stamps if isinstance(stamps, dict) else {}
    except (OSError, ValueError):
        stamps = {}
    out = []
    for r in checks:
        rid = str(r.get("id", ""))
        if not rid.startswith("disk:space@") or r.get("severity") not in ("yellow", "red"):
            continue
        m = _MEASURED_DISK.match(str(r.get("detail") or ""))
        if not m:
            continue
        try:
            free_gib = int(m.group("free_gib"))
        except (ValueError, AttributeError):
            continue
        if free_gib >= WORKTREE_MOVER_FLOOR_GIB:
            continue
        dev = rid.split("@", 1)[1]
        try:
            last = datetime.fromisoformat(stamps[dev])
            if now - last < WORKTREE_MOVER_EVERY:
                continue
        except (KeyError, TypeError, ValueError):
            pass
        stamps[dev] = now.isoformat()
        try:
            res = run(dev) or []
            ok = all(x.get("ok") for x in res) if res else True
            detail = "; ".join(str(x.get("detail", "")) for x in res)[:300] or "ran"
        except Exception as exc:  # noqa: BLE001 -- mover failure must not break the health check
            ok, detail = False, f"{type(exc).__name__}: {str(exc)[:200]}"
        out.append({"device": dev, "ok": ok, "detail": detail})
    try:
        stamp_path.parent.mkdir(parents=True, exist_ok=True)
        stamp_path.write_text(json.dumps(stamps))
    except OSError:
        pass
    return out


def react_to_accounts(sweep=None) -> str:
    """marvin#974: on this sweep's schedule (no timer of its own), check every account MARVIN depends on, on every
    machine, write ~/.claude/logs/accounts-status.json and alert once per state change (lib/accounts.py). A one-line
    summary for the run log. Never raises: an account check failing must not break the health sweep."""
    try:
        if sweep is None:
            import accounts
            sweep = accounts.sweep_and_alert
        rows = (sweep() or {}).get("accounts", [])
    except Exception as exc:  # noqa: BLE001
        return f"could not check accounts: {type(exc).__name__}: {str(exc)[:160]}"
    if not rows:
        return "skipped (a pull-only node; the Mini checks this machine's accounts)"
    counts: dict[str, int] = {}
    for r in rows:
        counts[r.get("state", "?")] = counts.get(r.get("state", "?"), 0) + 1
    return ", ".join(f"{n} {k}" for k, n in sorted(counts.items()))


import job_events  # noqa: E402  (run log shown in the dashboard's Health tab)

HEALTH_ALERT_STATE = HOME / ".claude" / "logs" / "health-alerted.json"
ALERT_BATCH_OVER = 3  # more than this many changes in one sweep go out as one summary banner


def alert_red_checks(checks: list[dict], path: Path | None = None, fire=None, today=None) -> str:
    """One alert path (mr_notification.alert_on_change) over every check: turned red, still red (daily), cleared."""
    import mr_notification
    items = [{"key": c["id"], "state": c.get("severity"), "title": f"MARVIN: {c.get('label') or c['id']} is red",
              "message": str(c.get("detail") or "")[:300]}
             for c in checks if isinstance(c, dict) and isinstance(c.get("id"), str)]
    due = mr_notification.alert_on_change(items, path or HEALTH_ALERT_STATE, bad=("red",), fire=fire, today=today,
                                          batch_over=ALERT_BATCH_OVER)
    if not due:
        return "nothing changed"
    counts: dict[str, int] = {}
    for d in due:
        counts[d["why"]] = counts.get(d["why"], 0) + 1
    return ", ".join(f"{n} {why}" for why, n in counts.items())


@job_events.reported("health-check", "Health check sweep")
def _cli() -> None:
    out = write_status()

    # Tell the owner when a check turns red, once a day while it stays red, and when it clears (#1123, ADR 0083).
    # It replaced the disk forecast's own three-channel notifier: disk:headroom is one of these checks.
    job_events.step("Alerts", alert_red_checks(out.get("checks", [])))

    for aid in react_to_low_disk(out.get("checks", [])):
        job_events.step("Disk first aid", f"{aid['device']}: {'ok' if aid['ok'] else 'failed'}, {aid['detail']}")

    for aid in react_to_worktree_pileup(out.get("checks", [])):
        job_events.step("Worktree pileup", f"{aid['device']}: {'ok' if aid['ok'] else 'failed'}, {aid['detail']}")

    job_events.step("Accounts", react_to_accounts())

    if "--json" in sys.argv:
        print(json.dumps(out, indent=2))
    else:
        print(f"overall: {out['overall']}  coverage: {out['coverage']['covered']}/{out['coverage']['total']}")
        for r in out["checks"]:
            print(f"  [{r['severity']:>6}] {r['label']}: {r['detail']}")
        if out["coverage"]["unmonitored_jobs"]:
            print(f"  unmonitored jobs: {', '.join(out['coverage']['unmonitored_jobs'])}")
    job_events.step("Sweep finished", f"overall {out['overall']}, coverage {out['coverage']['covered']}/{out['coverage']['total']}")


if __name__ == "__main__":
    _cli()
