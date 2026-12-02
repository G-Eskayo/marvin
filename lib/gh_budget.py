"""Per-caller GitHub API budget tracking (#1463, ticket #XYZ).

Tracks who calls gh, how often per minute, and warns when a caller exceeds its share in that minute
(once per caller per minute, deduped to avoid log spam). The budget doesn't block anything — it's
observability to surface who's bursting.

config/gh_budget.json holds shares_per_minute (per caller) and a default_share_per_minute (for unlisted ones).
Every gh call records itself in state["caller_budget"] using _State()'s existing flock. The gate logs one
"budget_warning" row when the threshold is exceeded, with the caller's total and share that minute.
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import github_usage  # noqa: E402

PATH = Path(__file__).resolve().parents[1] / "config" / "gh_budget.json"

DEFAULTS = {
    "shares_per_minute": {
        "ticket-pipeline": 10,
        "ticket_pipeline": 10,
        "ticket_queue": 8,
        "rework_status": 3,
        "dashboard": 10,
        "MARVIN dashboard app": 10,
        "dashboard-webhook": 6,
        "health": 2,
        "tests": 3,
        "pytest": 3,
        "code-sync": 2,
        "code_sync": 2,
        "merge": 1,
        "cleanup": 1,
    },
    "default_share_per_minute": 2,
}


def validate(raw: dict) -> tuple[dict, list[str]]:
    """The settings with every invalid field replaced by its default, and one sentence per problem."""
    raw = raw if isinstance(raw, dict) else {}
    out = json.loads(json.dumps(DEFAULTS))
    problems: list[str] = []

    shares = raw.get("shares_per_minute")
    if shares is not None and not isinstance(shares, dict):
        problems.append("shares_per_minute must be an object")
    if isinstance(shares, dict):
        for caller, share in shares.items():
            if isinstance(share, (int, float)) and not isinstance(share, bool) and share >= 0:
                out["shares_per_minute"][caller] = share
            else:
                problems.append(f"shares_per_minute.{caller} must be a number >= 0")

    default = raw.get("default_share_per_minute")
    if default is not None:
        if isinstance(default, (int, float)) and not isinstance(default, bool) and default >= 0:
            out["default_share_per_minute"] = default
        else:
            problems.append("default_share_per_minute must be a number >= 0")

    return out, problems


def load(path: Path | None = None) -> dict:
    """Missing, unreadable or invalid settings fall back to the safe defaults, field by field."""
    try:
        raw = json.loads(Path(path or PATH).read_text())
    except (OSError, ValueError):
        return json.loads(json.dumps(DEFAULTS))
    return validate(raw)[0]


def share_for(caller: str | None, config: dict) -> float:
    """The per-minute share for a caller. Normalizes the caller name via github_usage.display_name."""
    name = github_usage.display_name(caller or "")
    shares = config.get("shares_per_minute", {})
    if name in shares:
        return shares[name]
    return config.get("default_share_per_minute", DEFAULTS["default_share_per_minute"])


def _minute_key(ts: float) -> int:
    """The minute bucket for a timestamp (integer minutes since epoch)."""
    return int(ts // 60)


def record(state: dict, caller: str | None, now: float, config: dict) -> tuple[dict, str | None]:
    """Record a gh call and return (new_state, warning_or_None).

    Returns the updated state dict (with caller_budget tracking) and a warning string if the caller
    exceeded its share this minute and hasn't been warned yet this minute. The warning is once per
    (caller, minute) to avoid spam.
    """
    config = config or json.loads(json.dumps(DEFAULTS))
    name = github_usage.display_name(caller or "")
    share = share_for(caller, config)
    minute = _minute_key(now)
    minute_key = f"minute_{minute}"
    caller_key = f"caller_{name}"

    # Initialize tracking if needed
    if "caller_budget" not in state:
        state["caller_budget"] = {}
    budget = state["caller_budget"]

    # Reset old minutes (clean up after 2 minutes of data)
    for key in list(budget.keys()):
        if key.startswith("minute_"):
            try:
                old_minute = int(key.split("_")[1])
                if old_minute < minute - 1:
                    del budget[key]
            except (ValueError, IndexError):
                pass

    # Initialize or update this minute's data
    if minute_key not in budget:
        budget[minute_key] = {"callers": {}, "warned": set()}
    minute_data = budget[minute_key]

    # Increment call count for this caller
    if caller_key not in minute_data["callers"]:
        minute_data["callers"][caller_key] = 0
    minute_data["callers"][caller_key] += 1

    count = minute_data["callers"][caller_key]
    warned = set(minute_data.get("warned") or [])
    minute_data["warned"] = list(warned)  # keep as list in state

    # Check if over share and not yet warned this minute
    warning = None
    if count > share and caller_key not in warned:
        warning = f"budget: {name} used {count:.1f} calls, share is {share:.1f}/min"
        warned.add(caller_key)
        minute_data["warned"] = list(warned)

    state["caller_budget"] = budget
    return state, warning


def main(argv: list[str]) -> int:
    """CLI: not user-facing, here for testability."""
    print(json.dumps(load()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
