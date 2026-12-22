#!/usr/bin/env python3
"""Ticket builds on mac-mini-2012, each in a disposable marvin-build VM (marvin #951; ADR 0069, amendment 2).

The Mac that runs the scheduler sends a Linux-safe ticket to the box. The box clones a fresh VM from the frozen
marvin-build image (config/mac-mini-2012/build-builder-image.sh); the VM builds the ticket with run_ticket's build
half and pushes a branch and PR as the bot; the VM is destroyed whatever happens. The Mac then settles the outcome with
run_ticket's settle half (comment, claim, stage, breaker, redispatch) exactly as if it had built the ticket itself, and
labels the PR `from-box`. A box build never falls back to building on the box host: the host only runs the VM.

Mac side
  start REF --run-id ID    ticket_pipeline, right after the claim: starts `run` detached and returns
  run REF --run-id ID      reads the bot token and a Claude login (plan first), hands them to the box on ssh's stdin
                           (never argv, never a file on the box), waits, settles, labels the PR
  status                   the lane: running builds, why it's down (if it is), the last few results
Box side
  vm REF --sha SHA --run-id ID --login NAME [...]   tries to acquire one of BOX_MAX_SLOTS build slots (non-blocking
                           fcntl.flock), checks memory and disk room, sweeps VMs a crash left, runs the VM, prints
                           one MARVIN_BOX_RESULT line

Routing (`routes`): the project opted in (`"linux_ok": true` in its profile), the ticket passes the auto-linux-safety
check (or is labelled `linux-ok`; with `"linux_ok": "labelled"` only the label counts, marvin#1786), nothing about it says macOS, the box accepts `box-build` work (registry), the lane
isn't resting after a failure, the box is online, a slot is free and this Mac holds both tokens. Anything else: the
ticket goes to the Macs as before.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import fcntl
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

BOX = "mac-mini-2012"
NEED = "box-build"                 # the registry tag the box must accept (ADR 0069 point 6)
LINUX_LABEL = "linux-ok"           # a person (or triage) says this ticket builds on Linux
LABELLED_ONLY = "labelled"         # profile linux_ok value: only linux-ok tickets, never the text scan (#1786)
PR_LABEL = "from-box"              # informational: trust is by author (MARVIN-bot-gil), never by this label
CLAIM_LABEL = BOX                  # claimed:mac-mini-2012
IMAGE = "marvin-build"
RESULT_PREFIX = "MARVIN_BOX_RESULT "
REFUSED_PREFIX = "MARVIN_BOX_REFUSED "
OUTCOME_PREFIX = "MARVIN_BUILD_OUTCOME "   # run_ticket.build_only_line
LOGINS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")

HOME = Path.home()
RECORDS_DIR = HOME / ".claude" / "dispatch" / "box"
LANE_PATH = HOME / ".claude" / "dispatch" / "box-lane.json"
LOG_PATH = HOME / ".claude" / "logs" / "box-builds.jsonl"
RUN_LOGS = HOME / ".claude" / "logs" / "box-builds"
BOT_TOKEN = HOME / ".claude" / ".marvin-bot-token"
OAUTH_TOKEN = HOME / ".claude" / ".oauth-token"
API_KEY = HOME / ".claude" / ".anthropic-api-key"
BILLING_LOG = HOME / ".claude" / "logs" / "builder-billing.jsonl"
BOX_LOCK = HOME / ".cache" / "marvin" / "box-build.lock"     # on the box
SETTLE_QUEUE_DIR = HOME / ".claude" / "dispatch" / "box-settle-queue"
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=30",
            "-o", "ServerAliveCountMax=4", "-o", "StrictHostKeyChecking=accept-new"]

# How long the lane rests after a failure that isn't the ticket's, so a broken box can't fail every ticket in turn.
REST_S = {"memory": 600, "busy": 0, "disk": 3600, "no-image": 6 * 3600, "no-secret": 6 * 3600,
          "bot-token-rejected": 6 * 3600, "engine-sha": 3600, "no-token-here": 6 * 3600, "infra": 1800,
          "bad-profile": 3600}

# A project's ticket needs its profile in the VM, which has no private instance (marvin#1786). The Mac sends
# project_profile.for_box(profile) as one base64 line on ssh's stdin after the two secrets; the box checks it and hands
# it to the VM as this environment value; the VM writes it into its instance before run_ticket runs.
PROFILE_ENV = "MARVIN_BOX_PROFILE"
PROFILE_MAX_CHARS = 65536

# A ticket labelled any of these needs a Mac, even when it's also labelled linux-ok. The ticket's text is not scanned:
# linux-ok is a deliberate call, and the old word scan vetoed every labelled ticket on passing mentions ("dashboard",
# "vitest"), so the box built nothing from 11-21 to 11-30 (owner, 2026-11-30, marvin#1421). A build that does need a
# Mac comes back env_missing, which gives the claim back with no strike.
MAC_LABELS = frozenset({"macos", "mac-only", "needs-mac", "ios", "swift", "xcode", "ui", "dashboard", "design"})

# Keywords and file patterns used by auto_linux_reason to detect Mac-only tickets (AC 2, marvin#1276).
_MAC_KEYWORDS = frozenset({"macos", "xcode", "swift", "launchd", "electron"})
_MAC_EXTENSIONS = frozenset({".swift", ".m", ".mm", ".h", ".xcodeproj", ".xcworkspace", ".entitlements", ".pbxproj",
                            ".storyboard", ".xib", ".plist"})
_MAC_DIRECTORIES = frozenset({"ios/", "macos/", "sources/", "dashboard/electron/", "podfile", "package.swift"})
_SAFE_EXTENSIONS = frozenset({".py", ".sh", ".md", ".json", ".yml", ".yaml", ".txt", ".cfg", ".ini", ".toml"})
_REF = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[1-9][0-9]{0,6}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_RUN_ID = re.compile(r"^[0-9a-f]{6,32}$")
_BOX_AGENTS = re.compile(r"^(?:\$HOME|/)[A-Za-z0-9_./-]*$")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _read_json(path: Path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def _append_log(entry: dict) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a") as fh:
            fh.write(json.dumps({"at": _now().isoformat(), **entry}) + "\n")
    except OSError:
        pass   # a log that can't be written never changes the outcome


def _label_names(ticket: dict) -> set[str]:
    return {str(l.get("name", l) if isinstance(l, dict) else l).strip().lower() for l in ticket.get("labels") or []}


# ── routing ─────────────────────────────────────────────────────────────────────────────────────────────────────

def macos_reason(ticket: dict) -> str | None:
    """Why this ticket needs a Mac (a Mac label), or None. O(labels)."""
    hit = sorted(_label_names(ticket) & MAC_LABELS)
    if hit:
        return f"labelled {hit[0]}, which needs a Mac"
    return None


def auto_linux_reason(ticket: dict) -> str | None:
    """When an unlabelled (or misslabelled) ticket looks Mac-only from its text, return why; None if it looks linux-safe.
    Scans title and body for keywords (whole-word, case-insensitive) and planned files (backtick-quoted paths).
    Never raises; malformed input defaults to "needs a Mac" (conservative). Called only when both LINUX_LABEL and
    mac-only are absent, so a hand-applied label still wins (marvin#1276, ADR 0069 amendment 2)."""
    try:
        text = " ".join(str(v or "") for v in [ticket.get("title"), ticket.get("body")])
        text_lower = text.lower()
    except (TypeError, AttributeError):
        return "ticket text couldn't be read"

    # Check for Mac keywords (whole-word match).
    for keyword in _MAC_KEYWORDS:
        pattern = r"\b" + re.escape(keyword) + r"\b"
        if re.search(pattern, text_lower):
            return f"mentions '{keyword}' in title or body"

    # Extract backtick-quoted, path-shaped spans as "planned files".
    planned = set()
    for m in re.finditer(r"`([^`]+)`", text):
        span = m.group(1)
        if "/" in span or "\\" in span or any(span.endswith(ext) for ext in _MAC_EXTENSIONS):
            planned.add(span)

    # Check planned files and directories.
    for f in planned:
        f_lower = f.lower()
        # Check Mac-specific directories/files by path segment, not substring.
        for mac_dir in _MAC_DIRECTORIES:
            mac_dir_lower = mac_dir.lower()
            if mac_dir_lower.endswith("/"):
                # For directory entries like "ios/", check if it appears as a path segment
                dir_name = mac_dir_lower.rstrip("/")
                # Match: start of path, after /, or exact match
                if f_lower.startswith(dir_name + "/") or f_lower == dir_name or f_lower.startswith(dir_name + "\\"):
                    return f"names Mac-specific path: {f}"
            else:
                # For file-like entries (podfile, package.swift), match the basename
                f_basename = f_lower.split("/")[-1].split("\\")[-1]
                if f_basename == mac_dir_lower:
                    return f"names Mac-specific path: {f}"
        # Check Mac-specific extensions.
        for ext in _MAC_EXTENSIONS:
            if f.lower().endswith(ext):
                return f"names Mac-specific file: {f}"

    # If any file was named, check that all are safe (in SAFE_EXTENSIONS).
    if planned:
        for f in planned:
            is_safe = any(f.lower().endswith(ext) for ext in _SAFE_EXTENSIONS)
            if not is_safe:
                return f"names unknown file type: {f}"
        # All named files are safe — it's linux-safe.
        return None

    # No files named and no Mac keywords: conservative default is "needs a Mac".
    return "no specific files mentioned; can't auto-decide (conservative default)"


def lane_down(now: datetime | None = None, path: Path | None = None) -> str | None:
    """Why the lane is resting, or None. An unreadable file doesn't rest the lane (the other checks still hold)."""
    data = _read_json(path or LANE_PATH)
    if not isinstance(data, dict):
        return None
    try:
        until = datetime.fromisoformat(str(data["down_until"]))
    except (KeyError, ValueError):
        return None
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    if (now or _now()) < until:
        return f"the box lane rests until {until.strftime('%H:%M UTC')} ({str(data.get('why', '?'))[:120]})"
    return None


def rest_lane(kind: str, why: str, now: datetime | None = None, path: Path | None = None) -> None:
    seconds = REST_S.get(kind, REST_S["infra"])
    if seconds <= 0:
        return
    _write_json(path or LANE_PATH, {"down_until": ((now or _now()) + timedelta(seconds=seconds)).isoformat(),
                                    "kind": kind, "why": why[:300]})


def _pid_alive(pid) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def running(records_dir: Path | None = None, alive=_pid_alive) -> list[dict]:
    """Box builds this Mac has in flight (live `run` processes); records of dead ones are removed. O(records)."""
    d = records_dir or RECORDS_DIR
    out = []
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        rec = _read_json(f)
        if isinstance(rec, dict) and alive(rec.get("pid")):
            out.append(rec)
        else:
            f.unlink(missing_ok=True)
    return out


def routes(repo: str, ticket: dict, settings: dict, *, load_profile=None, registry=None, online=None,
           in_flight=None, has_tokens=None, now: datetime | None = None) -> tuple[bool, str | None]:
    """May this ticket be built on the box right now? (True, None) or (False, why). Cheap checks first; every reader
    is injected for tests. An unreadable registry or Tailscale means no."""
    import dispatch_concurrency
    slots = dispatch_concurrency.box_slots(settings)
    if slots < 1:
        return False, "box builds are off (config/dispatch.json box_builds.slots)"
    if load_profile is None:
        import project_profile as pp
        load_profile = pp.load_profile
    try:
        profile = load_profile(repo)
    except Exception:  # noqa: BLE001 -- an unreadable profile is no opt-in
        profile = None
    opt_in = profile.get("linux_ok") if isinstance(profile, dict) else None
    if not (opt_in is True or opt_in == LABELLED_ONLY):
        return False, f"{repo.split('/')[-1]} hasn't opted in to box builds (linux_ok in its profile)"
    labels = _label_names(ticket)
    if opt_in == LABELLED_ONLY and LINUX_LABEL not in labels:
        # marvin#1786: the project's iPhone tickets say "iPhone" and "Apple", not the Mac words the scan looks for, so
        # only a deliberate linux-ok label sends one of its tickets to the box.
        return False, f"#{ticket.get('number')} stays on a Mac: this project sends only {LINUX_LABEL} tickets to the box"
    if LINUX_LABEL not in labels:
        # No explicit label: check if the ticket text looks Mac-only. If so, refuse (conservative default).
        # An explicit label (linux-ok OR mac-only) always wins; this scan only runs when both are absent.
        why = auto_linux_reason(ticket)
        if why:
            return False, f"#{ticket.get('number')} looks Mac-only: {why}"
        # No Mac signal and no label: treat as linux-safe (safe default for unlabelled tickets).
    why = macos_reason(ticket)
    if why:
        return False, f"#{ticket.get('number')} stays on a Mac: {why}"
    why = lane_down(now)
    if why:
        return False, why
    import task_dispatch
    try:
        info = (registry() if registry else task_dispatch._candidates()).get(BOX)
    except Exception:  # noqa: BLE001
        info = None
    if not info or not task_dispatch.accepts(info, NEED):
        return False, f"{BOX} doesn't accept {NEED} work (registry)"
    hosts = online() if online else task_dispatch.tailscale_online_hosts_or_none()
    if not hosts or info.get("tailscale_hostname") not in hosts:
        return False, f"{BOX} is offline"
    ok, why = dispatch_concurrency.can_start_box_build(settings, len(in_flight() if in_flight else running()))
    if not ok:
        return False, why
    if not (has_tokens() if has_tokens else _have_tokens()):
        return False, "this Mac doesn't hold the bot token and a Claude login"
    return True, None


def _have_tokens() -> bool:
    return bool(_read_secret(BOT_TOKEN)) and bool(_read_secret(OAUTH_TOKEN))


# ── the Mac side ────────────────────────────────────────────────────────────────────────────────────────────────

def _read_secret(path: Path) -> str:
    try:
        v = Path(path).read_text().strip()
    except OSError:
        return ""
    return v if v and "\n" not in v and "\r" not in v and "\0" not in v else ""


def choose_login(others_running: int, settings: dict, credit_ready=None, plan_limited=None) -> tuple[str, Path, str, str]:
    """(env name, key file, mode, why), plan first (builder_auth.sh's rule, owner 2026-10-29): the plan's token while
    one of the box's plan slots is free; the API credit only for a build beyond them, only when the box has credit slots
    and the credit is ready. Anything unreadable means the plan."""
    import dispatch_concurrency
    if plan_limited is None:
        plan_limited = dispatch_concurrency.plan_limited
    try:
        plan_limited_now = plan_limited() if callable(plan_limited) else bool(plan_limited)
    except Exception:  # noqa: BLE001
        plan_limited_now = False
    if plan_limited_now and settings.get("credit_slots", {}).get(BOX, 0) > 0:
        try:
            ready = bool(credit_ready() if credit_ready else dispatch_concurrency.credit_ready_local())
        except Exception:  # noqa: BLE001
            ready = False
        if ready and _read_secret(API_KEY):
            return LOGINS[1], API_KEY, "api", "plan-limit"
    plan_slots = max(1, dispatch_concurrency.box_slots(settings))
    if others_running < plan_slots:
        return LOGINS[0], OAUTH_TOKEN, "plan", "plan-slot"
    if settings.get("credit_slots", {}).get(BOX, 0) > 0:
        try:
            ready = bool(credit_ready() if credit_ready else dispatch_concurrency.credit_ready_local())
        except Exception:  # noqa: BLE001
            ready = False
        if ready and _read_secret(API_KEY):
            return LOGINS[1], API_KEY, "api", "credit-ok"
    return LOGINS[0], OAUTH_TOKEN, "plan", "no-credit-slot"


def engine_sha(root: Path | None = None, run=subprocess.run) -> str | None:
    """The engine commit this Mac runs, if GitHub has it (the VM fetches it); else origin/main's. None if unreadable."""
    root = root or Path(__file__).resolve().parents[1]

    def git(*a):
        p = run(["git", "-C", str(root), *a], capture_output=True, text=True, timeout=30)
        return p.stdout.strip() if p.returncode == 0 else ""
    head = git("rev-parse", "HEAD")
    if _SHA.match(head) and git("branch", "-r", "--contains", head):
        return head
    main = git("rev-parse", "origin/main")
    return main if _SHA.match(main) else None


def scrub(text: str, secrets) -> str:
    for s in secrets:
        if s and len(s) >= 8:
            text = text.replace(s, "***")
    return text


def parse_result(stdout: str) -> dict | None:
    for line in reversed((stdout or "").splitlines()):
        if line.startswith(RESULT_PREFIX):
            try:
                data = json.loads(line[len(RESULT_PREFIX):])
            except ValueError:
                return None
            return data if isinstance(data, dict) else None
    return None


def _infra(why: str) -> tuple[dict, str]:
    """A failure that is the box's, not the ticket's: run_ticket's timed-out path (no strike, a retry with backoff,
    capped with the other retries), and the breaker is fed too (#881's rule)."""
    return {"raised": False, "pr_url": None, "reason": f"Box build: {why}"[:600], "timed_out": True}, "infra"


def classify(returncode: int | None, stdout: str, ssh_timed_out: bool = False) -> tuple[dict, list[str], str | None, dict]:
    """(outcome for settle, findings, lane-rest kind or None, the box's result). Every path returns an outcome."""
    result = parse_result(stdout) or {}
    if ssh_timed_out:
        return (*_pair(_infra("the box didn't answer before the time limit; the VM is destroyed there by its own "
                             "timeout")), result)
    if returncode == 255 and not result:
        return (*_pair(_infra("the box dropped off mid-build (ssh exit 255)")), result)
    if not result:
        if returncode in (124, 137):
            return (*_pair(_infra(f"timed out on the box (exit {returncode}); the VM was destroyed")), result)
        return (*_pair(_infra(f"the box-side runner ended without a result (exit {returncode})")), result)
    refused = result.get("refused")
    if refused and refused not in REST_S:
        return (*_pair(_infra(f"the box refused it for an unknown reason ({str(refused)[:60]})")), result)
    if refused:
        kind = refused
        return ({"raised": False, "pr_url": None, "reason": f"Box build refused: {result.get('why') or refused}"[:600],
                 "env_missing": True}, [], kind, result)
    outcome = result.get("outcome")
    if isinstance(outcome, dict) and isinstance(outcome.get("raised"), bool):
        findings = [str(f) for f in outcome.get("findings") or []][:50]
        clean = {k: outcome[k] for k in ("raised", "pr_url", "reason", "env_missing", "timed_out", "model_unavailable",
                                          "too_vague") if k in outcome}
        clean.setdefault("pr_url", None)
        clean.setdefault("reason", None)
        if clean["raised"] and not (isinstance(clean["pr_url"], str) and clean["pr_url"].startswith("https://github.com/")):
            return (*_pair(_infra("the VM said it raised a PR but gave no PR link")), result)
        return clean, findings, None, result
    return (*_pair(_infra(str(result.get("vm_error") or "the VM ended without a build outcome")[:300])), result)


def _pair(t):
    outcome, kind = t
    return outcome, [], kind


class _Stopped(Exception):
    """The Mac-side runner was told to stop (SIGTERM/SIGHUP): settle as the box's failure, never leave the claim."""


def _on_stop(signum, _frame):
    raise _Stopped(f"signal {signum}")


def ssh_holding_stdin(cmd: list[str], input: str, timeout: float, **_kw):
    """Run ssh, write `input` (the secrets) to its stdin, and keep stdin OPEN until it ends. The box reads EOF on its
    stdin as "the dispatching Mac is gone" (this process killed, the Mac asleep, the link down past ssh's keepalive)
    and destroys the VM at once, instead of building on with nobody to settle it (found live 2026-10-30)."""
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out: list[str] = []
    err: list[str] = []
    readers = [threading.Thread(target=lambda: out.append(proc.stdout.read()), daemon=True),
               threading.Thread(target=lambda: err.append(proc.stderr.read()), daemon=True)]
    for t in readers:
        t.start()
    try:
        proc.stdin.write(input)
        proc.stdin.flush()
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for t in readers:
            t.join(timeout=10)
    return subprocess.CompletedProcess(cmd, proc.returncode, "".join(out), "".join(err))


def _box_command(ref: str, sha: str, run_id: str, login: str, s: dict, box_agents: str,
                 with_profile: bool = False) -> str:
    """The remote command line: names and numbers only, never a secret. Every value is checked before it gets here."""
    if not _BOX_AGENTS.match(box_agents):
        raise ValueError(f"bad box engine path {box_agents!r}")
    # Double quotes, not shlex: "$HOME" must expand on the box (single quotes kept it literal: caught by a test).
    script = f'"{box_agents}/lib/box_build.py"'
    return (f"timeout -k 15 {int(s['timeout_s']) + 600} \"$HOME/.agents/venv/bin/python\" {script} vm "
            f"{shlex.quote(ref)} --sha {sha} --run-id {run_id} --login {login} --timeout {int(s['timeout_s'])} "
            f"--memory-mb {int(s['memory_mb'])} --vcpus {int(s['vcpus'])} --min-disk-gb {float(s['min_disk_gb']):g} "
            f"--reserve-mb {int(s['reserve_mb'])}" + (" --with-profile" if with_profile else ""))


def profile_line_for(repo: str, load_profile=None) -> tuple[str | None, str | None]:
    """(the for_box profile as one base64 line, None) or (None, why there is none). Never raises."""
    import project_profile as pp
    try:
        profile = (load_profile or pp.load_profile)(repo)
        if not isinstance(profile, dict):
            return None, f"{repo} has no execution profile on this Mac"
        line = base64.b64encode(json.dumps(pp.for_box(profile), separators=(",", ":")).encode()).decode()
    except Exception as exc:  # noqa: BLE001 -- a bad profile is a refusal, never a crash
        return None, f"{repo}'s profile can't be sent to the box: {exc}"
    if len(line) > PROFILE_MAX_CHARS:
        return None, f"{repo}'s profile is too big to send to the box ({len(line)} characters)"
    return line, None


def profile_from_line(line: str, repo: str) -> tuple[str | None, str | None]:
    """The box's check of the profile line the Mac sent: (the line, None) or (None, why). O(len(line))."""
    if not line or len(line) > PROFILE_MAX_CHARS:
        return None, "the project's profile line was empty or too big"
    try:
        data = json.loads(base64.b64decode(line, validate=True))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None, "the project's profile line isn't base64 JSON"
    if not isinstance(data, dict) or data.get("repo") != repo or not isinstance(data.get("verify"), list):
        return None, f"the profile sent isn't a profile for {repo}"
    return line, None


def run(ref: str, run_id: str, *, settings: dict | None = None, ssh=ssh_holding_stdin, settle=None, sha: str | None = None,
        box_agents: str = "$HOME/.agents", label_pr=None, record_failure=None, records_dir: Path | None = None,
        host: str = BOX, credit_ready=None, plan_limited=None, load_profile=None) -> dict:
    """One box build, start to settle. Never raises; returns the settled outcome plus the box's numbers."""
    import dispatch_concurrency
    import run_ticket
    import marvin_launcher
    settle = settle or run_ticket.settle
    if record_failure is None:
        import failure_breaker
        record_failure = failure_breaker.record_failure
    repo, number = run_ticket.parse_ticket_arg(ref)
    ref = f"{repo}#{number}"
    settings = settings or dispatch_concurrency.load()
    s = {**dispatch_concurrency.box_settings(settings), "min_disk_gb": settings["guards"]["min_disk_gb"]}
    records = records_dir or RECORDS_DIR
    record = records / f"{run_id}.json"
    started = time.monotonic()
    secrets: list[str] = []
    result: dict = {}
    kind = None
    profile_line: str | None = None   # another project's for_box profile, base64 (marvin#1786); marvin sends none

    def _dispatch_and_classify(login: str, key_file: Path, mode: str, why_msg: str, retry: bool = False) -> tuple[dict, list[str], str | None, dict]:
        """Single VM dispatch and result classification. Returns (outcome, findings, kind, result)."""
        bot, key = _read_secret(BOT_TOKEN), _read_secret(key_file)
        attempt_secrets = [bot, key]
        _bill(run_id, mode, why_msg)
        sha_to_use = sha or engine_sha()
        if not bot or not key or not sha_to_use:
            missing = "the bot token" if not bot else "the Claude login" if not key else "the engine commit"
            return ({"raised": False, "pr_url": None, "env_missing": True,
                    "reason": f"Box build not started: this Mac can't read {missing}"}, [],
                   "no-token-here", {})
        cmd = ["ssh", *SSH_OPTS, host, _box_command(ref, sha_to_use, run_id, login, s, box_agents,
                                                   with_profile=profile_line is not None)]
        stdin_text = f"{bot}\n{key}\n" + (f"{profile_line}\n" if profile_line is not None else "")
        try:
            proc = ssh(cmd, input=stdin_text, capture_output=True, text=True,
                       timeout=int(s["timeout_s"]) + 900)
            rc, out, err, late = proc.returncode, proc.stdout or "", proc.stderr or "", False
        except subprocess.TimeoutExpired as exc:
            rc, out, err, late = None, (exc.stdout or "") if isinstance(exc.stdout, str) else "", "", True
        log_name = f"{run_id}-retry" if retry else run_id
        _save_run_log(log_name, scrub(out + ("\n--- stderr ---\n" + err if err else ""), attempt_secrets))
        outcome, findings, kind_result, result_data = classify(rc, out, ssh_timed_out=late)
        return outcome, findings, kind_result, result_data

    try:
        if not _RUN_ID.match(run_id or ""):
            raise ValueError(f"bad run id {run_id!r}")
        others = len(running(records))
        _write_json(record, {"pid": os.getpid(), "ticket": number, "repo": repo, "run_id": run_id, "machine": BOX,
                             "started": _now().isoformat()})
        login, key_file, mode, why = choose_login(others, settings, credit_ready=credit_ready, plan_limited=plan_limited)
        secrets = [_read_secret(BOT_TOKEN), _read_secret(key_file)]

        no_profile = None
        if repo != run_ticket.REPO:
            profile_line, no_profile = profile_line_for(repo, load_profile)
        if no_profile:
            outcome, findings, kind, result = ({"raised": False, "pr_url": None, "env_missing": True,
                                                "reason": f"Box build not started: {no_profile}"}, [], "bad-profile", {})
        else:
            outcome, findings, kind, result = _dispatch_and_classify(login, key_file, mode, why, retry=False)
        original_outcome = outcome

        if (outcome.get("model_unavailable") and mode == "plan" and
            marvin_launcher.is_usage_limit(outcome.get("reason") or "") and
            settings.get("credit_slots", {}).get(BOX, 0) > 0):
            dispatch_concurrency.mark_plan_limited()
            try:
                ready = bool(credit_ready() if credit_ready else dispatch_concurrency.credit_ready_local())
            except Exception:  # noqa: BLE001
                ready = False
            if ready:
                retry_outcome, retry_findings, retry_kind, retry_result = _dispatch_and_classify(LOGINS[1], API_KEY, "api", "plan-limit", retry=True)
                # If retry fails due to unreadable API key, keep the original outcome instead
                if retry_outcome.get("env_missing") and "Claude login" in retry_outcome.get("reason", ""):
                    pass  # Keep original_outcome
                else:
                    outcome, findings, kind, result = retry_outcome, retry_findings, retry_kind, retry_result
                retry_key = _read_secret(API_KEY)
                if retry_key:
                    secrets.append(retry_key)
    except _Stopped as exc:
        outcome, findings, kind = _infra(f"the Mac-side runner was stopped mid-build ({exc}); the box destroyed the VM "
                                         "when its link closed")[0], [], "infra"
    except Exception as exc:  # noqa: BLE001 -- a crash here must still settle the claim
        outcome, findings, kind = _infra(f"the Mac-side runner crashed: {exc}")[0], [], "infra"
    finally:
        record.unlink(missing_ok=True)
    if kind:
        rest_lane(kind, str(outcome.get("reason")))
    if kind == "infra":
        try:
            record_failure(number, str(outcome["reason"]), **({"project": repo} if repo != run_ticket.REPO else {}))
        except Exception:  # noqa: BLE001
            pass
    try:
        settled = settle(number, outcome, findings, repo=repo, run_id=run_id, claim_label=CLAIM_LABEL)
    except Exception as exc:  # noqa: BLE001
        error = scrub(str(exc), secrets)[:300]
        queued = _queue_settle(number, _scrub_outcome(outcome, secrets), findings, repo=repo, run_id=run_id,
                               claim_label=CLAIM_LABEL, error=error)
        settled = {**outcome, "settle_error": error, "settle_queued": queued}
    if outcome.get("raised"):
        try:
            (label_pr or _label_pr)(outcome["pr_url"], result)
        except Exception as exc:  # noqa: BLE001 -- a label never undoes a PR
            print(f"[box-build] could not label {outcome['pr_url']}: {exc}", file=sys.stderr)
    entry = {"ticket": ref, "run_id": run_id, "raised": bool(outcome.get("raised")), "pr_url": outcome.get("pr_url"),
             "reason": scrub(str(outcome.get("reason") or ""), secrets)[:300], "rest": kind,
             "wall_s": round(time.monotonic() - started, 1),
             **{k: result.get(k) for k in ("vm_wall_s", "host_peak_used_mb", "host_min_available_mb", "vm_peak_rss_mb",
                                           "swept", "refused") if k in result}}
    if isinstance(settled, dict) and "settle_error" in settled:
        entry["settle_error"] = settled["settle_error"]
        entry["settle_queued"] = settled.get("settle_queued", False)
    _append_log(entry)
    return {**(settled if isinstance(settled, dict) else outcome), "box": entry}


def _bill(run_id: str, mode: str, why: str) -> None:
    try:
        BILLING_LOG.parent.mkdir(parents=True, exist_ok=True)
        with BILLING_LOG.open("a") as fh:
            fh.write(json.dumps({"at": _now().strftime("%Y-%m-%dT%H:%M:%SZ"), "task": f"box-{run_id}", "mode": mode,
                                 "why": why, "machine": BOX}) + "\n")
    except OSError:
        pass


def _save_run_log(run_id: str, text: str) -> None:
    try:
        RUN_LOGS.mkdir(parents=True, exist_ok=True)
        (RUN_LOGS / f"{run_id}.log").write_text(text[-2_000_000:])
    except OSError:
        pass


def _label_pr(pr_url: str, result: dict, gh=None) -> None:
    """Mark the PR as built on the box (informational) and say how the run went. Done from the Mac with its own gh."""
    gh = gh or (lambda *a: subprocess.run(["gh", *a], capture_output=True, text=True, timeout=30))
    repo = "/".join(pr_url.split("/")[3:5])
    if gh("pr", "edit", pr_url, "--add-label", PR_LABEL).returncode != 0:
        gh("label", "create", PR_LABEL, "--repo", repo, "--color", "0e8a16",
           "--description", "Built in a disposable VM on mac-mini-2012 (ADR 0069)")
        gh("pr", "edit", pr_url, "--add-label", PR_LABEL)
    numbers = ", ".join(f"{k.replace('_', ' ')} {result[k]}" for k in ("vm_wall_s", "vm_peak_rss_mb", "host_peak_used_mb")
                        if result.get(k) is not None)
    gh("pr", "comment", pr_url, "--body",
       f"Built on {BOX} in a disposable `{IMAGE}` VM, destroyed after the run (ADR 0069). "
       f"It pushed as the bot, so ADR 0064's trust ramp applies: it waits for the owner's Approve until the bot has 5 clean approvals."
       + (f"\n\nRun: {numbers}." if numbers else ""))


def start(ref: str, run_id: str) -> bool:
    """Start `run` detached (ticket_pipeline, right after its claim); True when it started."""
    RUN_LOGS.mkdir(parents=True, exist_ok=True)
    try:
        with open(RUN_LOGS / f"{run_id}.runner.log", "a") as out:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "run", ref, "--run-id", run_id],
                             stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        return True
    except OSError as exc:
        print(f"[box-build] could not start the runner: {exc}", file=sys.stderr)
        return False


