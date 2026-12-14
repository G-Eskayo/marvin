"""Plan first, credit only once the plan runs out (Gil, 2026-10-30). A model run that hits the plan's usage limit is
retried at once on the monthly API credit, and the Mac remembers the limit for an hour so its next builds start on the
credit; after that hour the plan is tried again. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_credit_on_plan_limit.py -v
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import dispatch_concurrency as dc  # noqa: E402
import sandbox_orchestration as so  # noqa: E402

KEY = "sk-ant-test-FAKE-894"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
LIMIT_TEXT = "Claude AI usage limit reached|1793390400"
EXHAUSTED = "Your credit balance is too low to access the Anthropic API."


def _home(tmp_path, key=KEY, credit_state=None, plan_state=None):
    (tmp_path / ".claude" / "dispatch").mkdir(parents=True, exist_ok=True)
    if key is not None:
        (tmp_path / ".claude" / ".anthropic-api-key").write_text(key + "\n")
    if credit_state is not None:
        (tmp_path / ".claude" / "dispatch" / "credit-state.json").write_text(json.dumps(credit_state))
    if plan_state is not None:
        (tmp_path / ".claude" / "dispatch" / "plan-state.json").write_text(json.dumps(plan_state))
    return tmp_path


def _at(minutes_ago):
    return (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _plan_usage_row(window_started_at, machine="mac-a", five_pct=18, seven_pct=71):
    """A row for ~/.claude/logs/plan-usage.jsonl: a plan reading where the 5-hour window started at the given time."""
    # For a 5-hour window that started at window_started_at, it resets at window_started_at + 5 hours
    FIVE_HOURS = 5 * 3600
    five_reset = int((window_started_at + timedelta(hours=5)).timestamp())
    # Weekly window for context (can be arbitrary for most tests)
    seven_reset = int((NOW - timedelta(days=3)).timestamp()) + 7 * 24 * 3600
    return {
        "ts": window_started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "machine": machine,
        "source": "statusline",
        "five_hour": {"used_percentage": five_pct, "resets_at": five_reset} if five_pct is not None else None,
        "seven_day": {"used_percentage": seven_pct, "resets_at": seven_reset} if seven_pct is not None else None,
        "limit_hit": [],
    }


# --- the plan's state ------------------------------------------------------------------------------------------------

def test_a_plan_never_marked_has_room(tmp_path):
    assert dc.plan_limited(_home(tmp_path), now=NOW) is False


def test_a_marked_plan_is_limited_for_an_hour_then_tried_again(tmp_path):
    h = _home(tmp_path)
    dc.mark_plan_limited(h, now=NOW - timedelta(minutes=59))
    assert dc.plan_limited(h, now=NOW) is True
    dc.mark_plan_limited(h, now=NOW - timedelta(minutes=61))
    assert dc.plan_limited(h, now=NOW) is False


def test_a_garbled_or_future_dated_plan_state_never_keeps_us_on_the_credit(tmp_path):
    """The wrong way to fail here spends money, so anything odd reads as 'the plan has room'."""
    h = _home(tmp_path / "a")
    (h / ".claude" / "dispatch" / "plan-state.json").write_text("{not json")
    assert dc.plan_limited(h, now=NOW) is False
    assert dc.plan_limited(_home(tmp_path / "b", plan_state={"limited_at": _at(-300)}), now=NOW) is False
    assert dc.plan_limited(_home(tmp_path / "c", plan_state={"limited_at": 5}), now=NOW) is False
    assert dc.plan_limited(_home(tmp_path / "d", plan_state=[]), now=NOW) is False


def test_plan_limited_cli_prints_true_or_false(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(_home(tmp_path)))
    assert dc._cli(["plan-limited"]) == 0 and capsys.readouterr().out.strip() == "false"
    dc.mark_plan_limited()
    assert dc._cli(["plan-limited"]) == 0 and capsys.readouterr().out.strip() == "true"


# --- window-based early expiry: a mark expires when a new 5-hour window opens ----------------------------------

def test_1_a_marked_plan_with_no_usage_log_stays_marked_until_the_hour_expires(tmp_path):
    """No plan-usage.jsonl: the age-based expiry is the only check."""
    h = _home(tmp_path)
    dc.mark_plan_limited(h, now=NOW - timedelta(minutes=59))
    assert dc.plan_limited(h, now=NOW) is True


def test_2_a_marked_plan_expires_early_when_a_new_5hour_window_opens(tmp_path):
    """When plan-usage.jsonl shows a 5-hour window that opened after the mark, the mark is stale."""
    h = _home(tmp_path)
    # Mark the plan limited 10 minutes ago
    mark_time = NOW - timedelta(minutes=10)
    dc.mark_plan_limited(h, now=mark_time)
    # Create a plan-usage.jsonl with a window that opened just now (after the mark)
    log = h / ".claude" / "logs" / "plan-usage.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    window_start = NOW  # window started just now, after the mark
    row = _plan_usage_row(window_start)
    log.write_text(json.dumps(row) + "\n")
    # The mark should be expired because the window is newer
    assert dc.plan_limited(h, now=NOW) is False


def test_3_a_marked_plan_stays_limited_if_the_window_is_older_than_the_mark(tmp_path):
    """If the current window opened before the mark, the mark is still fresh."""
    h = _home(tmp_path)
    mark_time = NOW
    dc.mark_plan_limited(h, now=mark_time)
    # Create a plan-usage.jsonl with a window that opened 10 minutes ago (before the mark)
    log = h / ".claude" / "logs" / "plan-usage.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    window_start = NOW - timedelta(minutes=10)  # window opened before the mark
    row = _plan_usage_row(window_start)
    log.write_text(json.dumps(row) + "\n")
    # The mark should still be active because the window is older
    assert dc.plan_limited(h, now=NOW) is True


def test_4_a_marked_plan_with_no_current_window_stays_limited_by_age(tmp_path):
    """If plan-usage.jsonl exists but has no current open window, use age-based expiry only."""
    h = _home(tmp_path)
    mark_time = NOW - timedelta(minutes=30)
    dc.mark_plan_limited(h, now=mark_time)
    # Create a plan-usage.jsonl with a closed window (resets_at in the past)
    log = h / ".claude" / "logs" / "plan-usage.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    past_time = NOW - timedelta(hours=10)
    row = _plan_usage_row(past_time)
    log.write_text(json.dumps(row) + "\n")
    # Still limited because age is only 30 minutes (< 60 minutes)
    assert dc.plan_limited(h, now=NOW) is True


def test_5_a_marked_plan_expires_after_an_hour_even_with_a_window(tmp_path):
    """Age-based expiry still applies: a 61-minute-old mark expires regardless of the window."""
    h = _home(tmp_path)
    mark_time = NOW - timedelta(minutes=61)
    dc.mark_plan_limited(h, now=mark_time)
    # Create a plan-usage.jsonl with a window that opened before the mark
    log = h / ".claude" / "logs" / "plan-usage.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    window_start = NOW - timedelta(minutes=70)
    row = _plan_usage_row(window_start)
    log.write_text(json.dumps(row) + "\n")
    # Expired because the age is 61 minutes (> 60 minutes)
    assert dc.plan_limited(h, now=NOW) is False


def test_6_no_window_in_summarize_means_no_early_expiry(tmp_path):
    """If plan_usage.summarize finds no current window, early expiry doesn't apply."""
    h = _home(tmp_path)
    mark_time = NOW - timedelta(minutes=10)
    dc.mark_plan_limited(h, now=mark_time)
    # Create a plan-usage.jsonl that summarizes with no current window
    log = h / ".claude" / "logs" / "plan-usage.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    # Add a row from far in the past so no window is "current"
    past_time = NOW - timedelta(hours=100)
    row = _plan_usage_row(past_time)
    log.write_text(json.dumps(row) + "\n")
    # Still limited by age (10 minutes)
    assert dc.plan_limited(h, now=NOW) is True


