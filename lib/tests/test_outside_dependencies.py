#!/usr/bin/env python3
"""Outside dependencies (marvin#876): who depends on each rented service, counted honestly, with a trend.

The dependents tests run git grep over a real temporary repo, so a match rule that counts prose ("through",
"high"), the catalog file itself or the docs fails here rather than inflating the Vitals numbers."""
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import outside_dependencies as od
from outside_dependencies import Dependency

NOW = datetime(2030, 6, 15, 12, 0, tzinfo=timezone.utc)
GH = Dependency(id="github", label="GitHub", hosts=["github.com"], clis=["gh"])


def _day(n: int) -> str:
    return (NOW - timedelta(days=n)).strftime("%Y-%m-%d")


@pytest.fixture
def repo(tmp_path):
    """A git repo holding real callers, prose look-alikes, and the places a mention is not a dependent."""
    files = {
        "lib/caller.py": 'subprocess.run(["gh", "pr", "list"])\n',
        "bin/tool.sh": "gh issue view 1 --json title\n",
        "lib/api.py": 'URL = "https://api.github.com/repos"\n',
        "lib/prose.py": "# walk through the logs; high enough, although rough\n",
        "lib/gh_gate_name.py": "gh_gate = 1  # an identifier, not the CLI\n",
        "lib/label_only.py": "# GitHub and Hosting appear only as words here\n",
        "lib/outside_dependencies.py": 'clis=["gh"], hosts=["github.com"]\n',
        "lib/tests/test_x.py": 'run(["gh", "pr"])\n',
        "dashboard/test/x.test.js": "exec('gh pr list')\n",
        "docs/design/plan.md": "calls gh pr view and github.com\n",
        "FIXES_SUMMARY.md": "gh github.com\n",
        "lib/notes.md": "gh github.com\n",
    }
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return tmp_path


# ── dependents: what counts as a caller ────────────────────────────────────────

def test_only_real_callers_count_as_github_dependents(repo):
    files = od._git_grep(GH.hosts, GH.clis, root=repo)
    assert files == ["bin/tool.sh", "lib/api.py", "lib/caller.py"]


def test_prose_words_containing_gh_are_not_callers(repo):
    files = od._git_grep([], ["gh"], root=repo)
    assert "lib/prose.py" not in files
    assert "lib/gh_gate_name.py" not in files


def test_the_catalog_its_tests_and_docs_never_count_as_their_own_dependents(repo):
    files = od._git_grep(GH.hosts, GH.clis, root=repo)
    for excluded in ("lib/outside_dependencies.py", "lib/tests/test_x.py", "dashboard/test/x.test.js",
                     "docs/design/plan.md", "FIXES_SUMMARY.md", "lib/notes.md"):
        assert excluded not in files, excluded


def test_labels_are_not_searched(repo):
    hosting = Dependency(id="hosting", label="Hosting", hosts=["github.io"], clis=[])
    assert od._git_grep(hosting.hosts, hosting.clis, root=repo) == []
    assert od.dependents(hosting, grep=lambda h, c: od._git_grep(h, c, root=repo), jobs={})["files"] == []


def test_the_real_catalog_names_gh_as_a_whole_word():
    github = next(d for d in od.DEPENDENCIES if d.id == "github")
    assert github.clis == ["gh"]


def test_no_strings_means_no_grep_at_all():
    def run(*a, **k):
        raise AssertionError("git grep should not run")
    assert od._git_grep([], [], run=run) == []


def test_a_grep_that_times_out_or_fails_gives_no_files(tmp_path):
    def timeout(*a, **k):
        raise subprocess.TimeoutExpired("git", 30)
    assert od._git_grep(["x"], ["y"], run=timeout, root=tmp_path) == []

    class Failed:
        returncode, stdout = 2, "lib/should_not_count.py\n"
    assert od._git_grep(["x"], [], run=lambda *a, **k: Failed(), root=tmp_path) == []