# ── the box side ────────────────────────────────────────────────────────────────────────────────────────────────

# The suite runs with one xdist worker per VM vCPU: serially, MARVIN's whole suite outlasts run_ticket's 1200 s test
# limit on the 2012 box (found live on #870's first full run: 63 % at 1200 s). The gate already runs it with -n.
# Test files that need the private ~/.claude, which a build VM never gets: ignored in both the baseline and the verify, so
# the comparison stays fair. test_find_file skips itself once this PR's change to it is on main; then drop it here.
VM_PYTEST_IGNORE = ("lib/tests/test_find_file.py",)
STEP_SCALE = 2.5   # the planner and executor get 2.5 x 900 s in a box VM (sandbox_orchestration.step_timeout)


def vm_command(ref: str, sha: str, run_id: str, workers: int = 4) -> str:
    """What runs inside the VM. Checked values only; the secrets are already exported by vm_run (from stdin)."""
    if not isinstance(workers, int) or isinstance(workers, bool) or not 1 <= workers <= 8:
        raise ValueError("bad worker count")
    if not _REF.match(ref) or not _SHA.match(sha) or not _RUN_ID.match(run_id):
        raise ValueError("bad ticket, engine commit or run id")
    return "; ".join([
        'export PATH="$HOME/.local/bin:/usr/local/bin:$PATH" DISABLE_AUTOUPDATER=1 MARVIN_BOX_BUILD=1 '
        f"MARVIN_STEP_TIMEOUT_SCALE={STEP_SCALE} "
        f"MARVIN_RUN_ID={run_id} PYTEST_ADDOPTS={shlex.quote(' '.join(['-n', str(workers), *('--ignore=' + f for f in VM_PYTEST_IGNORE)]))}",
        # git asks gh for the bot token (GH_TOKEN); repo and global config stay untouched
        "export GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0= "
        "GIT_CONFIG_KEY_1=credential.helper GIT_CONFIG_VALUE_1='!gh auth git-credential'",
        f'login="$(gh api user -q .login 2>/dev/null)"; [ -n "$login" ] || {{ echo "{REFUSED_PREFIX}bot-token-rejected"; '
        "exit 0; }",
        'uid="$(gh api user -q .id 2>/dev/null)"',
        'export GIT_AUTHOR_NAME="$login" GIT_COMMITTER_NAME="$login" '
        'GIT_AUTHOR_EMAIL="$uid+$login@users.noreply.github.com" GIT_COMMITTER_EMAIL="$uid+$login@users.noreply.github.com"',
        f'cd "$HOME/.agents" && git fetch -q origin {sha} && git checkout -q --detach {sha} || '
        f'{{ echo "{REFUSED_PREFIX}engine-sha"; exit 0; }}',
        # another project's profile (marvin#1786): the VM has no private instance, so it is written in from the Mac's
        f'if [ -n "${{{PROFILE_ENV}:-}}" ]; then mkdir -p "$HOME/.agents/instance/config/projects" && '
        f'printf %s "${PROFILE_ENV}" | base64 -d > "$HOME/.agents/instance/config/projects/box-ticket.json" || '
        f'{{ echo "{REFUSED_PREFIX}bad-profile"; exit 0; }}; fi',
        f'"$HOME/.agents/venv/bin/python" lib/run_ticket.py --build-only {shlex.quote(ref)}; rc=$?',
        # the model steps' own records (kind, exit cause, duration, tokens), for whoever reads the run log on the Mac
        'tail -n 6 "$HOME/.claude/logs/launches.jsonl" 2>/dev/null | sed "s/^/LAUNCH /"; exit $rc',
    ])


