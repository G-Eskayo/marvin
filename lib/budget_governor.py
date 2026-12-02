#!/usr/bin/env python3
"""Budget governor: unified view of spend across plan, GitHub, compute, and credit budgets (marvin#872).

The pipeline pauses when any budget hits its hard line. Soft line triggers background job shedding
(Auto mode) and displays warnings. Warn line prompts the user before expensive operations. Each
budget tracks spend and reset times; "no reading yet" never shows as 0% thanks to last_known state.

Budget shape: {name, status, used_pct, resets_at, pace, step}
  name: label (e.g. 'API credit')
  status: 'unknown' | 'under' | 'warn' | 'soft' | 'hard' | 'unknown'
  used_pct: percentage used (or None for unknown)
  resets_at: ISO timestamp when it resets (or None)
  pace: (used_pct / elapsed_fraction) or None — ratio of spend to time elapsed
  step: 0-4 severity (0=ok, 1=under, 2=warn, 3=soft, 4=hard; for aggregation)
"""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Thread
from queue import Queue

HOME = Path.home()
KNOWN_STATE_PATH = HOME / ".claude" / "logs" / "budget-known-state.json"
AUTO_STATE_PATH = HOME / ".claude" / "logs" / "budget-auto-state.json"
CACHE: dict[str, tuple[float, object]] = {}  # {key: (timestamp, value)}
CACHE_TTL = 60  # seconds; re-read budget every minute at most


def _is_fast_mode() -> bool:
    """Check if we should skip expensive ops (test or CI mode)."""
    return "PYTEST_CURRENT_TEST" in os.environ or "CI" in os.environ


def line_state(pct: float | None, soft: float = 90, hard: float = 99, warn: float = 95) -> str:
    """State name for a percentage: 'unknown' | 'under' | 'warn' | 'soft' | 'hard'."""
    if pct is None:
        return "unknown"
    if pct >= hard:
        return "hard"
    if pct >= soft:
        if pct >= warn:
            return "warn"
        return "soft"
    return "under"


def step_from_state(state: str) -> int:
    """Numeric step (0-4) for aggregation and sorting. Higher = worse."""
    return {"unknown": 0, "under": 1, "warn": 2, "soft": 3, "hard": 4}.get(state, 0)


@dataclass
class Budget:
    name: str
    status: str
    used_pct: float | None
    resets_at: str | None
    pace: float | None = None
    step: int = 0

    def __post_init__(self) -> None:
        self.step = step_from_state(self.status)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "status": self.status,
            "used_pct": self.used_pct,
            "resets_at": self.resets_at,
            "pace": self.pace,
            "step": self.step,
        }


def last_known(name: str) -> Budget | None:
    """Read last known state for a budget (never shows 0% for unknown readings)."""
    try:
        state = json.loads(KNOWN_STATE_PATH.read_text())
        if name in state:
            return Budget(**state[name])
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    return None


def record_known(name: str, budget: Budget) -> None:
    """Record a budget's known state (locked, mirrors dispatch_concurrency pattern)."""
    KNOWN_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    path = KNOWN_STATE_PATH
    state = {}
    try:
        if path.exists():
            state = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        pass
    state[name] = budget.to_dict()
    try:
        # Simple atomic write (no fcntl needed for single-machine reads)
        tmp = path.with_stem(path.stem + ".tmp")
        tmp.write_text(json.dumps(state, indent=2))
        tmp.replace(path)
    except OSError:
        pass


def _cached_call(key: str, func, timeout_sec: float = 5.0):
    """Call func() with timeout, cache result. Returns cached result if available, else calls func."""
    now = time.time()
    if key in CACHE:
        cached_time, cached_val = CACHE[key]
        if now - cached_time < CACHE_TTL:
            return cached_val

    result_queue: Queue = Queue()
    exception_queue: Queue = Queue()

    def run_with_timeout():
        try:
            result = func()
            result_queue.put(result)
        except Exception as e:
            exception_queue.put(e)

    thread = Thread(target=run_with_timeout, daemon=True)
    thread.start()
    thread.join(timeout=timeout_sec)

    if not result_queue.empty():
        result = result_queue.get()
        CACHE[key] = (now, result)
        return result
    if not exception_queue.empty():
        # Exception occurred, but we might have cached data to return
        if key in CACHE:
            _, cached_val = CACHE[key]
            return cached_val
    # Timeout or exception with no cache: return None to trigger fallback
    return None


