"""Parallel ticket dispatch: the settings and the guard rails (ADR 0052, ticket #194).

`config/dispatch.json` is one synced file. With `parallel` off every other field is ignored and each machine
runs one ticket at a time, as before. `can_start_another` answers "may this machine start another ticket right
now?" with a plain-language reason when not; every reader is injected, so the rules are tested without a
network or disk. A guard that cannot be read never blocks (an unreadable budget must not stall dispatch).

Partial settings are merged onto the existing config (merge-on-set, protected by a per-file exclusive lock to prevent
concurrent corruption): passing {"max_total": 5} preserves all other fields like `parallel`, `machine_slots`,
and `box_builds.slots`. Nested sections are merged per-key only when the patch value is itself a dict; None
values (at any depth) are skipped, never overwrite. Unknown top-level keys and unknown nested keys are refused
with a clear error message; each field must be in the known set or validation fails.

Also tracks running tasks via per-task JSON records in TASKS_DIR, reaping dead processes, maintains a
dispatch-state summary for the UI (AC 0193), and recovers corrupted configs from git when possible (ticket #1440).
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "config" / "dispatch.json"
TASKS_DIR = Path.home() / ".claude" / "dispatch" / "tasks"
DISPATCH_STATE_PATH = Path.home() / ".claude" / "dispatch-state.json"
DISPATCH_TOLERANCE_S = 3600
MAX_LIMIT = 8

DEFAULTS = {
    "parallel": False,
    "max_total": 2,
    "max_per_project": 1,
    "wip_cap": 5,
    "machine_slots": {"mac-mini-1": 2, "macbook-pro-1": 1},
    # Extra slots that open only while that machine's API credit is ready (#849): the plan's slots come first.
    "credit_slots": {},
    "guards": {"min_disk_gb": 15, "min_github_budget_pct": 20},
    # Ticket builds on mac-mini-2012, each in a disposable VM (lib/box_build.py, marvin #951). Off unless the file turns
    # them on; at most BOX_MAX_SLOTS at once (ADR 0069 amendment 2). memory_mb is the VM's; reserve_mb stays free on the
    # box for its own trial and test work; timeout_s bounds the whole VM run.
    "box_builds": {"slots": 0, "memory_mb": 6144, "vcpus": 4, "timeout_s": 5400, "reserve_mb": 3072},
}
BOX_MAX_SLOTS = 2
# (low, high) for each box_builds number; slots is checked against BOX_MAX_SLOTS (ADR 0069 amendment 2).
_BOX_RANGES = {"memory_mb": (1024, 12288), "vcpus": (1, 8), "timeout_s": (600, 4 * 3600), "reserve_mb": (0, 8192)}

_TOP_LEVEL_KEYS = ("parallel", "max_total", "max_per_project", "wip_cap", "machine_slots", "credit_slots", "guards", "box_builds")
_GUARD_KEYS = {"min_disk_gb": 10_000, "min_github_budget_pct": 100}
_LOCK_PATH = Path.home() / ".claude" / "dispatch" / "dispatch-set.lock"
_REPO_CONFIG = PATH   # the synced, git-tracked file as shipped (PATH may be repointed, e.g. by tests)


def _lock_path(target: Path) -> Path:
    """The real config's lock lives outside the repo (~/.claude/dispatch/), never in synced, git-tracked config/
    (#1440 review). Any other file (a test's tmp copy) is locked by a hidden file beside it."""
    if target.resolve() == _REPO_CONFIG.resolve():
        return _LOCK_PATH
    return target.with_name(f".{target.name}.lock")


def _recover_from_git(target: Path) -> dict | None:
    """Recover dispatch state from git HEAD if the file exists in git; returns parsed dict or None on any error."""
    try:
        # Get git root directory
        proc = subprocess.run(
            ["git", "-C", str(target.parent), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=10
        )
        if proc.returncode != 0:
            return None
        git_root = Path(proc.stdout.strip())
        relpath = target.relative_to(git_root)
        # Recover from git
        proc = subprocess.run(
            ["git", "-C", str(git_root), "show", f"HEAD:{relpath}"],
            capture_output=True, text=True, timeout=10
        )
        if proc.returncode != 0:
            return None
        raw = json.loads(proc.stdout)
        if not isinstance(raw, dict):
            return None
        return raw
    except (OSError, ValueError, subprocess.SubprocessError, TypeError):
        return None


_NESTED_SECTIONS = ("machine_slots", "credit_slots", "guards", "box_builds")


def _merge(base: dict, patch) -> dict:
    """Merge patch onto base: non-dict patch returns a copy of base; None values (top-level or nested) are skipped.
    Nested sections in _NESTED_SECTIONS merge per-key only when patch values are themselves dicts, else pass through."""
    if not isinstance(patch, dict):
        return json.loads(json.dumps(base))
    out = json.loads(json.dumps(base))
    for key, val in patch.items():
        if val is None:
            continue
        if key in _NESTED_SECTIONS and isinstance(out.get(key), dict) and isinstance(val, dict):
            for nested_key, nested_val in val.items():
                if nested_val is not None:
                    out[key][nested_key] = nested_val
        else:
            out[key] = val
    return out


def _whole(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= MAX_LIMIT


def _load_for_save(target: Path) -> tuple[dict, str | None, bool]:
    """Load config for saving: returns (base dict, corrupt text or None, recovered flag).
    - Missing/unreadable file → (DEFAULTS, None, False)
    - Valid JSON → (validated dict, None, False)
    - Invalid JSON → try git recovery; success → (validated dict, raw text, True); failure → (DEFAULTS, raw text, False)
    """
    try:
        raw_text = target.read_text()
        raw = json.loads(raw_text)
        if not isinstance(raw, dict):
            # Not a dict: try recovery
            recovered = _recover_from_git(target)
            if recovered and isinstance(recovered, dict):
                return validate(recovered)[0], raw_text, True
            return json.loads(json.dumps(DEFAULTS)), raw_text, False
        # Valid JSON dict
        return validate(raw)[0], None, False
    except (OSError, ValueError):
        # File missing or parse error: try recovery
        try:
            raw_text = target.read_text()
        except OSError:
            raw_text = None
        recovered = _recover_from_git(target)
        if recovered and isinstance(recovered, dict):
            return validate(recovered)[0], raw_text, True
        return json.loads(json.dumps(DEFAULTS)), raw_text, False


def validate(raw: dict) -> tuple[dict, list[str]]:
    """The settings with every invalid field replaced by its default, and one sentence per field that was invalid."""
    raw = raw if isinstance(raw, dict) else {}
    out = json.loads(json.dumps(DEFAULTS))
    problems: list[str] = []
    for key in raw:
        if key not in _TOP_LEVEL_KEYS:
            problems.append(f"{key} is not a known setting")
    if "parallel" in raw:
        if isinstance(raw["parallel"], bool):
            out["parallel"] = raw["parallel"]
        else:
            problems.append("parallel must be true or false")
    for key in ("max_total", "max_per_project", "wip_cap"):
        if key in raw:
            if isinstance(raw[key], int) and not isinstance(raw[key], bool) and 1 <= raw[key] <= MAX_LIMIT:
                out[key] = raw[key]
            else:
                problems.append(f"{key} must be a whole number from 1 to {MAX_LIMIT}")
    machine_slots = raw.get("machine_slots")
    if machine_slots is not None and not isinstance(machine_slots, dict):
        problems.append("machine_slots must be an object")
    if isinstance(machine_slots, dict):
        for machine, n in machine_slots.items():
            if _whole(n):
                out["machine_slots"][machine] = n
            else:
                problems.append(f"machine_slots.{machine} must be a whole number from 0 to {MAX_LIMIT}")
    credit_slots = raw.get("credit_slots")
    if credit_slots is not None and not isinstance(credit_slots, dict):
        problems.append("credit_slots must be an object")
    if isinstance(credit_slots, dict):
        for machine, n in credit_slots.items():
            if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= MAX_LIMIT:
                out["credit_slots"][machine] = n
            else:
                problems.append(f"credit_slots.{machine} must be a whole number from 0 to {MAX_LIMIT}")
    box = raw.get("box_builds")
    if box is not None and not isinstance(box, dict):
        problems.append("box_builds must be an object")
    for key, v in (box or {}).items() if isinstance(box, dict) else ():
        lo, hi = (0, BOX_MAX_SLOTS) if key == "slots" else _BOX_RANGES.get(key, (None, None))
        if lo is None:
            problems.append(f"box_builds.{key} is not a known setting")
            continue
        if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi:
            out["box_builds"][key] = v
        else:
            problems.append(f"box_builds.{key} must be a whole number from {lo} to {hi}")
    guards = raw.get("guards")
    if guards is not None and not isinstance(guards, dict):
        problems.append("guards must be an object")
    if isinstance(guards, dict):
        for key, v in guards.items():
            if key not in _GUARD_KEYS:
                problems.append(f"guards.{key} is not a known setting")
                continue
            hi = _GUARD_KEYS[key]
            if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= hi:
                out["guards"][key] = v
            else:
                problems.append(f"guards.{key} must be a number from 0 to {hi}")
    return out, problems


def load(path: Path | None = None) -> dict:
    """Missing, unreadable or invalid settings fall back to the safe defaults, field by field, never to an error."""
    try:
        raw = json.loads(Path(path or PATH).read_text())
    except (OSError, ValueError):
        return json.loads(json.dumps(DEFAULTS))
    return validate(raw)[0]


def save(settings: dict, path: Path | None = None) -> dict:
    """Merge partial settings onto the current config and write atomically, protected by an exclusive file lock
    to prevent concurrent corruption; invalid ones are refused (ValueError). Non-dict settings argument is
    rejected immediately (no lock needed). Missing, unreadable, or invalid existing config is recovered from
    git if possible, else treated as DEFAULTS before merging. Corrupted files are renamed and logged (ticket #1440)."""
    if not isinstance(settings, dict):
        raise ValueError("settings must be an object")
    target = Path(path or PATH)
    lock_path = _lock_path(target)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            base, corrupt_text, recovered = _load_for_save(target)
            merged = _merge(base, settings)
            clean, problems = validate(merged)
            if problems:
                raise ValueError("; ".join(problems))
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
            with os.fdopen(fd, "w") as f:
                json.dump(clean, f, indent=2)
                f.write("\n")
            os.replace(tmp, target)
            # After successful write, handle any corruption that was recovered
            if corrupt_text is not None:
                from datetime import datetime, timezone
                utc_now = datetime.now(timezone.utc)
                stamp = utc_now.strftime("%Y%m%d-%H%M%S-%f")
                corrupt_path = target.with_name(f"{target.name}.corrupt-{stamp}")
                try:
                    corrupt_path.write_text(corrupt_text)
                except OSError:
                    pass  # best-effort, never let logging break the save
                try:
                    import error_log
                    if recovered:
                        error_log.record_fix(f"dispatch_concurrency: recovered corrupt {target.name} from git")
                    else:
                        error_log.record(f"dispatch_concurrency: corrupt {target.name} reset to defaults; backed up to {corrupt_path.name}")
                except (ImportError, OSError):
                    pass  # best-effort, never let logging break the save
            return clean
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def effective_limit(settings: dict, machine: str, credit_ready: bool = False) -> int:
    """Tickets this machine may run at once: 0 when paused (machine_slots is 0), 1 when parallel is off,
    else the smaller of its slots and max_total (the plan's slots), plus its credit_slots on top
    while its API credit is ready (#849)."""
    slots = settings["machine_slots"].get(machine, 1)
    if slots == 0:
        return 0
    if not settings.get("parallel"):
        return 1
    plan = max(1, min(slots, settings["max_total"]))
    return plan + (settings.get("credit_slots", {}).get(machine, 0) if credit_ready else 0)


def box_settings(settings: dict) -> dict:
    """The box_builds section, every field present (defaults for what's missing or invalid)."""
    return {**DEFAULTS["box_builds"], **(settings.get("box_builds") or {})}


def box_slots(settings: dict) -> int:
    n = box_settings(settings).get("slots")
    return n if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= BOX_MAX_SLOTS else 0


def can_start_box_build(settings: dict, in_flight: int) -> tuple[bool, str | None]:
    """May this Mac start another box build? The box holds its own lock too, so two dispatchers can't both get in."""
    slots = box_slots(settings)
    if slots < 1:
        return False, "box builds are off (config/dispatch.json box_builds.slots)"
    if in_flight >= slots:
        return False, f"the box is full: {in_flight} of {slots} box build{'s' if slots > 1 else ''} running"
    return True, None


def _safe(reader, *args):
    try:
        return reader(*args)
    except Exception:  # noqa: BLE001 -- an unreadable guard must not stall dispatch
        return None


def can_start_another(machine: str, settings: dict, *, slots_in_use, disk_free_gb, github_budget_pct,
                      breaker_tripped, missing_tools, credit_ready=None) -> tuple[bool, str | None]:
    # An unreadable credit state means the plan's slots only: never a block, never extra builds on a guess.
    limit = effective_limit(settings, machine, credit_ready=bool(credit_ready and _safe(credit_ready, machine)))
    if limit == 0:
        return False, f"{machine} is paused (config/dispatch.json machine_slots)"
    used = slots_in_use(machine)
    if used >= limit:
        return False, f"{machine} is full: {used} of {limit} slots in use"
    if not settings.get("parallel"):
        return True, None  # off: exactly today's behaviour, no extra guards
    g = settings["guards"]
    disk = _safe(disk_free_gb, machine)
    if disk is not None and disk < g["min_disk_gb"]:
        return False, f"disk {disk:g} GB free on {machine}, minimum {g['min_disk_gb']:g}"
    pct = _safe(github_budget_pct)
    if pct is not None and pct < g["min_github_budget_pct"]:
        return False, f"GitHub request budget {pct:g}% left, minimum {g['min_github_budget_pct']:g}%"
    trips = _safe(breaker_tripped) or []
    if trips:
        t = trips[0]
        return False, f"circuit breaker tripped for {str(t.get('project', '?')).split('/')[-1]}: {t.get('signature', '?')}"
    missing = _safe(missing_tools, machine) or []
    if missing:
        return False, f"{machine} lacks tools the project needs: {', '.join(missing)}"
    return True, None


CREDIT_RETRY_S = 6 * 3600   # a failed credit check keeps the extra slots shut this long, then the next build retries


def credit_ready_local(home: Path | None = None, now: datetime | None = None) -> bool:
    """This machine's API credit can take a build: its key file holds a key, and the last check (written by
    lib/builder_auth.sh to ~/.claude/dispatch/credit-state.json) didn't fail in the last CREDIT_RETRY_S. A state that
    can't be read leaves it to the key; the next real check rewrites it."""
    home = home or Path.home()
    try:
        if not (home / ".claude" / ".anthropic-api-key").read_text().strip():
            return False
    except OSError:
        return False
    try:
        state = json.loads((home / ".claude" / "dispatch" / "credit-state.json").read_text())
        if state.get("ok") is False:
            at = datetime.strptime(state["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            return ((now or datetime.now(timezone.utc)) - at).total_seconds() >= CREDIT_RETRY_S
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return True


PLAN_RETRY_S = 3600   # after the plan's usage limit, builds use the credit this long, then the plan is tried again


def _window_started_at(home: Path | None, now: datetime | None = None) -> datetime | None:
    """When this Mac's current 5-hour plan window opened, as a UTC datetime. Returns None if the log is missing,
    unreadable, malformed, or if there's no current open window. Lazy-imports plan_usage."""
    try:
        import plan_usage
        log = (home or Path.home()) / ".claude" / "logs" / "plan-usage.jsonl"
        rows = plan_usage.load_rows(log)
        summary = plan_usage.summarize(rows, now=(now or datetime.now(timezone.utc)).timestamp())
        window = summary["five_hour"]["current"]
        if window is None:
            return None
        started_at_str = window.get("started_at")
        if started_at_str is None:
            return None
        return datetime.fromisoformat(started_at_str.replace("Z", "+00:00"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ImportError):
        return None


def _plan_state_path(home: Path | None) -> Path:
    return (home or Path.home()) / ".claude" / "dispatch" / "plan-state.json"


def mark_plan_limited(home: Path | None = None, now: datetime | None = None) -> None:
    """A run on this Mac just hit the plan's usage limit (the owner, 2026-10-30: plan first, the credit only once it runs out)."""
    path = _plan_state_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    at = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.write_text(json.dumps({"limited_at": at}) + "\n")


def plan_limited(home: Path | None = None, now: datetime | None = None) -> bool:
    """This Mac hit the plan's usage limit in the last PLAN_RETRY_S, or in an earlier 5-hour window than the current one.
    Anything unreadable, or dated in the future, reads as False: the wrong way to fail here spends the credit while the
    plan has room. The mark expires early as soon as this Mac's plan-usage log shows a newer 5-hour window has opened."""
    try:
        at = datetime.strptime(json.loads(_plan_state_path(home).read_text())["limited_at"],
                               "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False
    now_utc = now or datetime.now(timezone.utc)
    age = (now_utc - at).total_seconds()
    if not (0 <= age < PLAN_RETRY_S):
        return False
    window_start = _window_started_at(home, now_utc)
    if window_start is not None and at < window_start:
        return False
    return True


def credit_env(home: Path | None = None, base: dict | None = None, now: datetime | None = None) -> dict | None:
    """`base` switched to the monthly API credit (the key in, the plan's token out), or None when the credit isn't
    ready. The key is read at the moment of use and never written anywhere."""
    if not credit_ready_local(home, now):
        return None
    try:
        key = ((home or Path.home()) / ".claude" / ".anthropic-api-key").read_text().strip()
    except OSError:
        return None
    env = {k: v for k, v in (base if base is not None else os.environ).items() if k != "CLAUDE_CODE_OAUTH_TOKEN"}
    env["ANTHROPIC_API_KEY"] = key
    return env


def record_credit_check(ok: bool, why: str, home: Path | None = None, now: datetime | None = None) -> None:
    """The same credit-state.json lib/builder_auth.sh writes, so a spent credit closes the extra slots."""
    path = (home or Path.home()) / ".claude" / "dispatch" / "credit-state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    at = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.write_text(json.dumps({"ok": ok, "why": why, "at": at}) + "\n")


def log_billing(task: str, mode: str, why: str, home: Path | None = None) -> None:
    """One line in the log builder_auth.sh writes, ~/.claude/logs/builder-billing.jsonl."""
    log = (home or Path.home()) / ".claude" / "logs" / "builder-billing.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with log.open("a") as f:
        f.write(json.dumps({"at": at, "task": task, "mode": mode, "why": why}) + "\n")


def credit_ready_remote(host: str, run=None) -> bool | None:
    """credit_ready_local on another machine over ssh; None when it can't be asked."""
    run = run or subprocess.run
    try:
        proc = run(["ssh", "-o", "ConnectTimeout=5", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
                    host, 'cd "$HOME/.agents" && "$HOME/.agents/venv/bin/python" -m lib.dispatch_concurrency credit-ready'],
                   capture_output=True, text=True, timeout=10)
        if proc.returncode != 0:
            return None
        return proc.stdout.strip() == "true"
    except Exception:
        return None


def others_running(task_id: str, reader=None) -> int:
    """Live builds on this machine other than `task_id`: how builder_auth.sh tells a plan slot from an overflow one."""
    records = (reader or slots_in_use)()
    return sum(1 for r in records if r.get("task_id") != task_id)


def partition_alive(records: list[dict], is_alive) -> tuple[list[dict], list[dict]]:
    """Split records into (alive processes, dead processes). is_alive is an injected liveness checker
    (e.g., _pid_alive or a fake for testing)."""
    alive = []
    dead = []
    for rec in records:
        pid = rec.get("pid")
        if pid and is_alive(pid):
            alive.append(rec)
        else:
            dead.append(rec)
    return alive, dead


def _pid_alive(pid: int) -> bool:
    """Check if a PID is alive via os.kill(pid, 0)."""
    try:
        os.kill(pid, 0)
        return True
    except (OSError, TypeError):
        return False


def _read_task_records(tasks_dir: Path | None = None) -> list[dict]:
    """Glob *.json files in tasks_dir, skip unreadable/malformed files. Returns list of task records."""
    tasks_dir = tasks_dir or TASKS_DIR
    records = []
    if not tasks_dir.exists():
        return records
    for f in tasks_dir.glob("*.json"):
        try:
            records.append(json.loads(f.read_text()))
        except (OSError, ValueError):
            pass
    return records


def _reap(dead: list[dict], tasks_dir: Path | None = None) -> None:
    """Unlink dead task record files."""
    tasks_dir = tasks_dir or TASKS_DIR
    for rec in dead:
        task_id = rec.get("task_id")
        if task_id:
            (tasks_dir / f"{task_id}.json").unlink(missing_ok=True)


def slots_in_use(machine: str | None = None, *, reader=None, is_alive=None, tasks_dir: Path | None = None) -> list[dict]:
    """Read alive task records, reap the dead ones as a side effect. Filter to machine if provided.
    Returns the list of alive records (which can be counted for available slot logic).
    reader and is_alive are injected for testing; defaults are _read_task_records and _pid_alive."""
    reader = reader or _read_task_records
    is_alive_fn = is_alive or _pid_alive
    records = reader(tasks_dir)
    alive, dead = partition_alive(records, is_alive_fn)
    if dead:
        _reap(dead, tasks_dir)
    if machine:
        alive = [r for r in alive if r.get("machine") == machine]
    return alive


def slots_in_use_remote(host: str, machine: str, run=None) -> list[dict] | None:
    """SSH to host and invoke this script's CLI (slots-in-use --machine <machine>); None on failure."""
    run = run or subprocess.run
    try:
        proc = run(
            ["ssh", "-o", "ConnectTimeout=5", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
             # From ~/.agents with MARVIN's python (a bare `-m lib...` ran relative to the remote home and failed);
             # exact form is on mac-mini-2012's observer-key list (ADR 0069).
             host, 'cd "$HOME/.agents" && "$HOME/.agents/venv/bin/python" -m lib.dispatch_concurrency slots-in-use '
                   '--machine ' + machine],
            capture_output=True, text=True, timeout=10,
        )
        if proc.returncode != 0:
            return None
        return json.loads(proc.stdout)
    except Exception:
        return None


def refresh_dispatch_state_summary(tasks_dir: Path | None = None) -> None:
    """Recompute dispatch-state.json from alive task records: {"busy": False} if none, else
    {"busy": True, "task": ..., "task_id": ..., "started_at": ...} from the earliest-started record."""
    tasks_dir = tasks_dir or TASKS_DIR
    alive = slots_in_use(tasks_dir=tasks_dir)
    if not alive:
        state = {"busy": False}
    else:
        earliest = min(alive, key=lambda r: r.get("started_at", ""))
        state = {
            "busy": True,
            "task": earliest.get("task", ""),
            "task_id": earliest.get("task_id", ""),
            "started_at": earliest.get("started_at", ""),
        }
    import stamped
    # Stamped (marvin#1223): written on change only, so idle can be old and still true; busy past this is "stuck?".
    stamped.write(DISPATCH_STATE_PATH, state, tolerance_s=DISPATCH_TOLERANCE_S, indent=None)


def _cli(argv: list[str]) -> int:
    """`dispatch_concurrency.py get` prints the settings; `set '<json>'` merges the partial JSON onto the current config,
    validates, and saves the result (the dashboard's control), exiting 1 with the reasons on stderr if any field is invalid.
    `slots-in-use [--machine ID]` prints alive task records as JSON. `refresh-summary` updates dispatch-state.json."""
    import sys
    if argv[:1] == ["get"]:
        print(json.dumps(load()))
        return 0
    if argv[:1] == ["set"] and len(argv) == 2:
        try:
            print(json.dumps(save(json.loads(argv[1]))))
            return 0
        except (ValueError, TypeError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
    if argv[:1] == ["slots-in-use"]:
        machine = None
        if len(argv) >= 3 and argv[1] == "--machine":
            machine = argv[2]
        print(json.dumps(slots_in_use(machine)))
        return 0
    if argv[:1] == ["credit-ready"]:
        print("true" if credit_ready_local() else "false")
        return 0
    if argv[:1] == ["plan-limited"]:
        print("true" if plan_limited() else "false")
        return 0
    if argv[:1] == ["others-running"] and len(argv) == 3 and argv[1] == "--exclude":
        print(others_running(argv[2]))
        return 0
    if argv[:1] == ["refresh-summary"]:
        refresh_dispatch_state_summary()
        return 0
    print("usage: dispatch_concurrency.py get | set '<json>' | slots-in-use [--machine ID] | refresh-summary", file=sys.stderr)
    return 2


if __name__ == "__main__":
    import sys
    sys.exit(_cli(sys.argv[1:]))