def _meminfo() -> dict[str, int]:
    out = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v = line.split(":", 1)
            out[k] = int(v.split()[0]) // 1024
    except (OSError, ValueError):
        pass
    return out


def _vm_rss_mb() -> int | None:
    """Resident memory of the build VM's qemu process (one slot, so at most one), or None."""
    for p in Path("/proc").glob("[0-9]*"):
        try:
            if b"guest=run-marvin-build-" in (p / "cmdline").read_bytes():
                for line in (p / "status").read_text().splitlines():
                    if line.startswith("VmRSS:"):
                        return int(line.split()[1]) // 1024
        except (OSError, ValueError):
            continue
    return None


class Sampler:
    """Peak host memory in use and the VM's peak RSS, every `every` seconds, on a thread."""

    def __init__(self, every: float = 2.0, meminfo=_meminfo, vm_rss=_vm_rss_mb):
        self.every, self.meminfo, self.vm_rss = every, meminfo, vm_rss
        self.peak_used = self.min_avail = self.peak_rss = None
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)

    def sample(self) -> None:
        m = self.meminfo()
        if "MemTotal" in m and "MemAvailable" in m:
            used = m["MemTotal"] - m["MemAvailable"]
            self.peak_used = used if self.peak_used is None else max(self.peak_used, used)
            self.min_avail = m["MemAvailable"] if self.min_avail is None else min(self.min_avail, m["MemAvailable"])
        r = self.vm_rss()
        if r is not None:
            self.peak_rss = r if self.peak_rss is None else max(self.peak_rss, r)

    def _loop(self):
        while not self._stop.is_set():
            self.sample()
            self._stop.wait(self.every)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(timeout=5)
        self.sample()