def test_7_malformed_plan_usage_log_does_not_break_plan_limited(tmp_path):
    """If plan-usage.jsonl is unreadable or malformed, plan_limited falls back to age-based only."""
    h = _home(tmp_path)
    mark_time = NOW - timedelta(minutes=10)
    dc.mark_plan_limited(h, now=mark_time)
    # Create a malformed log
    log = h / ".claude" / "logs" / "plan-usage.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("not valid json\n")
    # Still limited by age
    assert dc.plan_limited(h, now=NOW) is True


def test_8_bad_started_at_parsing_does_not_break_plan_limited(tmp_path, monkeypatch):
    """If the window's started_at cannot be parsed, plan_limited falls back to age-based only."""
    h = _home(tmp_path)
    mark_time = NOW - timedelta(minutes=10)
    dc.mark_plan_limited(h, now=mark_time)
    # Create a valid log
    log = h / ".claude" / "logs" / "plan-usage.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    row = _plan_usage_row(NOW)  # window that opened just now (after the mark)
    log.write_text(json.dumps(row) + "\n")
    # Monkeypatch plan_usage.summarize to return a bad started_at
    import plan_usage
    def bad_summarize(rows, now=None):
        return {"five_hour": {"current": {"started_at": "garbage"}}}
    monkeypatch.setattr(plan_usage, "summarize", bad_summarize)
    # Even though the window opened after the mark, parse failure makes window_start = None,
    # so we fall back to age-based check; mark is still active (10 minutes old)
    assert dc.plan_limited(h, now=NOW) is True