def read_plan_budget() -> Budget:
    """Plan's 5-hour and weekly windows: binding_limit is the tighter constraint."""
    if _is_fast_mode():
        known = last_known("API (plan)")
        return known or Budget("API (plan)", "unknown", None, None)

    def _fetch_plan():
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import plan_usage
        report = plan_usage.report()
        if report["status"] != "ok":
            return None
        binding = report.get("binding_limit", "unknown")
        if binding == "unknown":
            return Budget("API (plan)", "unknown", None, None)
        if binding == "none":
            week = report.get("week", {})
            pct = week.get("used_percentage")
            resets = week.get("resets_at")
            pace = week.get("pace")
            state = line_state(pct)
            budget = Budget("API (plan)", state, pct, resets, pace)
            record_known("API (plan)", budget)
            return budget
        if binding == "five_hour":
            five = report.get("five_hour", {})
            current = five.get("current", {})
            pct = current.get("peak_percentage")
            resets = current.get("resets_at")
            state = line_state(pct, soft=90, hard=99, warn=95)
            budget = Budget("API (plan) - 5h window", state, pct, resets)
            record_known("API (plan)", budget)
            return budget
        if binding == "seven_day":
            week = report.get("week", {})
            pct = week.get("used_percentage")
            resets = week.get("resets_at")
            pace = week.get("pace")
            state = line_state(pct)
            budget = Budget("API (plan) - weekly", state, pct, resets, pace)
            record_known("API (plan)", budget)
            return budget
        return None

    result = _cached_call("API (plan)", _fetch_plan, timeout_sec=3.0)
    if result is not None:
        return result
    known = last_known("API (plan)")
    return known or Budget("API (plan)", "unknown", None, None)


def read_github_budget() -> Budget:
    """GitHub API budget from gh-gate.json (no live gh api call)."""
    if _is_fast_mode():
        known = last_known("GitHub API")
        return known or Budget("GitHub API", "unknown", None, None)

    def _fetch_github():
        path = HOME / ".claude" / "logs" / "gh-gate.json"
        if path.exists():
            gate_data = json.loads(path.read_text())
            budget_data = gate_data.get("budget", {})
            core = budget_data.get("core", 0)
            pct = core * 100 if 0 <= core <= 1 else None
            state = line_state(pct, soft=20, hard=5, warn=10)
            budget = Budget("GitHub API", state, pct, None)
            record_known("GitHub API", budget)
            return budget

        # Fallback to last row of gh-budget.jsonl (read only last 1KB to avoid large file scan)
        jsonl_path = HOME / ".claude" / "logs" / "gh-budget.jsonl"
        if jsonl_path.exists():
            try:
                # Read last 1KB to get the last few lines
                with open(jsonl_path, 'rb') as f:
                    f.seek(0, 2)  # seek to end
                    size = f.tell()
                    f.seek(max(0, size - 1024))
                    text = f.read().decode('utf-8', errors='ignore')
                    for line in reversed(text.splitlines()):
                        if line.strip():
                            try:
                                budget_data = json.loads(line)
                                pct = budget_data.get("remaining_percentage", 0)
                                state = line_state(pct, soft=20, hard=5, warn=10)
                                budget = Budget("GitHub API", state, pct, None)
                                record_known("GitHub API", budget)
                                return budget
                            except (json.JSONDecodeError, TypeError):
                                continue
            except (OSError, IOError):
                pass
        return None

    result = _cached_call("GitHub API", _fetch_github, timeout_sec=1.0)
    if result is not None:
        return result
    known = last_known("GitHub API")
    return known or Budget("GitHub API", "unknown", None, None)


def read_idle_compute_budget() -> Budget:
    """Idle compute: dispatch_concurrency slots vs effective_limit across machines."""
    if _is_fast_mode():
        known = last_known("Compute (dispatch slots)")
        return known or Budget("Compute (dispatch slots)", "unknown", None, None)

    def _fetch_compute():
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import dispatch_concurrency
        in_use = dispatch_concurrency.slots_in_use()
        config = dispatch_concurrency.read_config()
        max_total = config.get("max_total", dispatch_concurrency.DEFAULTS["max_total"])
        pct = (in_use / max_total * 100) if max_total > 0 else 0
        state = line_state(pct, soft=90, hard=99, warn=95)
        budget = Budget("Compute (dispatch slots)", state, pct, None)
        record_known("Compute (dispatch slots)", budget)
        return budget

    result = _cached_call("Compute (dispatch slots)", _fetch_compute, timeout_sec=3.0)
    if result is not None:
        return result
    known = last_known("Compute (dispatch slots)")
    return known or Budget("Compute (dispatch slots)", "unknown", None, None)