def _acquire_slot(lock_dir: Path, slots: int) -> tuple[int, int] | None:
    """Try to acquire one of `slots` non-blocking flock slots in `lock_dir`. Returns (slot_number, file_object)
    on success (file object has exclusive lock), or None if all are held. Never raises; unwritable dir is treated
    as "all slots busy". Caller must close the file object (lock is released on close)."""
    lock_dir = Path(lock_dir)
    try:
        lock_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    for n in range(slots):
        lock_file = lock_dir / f"slot-{n}.lock"
        try:
            lock = open(lock_file, "a+")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return n, lock
            except OSError:
                lock.close()
        except OSError:
            pass
    return None


def _watch_for_hangup(stdin, kill=os.kill) -> threading.Thread:
    """The dispatching Mac holds our stdin open for the whole run; EOF means it is gone. Then SIGTERM ourselves: the
    handler raises SystemExit in the main thread, and vm_run's cleanup destroys the VM."""
    def wait():
        try:
            while stdin.read(4096):
                pass
        except (OSError, ValueError):
            pass
        kill(os.getpid(), __import__("signal").SIGTERM)
    t = threading.Thread(target=wait, daemon=True)
    t.start()
    return t


def box_vm(ref: str, sha: str, run_id: str, login: str, *, timeout: float, memory_mb: int, vcpus: int,
           min_disk_gb: float, reserve_mb: int, stdin=None, vm=None, meminfo=_meminfo, disk_free_gb=None,
           lock_dir: Path | None = None, sampler=None, watch_stdin: bool = False, with_profile: bool = False) -> dict:
    """Run one ticket build in a fresh VM on this box. Returns the result `vm` prints. Never raises.
    Acquires one of dispatch_concurrency.BOX_MAX_SLOTS slots via non-blocking flock. With multiple slots,
    memory and disk checks are atomic with VM start to prevent overcommit when multiple builds race."""
    if vm is None:
        import vm_run as vm
    import dispatch_concurrency
    stdin = stdin or sys.stdin
    gh_token, key = stdin.readline().rstrip("\n"), stdin.readline().rstrip("\n")   # read first: never left in a pipe
    profile_line = stdin.readline().rstrip("\n") if with_profile else None
    if login not in LOGINS:
        return {"refused": "no-secret", "why": f"unknown login {login!r}"}
    try:
        command = vm_command(ref, sha, run_id, workers=vcpus)
    except ValueError as exc:
        return {"refused": "engine-sha", "why": str(exc)}
    if not gh_token or not key:
        return {"refused": "no-secret", "why": "the bot token or the Claude login was missing on stdin"}
    extra: dict[str, str] = {}
    if with_profile:
        repo = ref.split("#", 1)[0]
        checked, why = profile_from_line(profile_line or "", repo)
        if checked is None:
            return {"refused": "bad-profile", "why": why}
        extra[PROFILE_ENV] = checked
    if watch_stdin:
        _watch_for_hangup(stdin)
    lock_dir = lock_dir or (Path.home() / ".cache" / "marvin" / "box-build-slots")
    slot_info = _acquire_slot(lock_dir, dispatch_concurrency.BOX_MAX_SLOTS)
    if slot_info is None:
        return {"refused": "busy", "why": f"{BOX} is already building {dispatch_concurrency.BOX_MAX_SLOTS} ticket(s) "
                                         f"(all slots in use)"}
    slot_num, lock = slot_info
    try:
        swept = vm.sweep()
        if not vm.golden_path(IMAGE).exists():
            return {"refused": "no-image", "why": "no marvin-build image; run config/mac-mini-2012/build-builder-image.sh",
                    "swept": swept}
        # With multiple slots, hold an admission lock around memory/disk checks and VM start to prevent
        # two concurrent builds from both passing checks before either VM starts (breaking overcommit protection).
        # Single-slot builds don't need this lock.
        admission_lock = None
        if dispatch_concurrency.BOX_MAX_SLOTS > 1:
            try:
                admission_lock_path = lock_dir.parent / "admission.lock"
                admission_lock_path.parent.mkdir(parents=True, exist_ok=True)
                admission_lock = open(admission_lock_path, "a+")
                fcntl.flock(admission_lock, fcntl.LOCK_EX)
            except (OSError, AttributeError):
                pass
        try:
            free = disk_free_gb() if disk_free_gb else shutil.disk_usage(vm.RUNS_DIR if vm.RUNS_DIR.exists()
                                                                         else Path.home()).free / 1e9
            if free < min_disk_gb:
                return {"refused": "disk", "why": f"{free:.0f} GB free for VM disks, minimum {min_disk_gb:g}", "swept": swept}
            avail = meminfo().get("MemAvailable")
            if avail is not None and avail - memory_mb < reserve_mb:
                return {"refused": "memory", "why": f"{avail} MB available; a build VM takes {memory_mb} MB and "
                                                    f"{reserve_mb} MB must stay free for the box's own work", "swept": swept}
            started = time.monotonic()
            with (sampler or Sampler(meminfo=meminfo)) as smp:
                r = vm.run(IMAGE, command, timeout=timeout, memory_mb=memory_mb, vcpus=vcpus,
                           secrets={"GH_TOKEN": gh_token, login: key, **extra})
            out = scrub(r.output or "", [gh_token, key])
            result = {"vm_ok": r.ok, "vm_error": scrub(r.error or "", [gh_token, key])[:300], "exit_code": r.exit_code,
                      "vm_wall_s": round(time.monotonic() - started, 1), "host_peak_used_mb": smp.peak_used,
                      "host_min_available_mb": smp.min_avail, "vm_peak_rss_mb": smp.peak_rss, "swept": swept,
                      "tail": out[-4000:]}
            for line in reversed(out.splitlines()):
                if line.startswith(REFUSED_PREFIX):
                    kind = line[len(REFUSED_PREFIX):].strip()
                    return {**result, "refused": kind if kind in REST_S else "infra", "why": f"in the VM: {kind}"}
                if line.startswith(OUTCOME_PREFIX):
                    try:
                        result["outcome"] = json.loads(line[len(OUTCOME_PREFIX):])
                    except ValueError:
                        pass
                    break
            return result
        finally:
            if admission_lock:
                try:
                    fcntl.flock(admission_lock, fcntl.LOCK_UN)
                except OSError:
                    pass
                admission_lock.close()
    finally:
        try:
            fcntl.flock(lock, fcntl.LOCK_UN)
        except OSError:
            pass
        lock.close()