def test_credit_env_needs_a_key_and_no_recent_credit_failure(tmp_path):
    env = dc.credit_env(_home(tmp_path / "a"), base={"CLAUDE_CODE_OAUTH_TOKEN": "plan", "PATH": "/bin"}, now=NOW)
    assert env["ANTHROPIC_API_KEY"] == KEY and "CLAUDE_CODE_OAUTH_TOKEN" not in env and env["PATH"] == "/bin"
    assert dc.credit_env(_home(tmp_path / "b", key=None), base={}, now=NOW) is None
    spent = {"ok": False, "why": "credit-exhausted", "at": _at(30)}
    assert dc.credit_env(_home(tmp_path / "c", credit_state=spent), base={}, now=NOW) is None


# --- _launch: the switch, mid-run ------------------------------------------------------------------------------------

class _Result:
    def __init__(self, exit_code=0, text="done", cost=0.5):
        self.exit_code, self.text, self.stderr, self.cost_usd = exit_code, text, "", cost


@pytest.fixture
def launches(tmp_path, monkeypatch):
    """Records every launch's env; answers from a queue of results."""
    home = _home(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "plan-token")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    calls, queue = [], []

    def fake_launch(kind, prompt, *, ticket=None, env=None, **kw):
        calls.append(dict(env) if env is not None else None)
        return queue.pop(0)
    monkeypatch.setattr(so.marvin_launcher, "launch", fake_launch)

    def billing():
        log = home / ".claude" / "logs" / "builder-billing.jsonl"
        return [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
    return {"home": home, "calls": calls, "queue": queue, "billing": billing}


def _on_credit(env):
    return env is not None and env.get("ANTHROPIC_API_KEY") == KEY and "CLAUDE_CODE_OAUTH_TOKEN" not in env


def test_a_plan_with_room_runs_once_on_the_plan(launches):
    launches["queue"].append(_Result())
    assert so._launch("executor", "p", ticket_ref="o/r#1") == ("done", 0.5)
    assert len(launches["calls"]) == 1 and not _on_credit(launches["calls"][0])
    assert launches["billing"]() == []


def test_hitting_the_plan_limit_retries_the_same_run_on_the_credit(launches):
    launches["queue"] += [_Result(1, LIMIT_TEXT, 0), _Result(text="built on credit", cost=1.2)]
    assert so._launch("executor", "p", ticket_ref="o/r#7") == ("built on credit", 1.2)
    assert len(launches["calls"]) == 2 and _on_credit(launches["calls"][1])
    assert dc.plan_limited(launches["home"]) is True
    assert launches["billing"]()[-1] == {**launches["billing"]()[-1], "task": "o/r#7", "mode": "api", "why": "plan-limit"}


def test_while_the_plan_is_limited_runs_start_on_the_credit(launches):
    dc.mark_plan_limited(launches["home"])
    launches["queue"].append(_Result())
    so._launch("planner", "p", ticket_ref="o/r#2")
    assert len(launches["calls"]) == 1 and _on_credit(launches["calls"][0])


def test_a_failure_that_isnt_the_plan_limit_is_not_retried_and_doesnt_mark_the_plan(launches):
    launches["queue"].append(_Result(1, "Error: tool crashed", 0))
    with pytest.raises(so.ModelRunFailed):
        so._launch("executor", "p", ticket_ref="o/r#3")
    assert len(launches["calls"]) == 1 and dc.plan_limited(launches["home"]) is False


def test_the_plan_limit_with_no_key_fails_as_before_but_remembers_the_limit(launches):
    (launches["home"] / ".claude" / ".anthropic-api-key").unlink()
    launches["queue"].append(_Result(1, LIMIT_TEXT, 0))
    with pytest.raises(so.ModelRunFailed) as exc:
        so._launch("executor", "p", ticket_ref="o/r#4")
    assert exc.value.usage_limit and len(launches["calls"]) == 1
    assert dc.plan_limited(launches["home"]) is True


def test_a_spent_credit_closes_the_credit_and_the_run_fails_as_a_usage_limit(launches):
    launches["queue"] += [_Result(1, LIMIT_TEXT, 0), _Result(1, EXHAUSTED, 0)]
    with pytest.raises(so.ModelRunFailed) as exc:
        so._launch("executor", "p", ticket_ref="o/r#5")
    assert exc.value.usage_limit
    state = json.loads((launches["home"] / ".claude" / "dispatch" / "credit-state.json").read_text())
    assert state["ok"] is False and state["why"] == "credit-exhausted"
    assert dc.credit_ready_local(launches["home"]) is False
    assert launches["billing"]()[-1]["why"] == "credit-exhausted"


def test_a_run_already_on_the_credit_is_never_retried(launches, monkeypatch):
    """builder_auth.sh put the whole build on the credit: a limit now is the credit's, not the plan's."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    launches["queue"].append(_Result(1, LIMIT_TEXT, 0))
    with pytest.raises(so.ModelRunFailed):
        so._launch("executor", "p", ticket_ref="o/r#6")
    assert len(launches["calls"]) == 1 and dc.plan_limited(launches["home"]) is False


def test_a_callers_own_env_is_kept_on_the_credit_retry(launches):
    launches["queue"] += [_Result(1, LIMIT_TEXT, 0), _Result()]
    so._launch("executor", "p", ticket_ref="o/r#8", env={"DEVELOPER_DIR": "/X", "CLAUDE_CODE_OAUTH_TOKEN": "plan"})
    retry = launches["calls"][1]
    assert retry["DEVELOPER_DIR"] == "/X" and _on_credit(retry)


def test_the_key_never_reaches_the_billing_log(launches):
    launches["queue"] += [_Result(1, LIMIT_TEXT, 0), _Result()]
    so._launch("executor", "p", ticket_ref="o/r#9")
    log = launches["home"] / ".claude" / "logs" / "builder-billing.jsonl"
    assert KEY not in log.read_text()


# 2026-12-02: the plan said "You've hit your 5-hour limit · resets 5:30pm (America/Denver)" and the credit never took
# over, because this class only knew "hit your limit". One classifier now (marvin_launcher._USAGE_LIMIT) decides it.
import pytest as _pytest  # noqa: E402
from sandbox_orchestration import ModelRunFailed as _MRF  # noqa: E402


@_pytest.mark.parametrize("text", [
    "You've hit your 5-hour limit · resets 5:30pm (America/Denver)",
    "You've hit your 5-hour limit",
    "You've hit your session limit · resets 12:10am (America/Denver)",
    "You've hit your weekly limit",
    "YOU'VE HIT YOUR 5-HOUR LIMIT",
    "Claude AI usage limit reached|1760000000",
    "HTTP 429 rate limit exceeded",
    "the API is overloaded",
    "quota exceeded for this key",
])
def test_every_plan_limit_wording_counts_as_a_usage_limit(text):
    assert _MRF("ticket-planner", 1, text).usage_limit


@_pytest.mark.parametrize("text", [
    "SyntaxError: invalid syntax",
    "pytest: 3 failed",
    "the time limit of the test was raised",   # 'limit' alone is not a plan limit
    "hit your head on the desk",
    "",
])
def test_ordinary_failures_are_not_usage_limits(text):
    assert not _MRF("ticket-planner", 1, text).usage_limit