def test_hosts_are_literal_and_clis_are_whole_words_in_the_grep_call(tmp_path):
    calls = []

    class Ok:
        returncode, stdout = 0, "b.py\na.py\n"

    def run(args, **kw):
        calls.append(args)
        return Ok()
    assert od._git_grep(["github.com"], ["gh"], run=run, root=tmp_path) == ["a.py", "b.py"]
    host_call, cli_call = calls
    assert "-F" in host_call and "-w" not in host_call and "github.com" in host_call
    assert "-w" in cli_call and "gh" in cli_call
    for call in calls:
        assert call[call.index("--") + 1:] == od.EXCLUDE


# ── jobs ───────────────────────────────────────────────────────────────────────

JOBS = {
    "pr-sync": {"machine": "mini", "goal": "runs gh pr list every hour"},
    "pages": {"machine": "both", "goal": "publishes to github.com/owner/site"},
    "notes": {"machine": "laptop", "goal": "walks through GitHub history at a high level"},
    "gate": {"machine": "mini", "goal": "the gh-gate wrapper and gh_gate counter"},
}


def test_jobs_match_by_host_or_cli_not_by_label_or_lookalike():
    assert od._catalog_jobs(GH, JOBS) == [{"job": "pr-sync", "machine": "mini"},
                                          {"job": "pages", "machine": "both"}]


def test_a_dependency_no_job_names_has_no_jobs():
    ngrok = Dependency(id="ngrok", label="ngrok", hosts=["ngrok.io"], clis=["ngrok"])
    assert od._catalog_jobs(ngrok, JOBS) == []


def test_dependents_sorts_and_dedupes_files_and_jobs():
    out = od.dependents(GH, grep=lambda h, c: ["b.py", "a.py", "b.py"], jobs=JOBS)
    assert out == {"files": ["a.py", "b.py"],
                   "jobs": [{"job": "pages", "machine": "both"}, {"job": "pr-sync", "machine": "mini"}]}


# ── usage ──────────────────────────────────────────────────────────────────────

def test_github_with_no_calls_says_not_enough_data(monkeypatch):
    import github_usage
    monkeypatch.setattr(github_usage, "report", lambda: {"hours": [], "latest_budget": {"graphql": 5000}})
    assert od.usage(GH) == {"calls": "not enough data yet"}


def test_github_usage_sums_real_calls(monkeypatch):
    import github_usage
    monkeypatch.setattr(github_usage, "report", lambda: {
        "hours": [{"total": 10, "refused": 1}, {"total": 5, "refused": 0}], "latest_budget": {"graphql": 4950}})
    assert od.usage(GH) == {"calls_30d": 15, "refused_30d": 1, "budget_remaining": 4950}


def test_other_dependencies_never_invent_usage():
    assert od.usage(Dependency(id="ngrok", label="ngrok")) == {"calls": "not enough data yet"}


# ── the declared five ──────────────────────────────────────────────────────────

def test_exactly_the_five_rented_services_each_with_cost_and_fallback():
    assert sorted(d.id for d in od.DEPENDENCIES) == ["apple-developer-account", "github", "hosting", "ngrok",
                                                      "tailscale"]
    assert all(d.cost and d.fallback and (d.hosts or d.clis) for d in od.DEPENDENCIES)


def test_catalog_carries_every_field_per_dependency(monkeypatch):
    monkeypatch.setattr(od, "dependents", lambda dep: {"files": [dep.id], "jobs": []})
    monkeypatch.setattr(od, "usage", lambda dep: {"calls": "x"})
    cat = od.catalog()
    assert [c["id"] for c in cat] == [d.id for d in od.DEPENDENCIES]
    assert cat[0] == {"id": "github", "label": "GitHub", "cost": od.DEPENDENCIES[0].cost,
                      "fallback": od.DEPENDENCIES[0].fallback, "dependents": {"files": ["github"], "jobs": []},
                      "usage": {"calls": "x"}}


# ── ledger ─────────────────────────────────────────────────────────────────────

CAT = [
    {"id": "github", "dependents": {"files": ["f1", "f2"], "jobs": [{"job": "j1"}]}},
    {"id": "hosting", "dependents": {"files": ["f3"], "jobs": []}},
    {"id": "tailscale", "dependents": {"files": [], "jobs": [{"job": "j2"}, {"job": "j3"}]}},
]


def test_a_day_records_files_plus_jobs_per_dependency(tmp_path):
    ledger = tmp_path / "logs" / "ledger.jsonl"
    od.record_day(path=ledger, cat=CAT, now=NOW)
    assert od._load_rows(ledger) == [{"date": "2030-06-15", "count": 6,
                                      "by_dependency": {"github": 3, "hosting": 1, "tailscale": 2}}]