# ── settle retry queue (#1486) ──────────────────────────────────────────────────────────────────────────────────
# A settle GitHub refused (the gh gate's cooldown, an outage) is queued here and retried by the next scan, so the
# ticket never stays claimed with nobody coming back for it. One file per run, named by its run id: the run id is the
# entry's identity, so removing a settled entry can never remove a newer outcome queued for the same ticket.
# Files are written by atomic rename, so readers need no lock. Only the retry pass locks (SETTLE_LOCK, held across
# every settle() call), so two overlapping scans can't both settle one entry.

SETTLE_LOCK_NAME = ".retry.lock"
_SETTLE_REQUIRED = ("ticket", "repo", "run_id", "claim_label", "outcome")


class SettleQueueUnreadable(OSError):
    """The queue could not be listed: "couldn't look", which a caller releasing claims must not read as empty."""


def _scrub_outcome(outcome: dict, secrets) -> dict:
    return {k: scrub(v, secrets) if isinstance(v, str) else v for k, v in outcome.items()}


def _queue_settle(number: int, outcome: dict, findings, *, repo: str, run_id: str, claim_label: str,
                  error: str = "", queue_dir: Path | None = None) -> bool:
    """Queue a refused settle for the next scan. True when queued; never raises (a failed queue leaves the claim to
    the scan's dead-claim rule, since nothing is running or pending for it)."""
    q = queue_dir or SETTLE_QUEUE_DIR
    name = run_id if _RUN_ID.match(run_id or "") else os.urandom(6).hex()
    now = _now().isoformat()
    try:
        _write_json(q / f"{name}.json", {
            "ticket": int(number), "repo": repo, "run_id": name, "claim_label": claim_label, "outcome": outcome,
            "findings": list(findings or []), "attempts": 1, "first_queued_at": now, "last_attempted_at": now,
            "last_error": error})
        return True
    except (OSError, TypeError, ValueError) as exc:
        print(f"[box-build] could not queue the settle of {repo}#{number}: {exc}", file=sys.stderr)
        return False


