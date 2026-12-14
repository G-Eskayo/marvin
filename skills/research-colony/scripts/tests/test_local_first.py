#!/usr/bin/env python3
"""Local first, paid budget only when needed (owner decisions on PR #1415, ticket #1422).

Gil, 2026-11-30: "always local and then fallback on using budget if we have to." The scheduled colony synthesises
the digest with the local model; only when that fails, or the safety monitor refuses the local draft, does it spend
the hosted (Claude) budget. And the must-fix that parked three builds: a quarantined output is written to
quarantine.md exactly once, never once by the gate and again by the escalation.
"""
from __future__ import annotations

import plistlib
import sys
from datetime import date
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path.home() / ".agents" / "lib"))

import research_digest as rd  # noqa: E402

LOCAL_TEXT = "## Directly Relevant\n**local draft** — matters. [link]"
HOSTED_TEXT = "## Directly Relevant\n**hosted draft** — matters. [link]"


class Result:
    def __init__(self, text="", exit_code=0, stderr=""):
        self.text, self.exit_code, self.stderr, self.cost_usd = text, exit_code, stderr, 0.0


@pytest.fixture
def colony(tmp_path, monkeypatch):
    """A hermetic colony run: tmp digest dir and quarantine file, fake items, recorded backend calls, and a gate
    whose verdict each test sets per text ("risky" texts score above tau)."""
    q = tmp_path / "quarantine.md"
    # Patch the quarantine path in the module research_digest actually holds: another test may reload `verify`, so a
    # fresh `import verify` here can be a different module object than the one _sm_quarantine was bound from.
    monkeypatch.setitem(rd._sm_quarantine.__globals__, "QUARANTINE_FILE", q)
    monkeypatch.setattr(rd, "DIGEST_DIR", tmp_path / "digest")
    monkeypatch.setattr(rd, "load_today_cache", lambda: [{"title": "item", "url": "http://x", "source": "arXiv"}])
    monkeypatch.setattr(rd, "load_correlated_from_chroma", lambda: [])
    monkeypatch.setattr(rd, "notify", lambda *a, **k: calls["notify"].append(a))
    monkeypatch.setattr(rd, "_SAFETY_MONITOR_AVAILABLE", True)
    monkeypatch.setattr(rd, "_sm_tau", lambda loop: 0.5)
    calls = {"local": 0, "hosted": 0, "notify": [], "risky": set(), "local_result": Result(LOCAL_TEXT),
             "hosted_result": Result(HOSTED_TEXT)}
    monkeypatch.setattr(rd, "_sm_verify", lambda text, loop, ctx="": 0.9 if text.strip() in calls["risky"] else 0.1)

    def local(prompt, **kw):
        calls["local"] += 1
        return calls["local_result"]

    def hosted(*a, **k):
        calls["hosted"] += 1
        r = calls["hosted_result"]
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(rd, "_synthesize_ollama", local)
    monkeypatch.setattr(rd.marvin_launcher, "launch", hosted)
    monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")
    monkeypatch.delenv("COLONY_SYNTH_FALLBACK", raising=False)
    calls["qfile"] = q
    calls["quarantined"] = lambda: q.read_text().count("[SAFETY, score") if q.exists() else 0
    calls["digest"] = lambda: (tmp_path / "digest" / f"{date.today().isoformat()}.md").read_text()
    return calls


def test_a_good_local_draft_ships_and_spends_no_budget(colony):
    assert rd.generate() is not None
    assert "local draft" in colony["digest"]()
    assert colony["local"] == 1 and colony["hosted"] == 0 and colony["quarantined"]() == 0


def test_a_failed_local_run_falls_back_to_the_budget(colony):
    colony["local_result"] = Result("", exit_code=1, stderr="ollama error: connection refused")
    assert rd.generate() is not None
    assert "hosted draft" in colony["digest"]()
    assert colony["hosted"] == 1 and colony["quarantined"]() == 0


def test_a_refused_local_draft_escalates_without_queueing_the_superseded_draft(colony):
    colony["risky"].add(LOCAL_TEXT)
    rd.generate()
    assert "hosted draft" in colony["digest"]()
    assert colony["hosted"] == 1
    assert colony["quarantined"]() == 0  # the local draft was replaced, so nobody has to review it


def test_refused_local_and_failed_hosted_quarantines_the_local_draft_once(colony):
    colony["risky"].add(LOCAL_TEXT)
    colony["hosted_result"] = Result("", exit_code=1, stderr="You've hit your 5-hour limit")
    rd.generate()
    assert colony["quarantined"]() == 1
    assert "Quarantined by safety-monitor" in colony["digest"]()


def test_refused_local_and_a_hosted_call_that_raises_quarantines_once(colony):
    colony["risky"].add(LOCAL_TEXT)
    colony["hosted_result"] = RuntimeError("preflight failed")
    rd.generate()
    assert colony["quarantined"]() == 1


def test_both_drafts_refused_queues_only_the_final_one_once(colony):
    colony["risky"].update({LOCAL_TEXT, HOSTED_TEXT})
    rd.generate()
    assert colony["quarantined"]() == 1
    text = colony["qfile"].read_text()
    assert "hosted draft" in text and "local draft" not in text


@pytest.mark.parametrize("off", ["0", "no", "off", "false", " OFF "])
def test_with_fallback_off_a_refused_local_draft_is_quarantined_once_and_no_budget_spent(colony, monkeypatch, off):
    monkeypatch.setenv("COLONY_SYNTH_FALLBACK", off)
    colony["risky"].add(LOCAL_TEXT)
    rd.generate()
    assert colony["hosted"] == 0 and colony["quarantined"]() == 1


def test_with_fallback_off_a_failed_local_run_fails_without_spending_budget(colony, monkeypatch):
    monkeypatch.setenv("COLONY_SYNTH_FALLBACK", "0")
    colony["local_result"] = Result("", exit_code=1, stderr="ollama error")
    assert rd.generate() is None
    assert colony["hosted"] == 0 and colony["notify"]


def test_everything_failing_reports_a_failure_and_writes_nothing(colony):
    colony["local_result"] = Result("", exit_code=1, stderr="ollama error")
    colony["hosted_result"] = Result("", exit_code=1, stderr="limit")
    assert rd.generate() is None
    assert colony["quarantined"]() == 0 and colony["notify"]


def test_the_hosted_backend_alone_still_gates_and_quarantines_once(colony, monkeypatch):
    monkeypatch.setenv("COLONY_SYNTH_BACKEND", "claude")
    colony["risky"].add(HOSTED_TEXT)
    rd.generate()
    assert colony["local"] == 0 and colony["hosted"] == 1 and colony["quarantined"]() == 1


def test_without_the_safety_monitor_a_local_draft_ships_ungated(colony, monkeypatch):
    monkeypatch.setattr(rd, "_SAFETY_MONITOR_AVAILABLE", False)
    colony["risky"].add(LOCAL_TEXT)
    rd.generate()
    assert "local draft" in colony["digest"]() and colony["hosted"] == 0


@pytest.mark.parametrize("plist", ["com.marvin.research-colony.plist", "com.marvin.research-colony-fallback.plist"])
def test_the_scheduled_jobs_run_local_first(plist):
    env = plistlib.loads((SCRIPTS.parent / plist).read_bytes())["EnvironmentVariables"]
    assert env.get("COLONY_SYNTH_BACKEND") == "ollama"
    assert env.get("COLONY_SYNTH_FALLBACK", "1") not in ("0", "no", "off", "false")