def test_the_same_day_is_overwritten_and_a_new_day_appended(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    od.record_day(date=_day(1), path=ledger, cat=CAT, now=NOW)
    od.record_day(date=_day(0), path=ledger, cat=CAT[:1], now=NOW)
    od.record_day(date=_day(0), path=ledger, cat=CAT[:2], now=NOW)
    assert [(r["date"], r["count"]) for r in od._load_rows(ledger)] == [(_day(1), 6), (_day(0), 4)]


def test_rows_older_than_the_prune_window_go_relative_to_the_clock(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    od.record_day(date=_day(91), path=ledger, cat=CAT, now=NOW)
    od.record_day(date=_day(90), path=ledger, cat=CAT, now=NOW)
    od.record_day(date=_day(0), path=ledger, cat=CAT, now=NOW)
    assert [r["date"] for r in od._load_rows(ledger)] == [_day(90), _day(0)]


def test_a_given_catalog_is_used_without_scanning(tmp_path, monkeypatch):
    def scan():
        raise AssertionError("catalog() should not run")
    monkeypatch.setattr(od, "catalog", scan)
    od.record_day(path=tmp_path / "l.jsonl", cat=CAT[:1], now=NOW)


def test_a_corrupt_ledger_is_replaced_not_fatal(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("{not json\n")
    od.record_day(path=ledger, cat=CAT[:1], now=NOW)
    assert [r["count"] for r in od._load_rows(ledger)] == [3]


def test_load_rows_skips_malformed_lines_and_survives_a_missing_file(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    assert od._load_rows(ledger) == []
    ledger.write_text('{"date": "a"}\n\nnot json\n{"date": "b"}\n')
    assert [r["date"] for r in od._load_rows(ledger)] == ["a", "b"]


# ── trend ──────────────────────────────────────────────────────────────────────

def test_an_empty_or_missing_ledger_says_not_enough_data_never_zero(tmp_path):
    for path in (tmp_path / "missing.jsonl", tmp_path / "empty.jsonl"):
        path.touch() if path.name == "empty.jsonl" else None
        t = od.trend(path=path, now=NOW)
        assert t["daily_average"] == "not enough data yet"
        assert t["recorded_days"] == 0 and t["by_dependency"] == {}
        assert "total" not in t


def test_rows_all_outside_the_window_also_say_not_enough_data(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({"date": _day(40), "count": 9, "by_dependency": {"github": 9}}) + "\n")
    assert od.trend(days=30, path=ledger, now=NOW)["daily_average"] == "not enough data yet"


def test_the_trend_averages_the_days_in_the_window_and_keeps_each_series(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    rows = [(_day(40), 100, {"github": 100}), (_day(29), 4, {"github": 3, "ngrok": 1}), (_day(0), 8, {"github": 8})]
    ledger.write_text("".join(json.dumps({"date": d, "count": c, "by_dependency": b}) + "\n" for d, c, b in rows))
    t = od.trend(days=30, path=ledger, now=NOW)
    assert t["days"] == 30 and t["recorded_days"] == 2
    assert t["daily_average"] == 6
    assert t["by_dependency"] == {"github": [{"date": _day(29), "count": 3}, {"date": _day(0), "count": 8}],
                                  "ngrok": [{"date": _day(29), "count": 1}]}


# ── command line ───────────────────────────────────────────────────────────────

def test_report_prints_the_trend_as_json(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(od, "trend", lambda days: {"days": days, "daily_average": "not enough data yet"})
    assert od.main(["report", "--days", "7"]) == 0
    assert json.loads(capsys.readouterr().out) == {"days": 7, "daily_average": "not enough data yet"}


def test_report_defaults_to_thirty_days(monkeypatch, capsys):
    monkeypatch.setattr(od, "trend", lambda days: {"days": days})
    assert od.main(["report"]) == 0
    assert json.loads(capsys.readouterr().out) == {"days": 30}


def test_an_unknown_command_fails(capsys):
    assert od.main(["nope"]) == 1
    assert "unknown command: nope" in capsys.readouterr().err