def _valid_settle(entry) -> bool:
    return (isinstance(entry, dict) and all(k in entry for k in _SETTLE_REQUIRED)
            and isinstance(entry["repo"], str) and isinstance(entry["ticket"], int)
            and not isinstance(entry["ticket"], bool) and isinstance(entry["outcome"], dict)
            and isinstance(entry["run_id"], str) and bool(_RUN_ID.match(entry["run_id"])))


def _queue_files(q: Path) -> list[Path]:
    """The queue's entry files. Raises SettleQueueUnreadable when the directory exists but can't be listed."""
    try:
        names = os.listdir(q)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise SettleQueueUnreadable(f"settle queue {q} unreadable: {exc}") from exc
    return [q / n for n in sorted(names) if n.endswith(".json") and not n.startswith(".")]


def _read_entry(f: Path):
    """(entry, bad): entry is None when the file vanished (settled meanwhile) or is not a valid entry; bad is True
    only for a file that exists but can never be settled (bad JSON, missing fields)."""
    try:
        text = f.read_text()
    except FileNotFoundError:
        return None, False
    except OSError as exc:
        raise SettleQueueUnreadable(f"settle entry {f} unreadable: {exc}") from exc
    try:
        entry = json.loads(text)
    except ValueError:
        return None, True
    return (entry, False) if _valid_settle(entry) else (None, True)