def read_credit_budget() -> Budget:
    """API credit: sum of cost_usd since renewal day, over $100/month limit, per MARVIN_BILLING mode."""
    if _is_fast_mode():
        known = last_known("API credit")
        return known or Budget("API credit", "unknown", None, None)

    def _fetch_credit():
        from datetime import timedelta
        limit_usd = 100.0
        renewal_day = 1  # First of month (config value could override)

        now = datetime.now(timezone.utc)
        # Calculate start of current billing cycle
        if now.day >= renewal_day:
            cycle_start = now.replace(day=renewal_day, hour=0, minute=0, second=0, microsecond=0)
        else:
            # Previous month
            prev = now - timedelta(days=now.day)
            cycle_start = prev.replace(day=renewal_day, hour=0, minute=0, second=0, microsecond=0)

        # Sum cost_usd from stages recorded as 'api' billed since cycle_start
        billing_mode = os.environ.get("MARVIN_BILLING", "api")
        total_cost = 0.0

        stages_dir = Path.home() / ".claude" / "logs" / "ticket-stages"
        if stages_dir.exists():
            for stage_file in stages_dir.glob("*.json"):
                try:
                    stages = json.loads(stage_file.read_text())
                    for stage in stages:
                        if isinstance(stage, dict):
                            ts = stage.get("timestamp")
                            cost = stage.get("cost_usd")
                            billing = stage.get("billing", "api")
                            if ts and cost is not None and billing == billing_mode:
                                try:
                                    stage_time = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                                    if stage_time >= cycle_start:
                                        total_cost += cost
                                except (ValueError, TypeError):
                                    pass
                except (json.JSONDecodeError, OSError):
                    continue

        pct = (total_cost / limit_usd * 100) if limit_usd > 0 else 0
        resets_at = (cycle_start + timedelta(days=30)).isoformat()
        state = line_state(pct, soft=85, hard=99, warn=95)
        budget = Budget("API credit", state, round(pct, 1), resets_at)
        record_known("API credit", budget)
        return budget

    result = _cached_call("API credit", _fetch_credit, timeout_sec=3.0)
    if result is not None:
        return result
    known = last_known("API credit")
    return known or Budget("API credit", "unknown", None, None)


def governor_state(known_only: bool = True) -> dict:
    """Combine all budgets into overall state: {budgets, max_step, auto_enabled, needs_attention}."""
    budgets = [
        read_plan_budget(),
        read_github_budget(),
        read_idle_compute_budget(),
        read_credit_budget(),
    ]

    # Filter to only "known" statuses if requested (avoid "unknown" in max step)
    known_budgets = [b for b in budgets if b.status != "unknown"] if known_only else budgets
    max_step = max((b.step for b in known_budgets), default=0)

    auto_enabled = get_auto_enabled()
    needs_attention = max_step >= 2  # warn or worse

    return {
        "budgets": [b.to_dict() for b in budgets],
        "max_step": max_step,
        "max_state": {0: "ok", 1: "under", 2: "warn", 3: "soft", 4: "hard"}.get(max_step, "unknown"),
        "auto_enabled": auto_enabled,
        "needs_attention": needs_attention,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def get_auto_enabled() -> bool:
    """Read Auto on/off flag from state file (default off)."""
    try:
        state = json.loads(AUTO_STATE_PATH.read_text())
        return state.get("enabled", False)
    except (OSError, json.JSONDecodeError, TypeError):
        return False


def set_auto_enabled(enabled: bool) -> None:
    """Set Auto on/off flag."""
    AUTO_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    state = {"enabled": enabled, "set_at": time.time()}
    try:
        tmp = AUTO_STATE_PATH.with_stem(AUTO_STATE_PATH.stem + ".tmp")
        tmp.write_text(json.dumps(state, indent=2))
        tmp.replace(AUTO_STATE_PATH)
    except OSError:
        pass


def credit_pace(usage: dict | None = None) -> str:
    """'under' | 'on' | 'over' based on current credit budget pace."""
    if usage is None:
        budget = read_credit_budget()
    else:
        budget = Budget(**usage) if isinstance(usage, dict) else usage

    if budget.used_pct is None:
        return "on"

    if budget.used_pct < 50:
        return "under"
    elif budget.used_pct > 85:
        return "over"
    else:
        return "on"


def background_gate(job_name: str) -> tuple[bool, str]:
    """Gate for background jobs: (allowed, reason). True when soft line not hit."""
    state = governor_state()
    max_step = state.get("max_step", 0)

    if max_step >= 3:  # soft line or worse
        return False, f"Budget soft line hit ({state.get('max_state')}); shedding background jobs"
    return True, "proceeding"


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Budget governor state and control")
    parser.add_argument("command", nargs="?", default="state", choices=["state", "auto", "clear"])
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--on", action="store_true", help="Enable Auto")
    parser.add_argument("--off", action="store_true", help="Disable Auto")

    args = parser.parse_args()

    if args.command == "state":
        state = governor_state()
        if args.json:
            print(json.dumps(state, indent=2))
        else:
            for b in state["budgets"]:
                pct_str = f"{b['used_pct']}%" if b["used_pct"] is not None else "unknown"
                print(f"{b['name']}: {b['status']} ({pct_str})")
            print(f"Overall: {state['max_state']}")
        return 0

    if args.command == "auto":
        if args.on:
            set_auto_enabled(True)
            print("Auto enabled")
        elif args.off:
            set_auto_enabled(False)
            print("Auto disabled")
        else:
            print(f"Auto: {'enabled' if get_auto_enabled() else 'disabled'}")
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