def pending_settles(queue_dir: Path | None = None) -> list[dict]:
    """Valid queued settles, oldest first. Lockless (entries are replaced atomically), so it never reads a contended
    queue as empty. Raises SettleQueueUnreadable when the queue can't be read. O(entries)."""
    out = []
    for f in _queue_files(queue_dir or SETTLE_QUEUE_DIR):
        entry, _bad = _read_entry(f)
        if entry is not None:
            out.append(entry)
    return sorted(out, key=lambda e: (str(e.get("first_queued_at", "")), e["run_id"]))


def active_tickets(records_dir: Path | None = None, queue_dir: Path | None = None, running_func=None) -> dict:
    """{(repo, ticket): record} of box builds in flight plus settles still queued; a live build wins over a queued
    settle for the same ticket. Raises SettleQueueUnreadable when the queue can't be read."""
    out = {(e["repo"], e["ticket"]): {**e, "pending_settle": True} for e in pending_settles(queue_dir)}
    for rec in (running_func or running)(records_dir or RECORDS_DIR):
        out[(rec.get("repo"), rec.get("ticket"))] = rec
    return out


def retry_pending_settles(settle=None, queue_dir: Path | None = None) -> list[dict]:
    """Retry every queued settle once; one result dict per entry looked at. Never raises.

    The whole pass holds SETTLE_LOCK (non-blocking): a second, overlapping pass gets [{"result": "locked"}] and
    settles nothing, so an entry is settled once. Inside the pass, the newest entry per (repo, ticket) is settled and
    older ones are dropped as superseded; every removal is by the entry's own file, so an outcome queued while the
    pass runs is left for the next one."""
    q = queue_dir or SETTLE_QUEUE_DIR
    try:
        if not q.exists():
            return []
        fh = open(q / SETTLE_LOCK_NAME, "a+")
    except OSError as exc:
        return [{"result": "unreadable", "error": str(exc)[:200]}]
    with fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return [{"result": "locked"}]
        try:
            return _retry_locked(q, settle)
        except Exception as exc:  # noqa: BLE001 -- a side step of the scan: report, never raise
            return [{"result": "unreadable", "error": str(exc)[:200]}]


def _retry_locked(q: Path, settle) -> list[dict]:
    results: list[dict] = []
    groups: dict[tuple, list[tuple[Path, dict]]] = {}
    for f in _queue_files(q):
        entry, bad = _read_entry(f)
        if bad:
            f.unlink(missing_ok=True)
            _append_log({"settle_retry": "invalid_entry", "file": f.name})
            results.append({"run_id": f.stem, "result": "invalid_entry"})
        elif entry is not None:
            groups.setdefault((entry["repo"], entry["ticket"]), []).append((f, entry))
    if not groups:
        return results
    if settle is None:
        import run_ticket
        settle = run_ticket.settle
    for (repo, ticket), items in sorted(groups.items()):
        items.sort(key=lambda fe: (str(fe[1].get("first_queued_at", "")), fe[1]["run_id"]))
        *older, (f, entry) = items
        for old_f, old in older:
            old_f.unlink(missing_ok=True)
            _append_log({"ticket": f"{repo}#{ticket}", "run_id": old["run_id"], "settle_retry": "superseded",
                         "by": entry["run_id"]})
            results.append({"run_id": old["run_id"], "result": "superseded", "by": entry["run_id"]})
        try:
            settled = settle(ticket, entry["outcome"], entry.get("findings", []), repo=repo,
                             run_id=entry["run_id"], claim_label=entry["claim_label"])
            if not isinstance(settled, dict):
                raise TypeError(f"settle returned {type(settled).__name__}, not a dict")
        except Exception as exc:  # noqa: BLE001 -- still refused: keep it queued for the next scan
            err = str(exc)[:300]
            entry = {**entry, "attempts": int(entry.get("attempts", 1)) + 1, "last_attempted_at": _now().isoformat(),
                     "last_error": err}
            try:
                _write_json(f, entry)
            except OSError:
                pass
            results.append({"run_id": entry["run_id"], "result": "retry_failed", "error": err[:120]})
            continue
        f.unlink(missing_ok=True)
        _append_log({"ticket": f"{repo}#{ticket}", "run_id": entry["run_id"], "settle_retry": "settled",
                     "attempts": int(entry.get("attempts", 1)) + 1, "raised": bool(settled.get("raised"))})
        results.append({"run_id": entry["run_id"], "result": "settled", "raised": settled.get("raised")})
    return results


# ── CLI ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def status() -> dict:
    tail = []
    try:
        tail = [json.loads(l) for l in LOG_PATH.read_text().splitlines()[-5:]]
    except (OSError, ValueError):
        pass
    return {"running": running(), "lane_down": lane_down(), "recent": tail}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("start", "run"):
        p = sub.add_parser(name)
        p.add_argument("ref")
        p.add_argument("--run-id", required=True)
        if name == "run":
            p.add_argument("--sha", default=None, help="engine commit for the VM (default: this Mac's, if on GitHub)")
            p.add_argument("--box-agents", default="$HOME/.agents", help="where box_build.py lives on the box")
    v = sub.add_parser("vm")
    v.add_argument("ref")
    v.add_argument("--sha", required=True)
    v.add_argument("--run-id", required=True)
    v.add_argument("--login", required=True)
    v.add_argument("--timeout", type=float, required=True)
    v.add_argument("--memory-mb", type=int, required=True)
    v.add_argument("--vcpus", type=int, required=True)
    v.add_argument("--min-disk-gb", type=float, required=True)
    v.add_argument("--reserve-mb", type=int, required=True)
    v.add_argument("--with-profile", action="store_true", help="a third stdin line holds the project's profile")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    if a.cmd == "start":
        return 0 if start(a.ref, a.run_id) else 1
    if a.cmd == "run":
        import signal
        for sig in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, _on_stop)   # stopped mid-build: settle it, and the box sees its stdin close
        r = run(a.ref, a.run_id, sha=a.sha, box_agents=a.box_agents)
        print(json.dumps(r.get("box", r)))
        return 0 if r.get("raised") else 1
    if a.cmd == "vm":
        import signal
        import vm_run
        for sig in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, vm_run._terminate_cleanly)   # GNU timeout's TERM still runs the VM's cleanup
        r = box_vm(a.ref, a.sha, a.run_id, a.login, timeout=a.timeout, memory_mb=a.memory_mb, vcpus=a.vcpus,
                   min_disk_gb=a.min_disk_gb, reserve_mb=a.reserve_mb, watch_stdin=True, with_profile=a.with_profile)
        tail = r.pop("tail", "")
        if tail:
            print(tail)
        print(RESULT_PREFIX + json.dumps(r), flush=True)
        return 0
    print(json.dumps(status(), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
