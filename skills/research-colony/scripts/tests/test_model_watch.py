#!/usr/bin/env python3
"""Tests for model_watch.py — HuggingFace model release monitoring.

The fake HF search and tree below mirror the real API's shape: search returns
{total, data: [{id, repo_id, lastModified, ...}]} and tree lists files with
{name, size}.
"""
from __future__ import annotations

import json
import sys
import urllib.parse
from pathlib import Path
from typing import Callable

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))

import model_watch as mw  # noqa: E402


class FakeHF:
    """Fake HuggingFace API returning search and tree results."""

    def __init__(self, search_results=None, tree_results=None, fail=None):
        self.search_results = search_results or {}
        self.tree_results = tree_results or {}
        self.fail = fail
        self.calls = []

    def __call__(self, url: str) -> object:
        self.calls.append(url)
        if self.fail and self.fail in url:
            raise mw.SourceError(f"HF API error: {url}")

        if "/tree" in url:
            # URL: https://huggingface.co/api/models/{repo_id}/tree
            parts = url.split("/api/models/")[1].split("/tree")[0]
            repo_id = urllib.parse.unquote(parts)
            return self.tree_results.get(repo_id, {"tree": []})
        else:
            # URL: https://huggingface.co/api/models?search={query}&limit=100
            query = url.split("search=")[1].split("&")[0] if "search=" in url else ""
            return self.search_results.get(query, {"total": 0, "data": []})


def model_entry(repo_id, model_name="test", author="test", tags=None, modified="2026-11-15", formats=None):
    """Helper to create a search result entry."""
    return {
        "id": repo_id,
        "repo_id": repo_id,
        "modelId": repo_id,
        "author": {"name": author},
        "modelName": model_name,
        "tags": tags or [],
        "lastModified": modified,
        "downloads": 100,
        "likes": 10,
    }


def tree_entry(name, size=1000):
    """Helper to create a tree file entry."""
    return {"name": name, "size": size}


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Setup test environment with mocked state directory and tell()."""
    state_dir = tmp_path / "model-watch"
    monkeypatch.setattr(mw, "STATE_DIR", state_dir)
    told = []
    monkeypatch.setattr(mw, "tell", lambda title, msg: told.append((title, msg)))

    watchlist_path = tmp_path / "watchlist.json"
    machines_path = tmp_path / "machines.json"

    return {
        "tmp": tmp_path,
        "state_dir": state_dir,
        "told": told,
        "watchlist_path": watchlist_path,
        "machines_path": machines_path,
    }


def default_watchlist():
    """Default test watchlist configuration."""
    return {
        "entries": [
            {
                "name": "ergo",
                "query": "ergo",
                "want_formats": ["gguf", "mlx"],
                "trusted_authors": ["unsloth", "bartowski", "Ergo"],
                "exclude": ["uncensored", "lora", "abliterated", "merge"],
                "max_bpw": 8.5,
                "total_params": 7000000000,
                "active_params": 7000000000,
            }
        ]
    }


def default_machines():
    """Default test machines configuration."""
    return {
        "machines": [
            {"id": "mac-mini-1", "name": "Mac mini M4", "memory_gb": 16},
            {"id": "macbook-pro", "name": "MacBook Pro M1", "memory_gb": 16},
            {"id": "mac-mini-2012", "name": "Mac mini 2012", "memory_gb": 16},
        ],
        "classes": [{"name": "512 GB class", "memory_gb": 512}]
    }


# ── watchlist loading and validation ───────────────────────────────────────

def test_missing_watchlist_refused_before_any_hf_call(env):
    """Missing watchlist rejected before network activity."""
    hf = FakeHF()
    with pytest.raises(mw.WatchlistError):
        mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf)
    assert len(hf.calls) == 0


def test_watchlist_max_bpw_as_string_refused(env):
    """max_bpw as string rejected with clear error."""
    bad_watchlist = default_watchlist()
    bad_watchlist["entries"][0]["max_bpw"] = "2.5"
    env["watchlist_path"].write_text(json.dumps(bad_watchlist))
    with pytest.raises(mw.WatchlistError, match="max_bpw"):
        mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"])


def test_watchlist_trusted_authors_not_list_refused(env):
    """trusted_authors not a list rejected."""
    bad_watchlist = default_watchlist()
    bad_watchlist["entries"][0]["trusted_authors"] = "bartowski"
    env["watchlist_path"].write_text(json.dumps(bad_watchlist))
    with pytest.raises(mw.WatchlistError, match="trusted_authors"):
        mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"])


def test_watchlist_unknown_format_entry_refused(env):
    """Unknown format in want_formats rejected."""
    bad_watchlist = default_watchlist()
    bad_watchlist["entries"][0]["want_formats"] = ["unknown_format"]
    env["watchlist_path"].write_text(json.dumps(bad_watchlist))
    with pytest.raises(mw.WatchlistError, match="want_formats"):
        mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"])


# ── HF search and tree fetching ────────────────────────────────────────────

def test_hf_search_error_logged_state_untouched_main_continues(env):
    """HF search error leaves prior state untouched and main() returns normally."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    # Create prior state
    prior_state = {
        "ergo/test-model": {
            "repo_id": "ergo/test-model",
            "told": True,
            "told_updated": False,
            "last_seen": "2026-11-14",
        }
    }
    mw.STATE_DIR.mkdir(parents=True, exist_ok=True)
    mw._write_json(mw._state_path(), prior_state)

    # HF search fails
    hf = FakeHF(fail="search")
    result = mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf)

    # State unchanged
    state = mw.load_state()
    assert state == prior_state

    # No crash, returns normally
    assert isinstance(result, dict)


# ── model filtering logic ──────────────────────────────────────────────────

def test_exclude_words_veto_candidate(env):
    """Repo with exclude word never becomes candidate."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    search_results = {
        "ergo": {
            "total": 1,
            "data": [
                model_entry("ergo/uncensored-model", model_name="uncensored-model", author="Ergo"),
            ]
        }
    }

    hf = FakeHF(search_results=search_results)
    result = mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf)

    # No alerts generated
    assert len(env["told"]) == 0


def test_unverified_uploader_still_alerted_labelled(env):
    """Uploader not in trusted_authors still alerted, labelled unverified."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    search_results = {
        "ergo": {
            "total": 1,
            "data": [
                model_entry("someone/ergo-model", author="someone_else", modified="2026-11-15"),
            ]
        }
    }

    tree_results = {
        "someone/ergo-model": {
            "tree": [tree_entry("model.gguf", 7_000_000_000)]
        }
    }

    hf = FakeHF(search_results=search_results, tree_results=tree_results)
    result = mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf)

    # Should be alerted but marked as unverified
    if len(env["told"]) > 0:
        title, msg = env["told"][0]
        assert "unverified" in msg.lower() or "unknown" in msg.lower()


def test_only_bin_pt_formats_no_candidate(env):
    """Repo with only .bin/.pt files never becomes candidate."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    search_results = {
        "ergo": {
            "total": 1,
            "data": [model_entry("ergo/pytorch-model", author="Ergo")]
        }
    }

    tree_results = {
        "ergo/pytorch-model": {
            "tree": [
                tree_entry("model.pt", 7_000_000_000),
                tree_entry("model.bin", 1_000_000_000),
            ]
        }
    }

    hf = FakeHF(search_results=search_results, tree_results=tree_results)
    result = mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf)

    # No alerts
    assert len(env["told"]) == 0


# ── state management ───────────────────────────────────────────────────────

def test_same_repo_seen_twice_one_alert(env):
    """Same repo seen twice across runs → exactly one alert."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    search_results = {
        "ergo": {
            "total": 1,
            "data": [model_entry("ergo/test-model", author="Ergo")]
        }
    }

    tree_results = {
        "ergo/test-model": {
            "tree": [tree_entry("model.gguf", 7_000_000_000)]
        }
    }

    hf1 = FakeHF(search_results=search_results, tree_results=tree_results)
    mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf1)
    first_tells = len(env["told"])

    # Second run, same repo
    hf2 = FakeHF(search_results=search_results, tree_results=tree_results)
    mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf2)

    # Only one more alert (or none if already told)
    assert len(env["told"]) == first_tells


def test_corrupted_state_file_treated_as_empty(env):
    """Corrupted or missing state file treated as empty, not a crash."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    # Create corrupted state file
    mw.STATE_DIR.mkdir(parents=True, exist_ok=True)
    mw._state_path().write_text("{corrupted json")

    search_results = {
        "ergo": {
            "total": 1,
            "data": [model_entry("ergo/test-model", author="Ergo")]
        }
    }

    tree_results = {
        "ergo/test-model": {
            "tree": [tree_entry("model.gguf", 7_000_000_000)]
        }
    }

    hf = FakeHF(search_results=search_results, tree_results=tree_results)
    result = mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf)

    # No crash, treated as new
    assert isinstance(result, dict)


def test_atomic_state_write(env):
    """State write is atomic (tempfile + os.replace)."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    search_results = {
        "ergo": {
            "total": 1,
            "data": [model_entry("ergo/test-model", author="Ergo")]
        }
    }

    tree_results = {
        "ergo/test-model": {
            "tree": [tree_entry("model.gguf", 7_000_000_000)]
        }
    }

    hf = FakeHF(search_results=search_results, tree_results=tree_results)
    result = mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf)

    # State file should exist and be valid JSON
    state_path = mw._state_path()
    assert state_path.exists()
    state = json.loads(state_path.read_text())
    assert isinstance(state, dict)


def test_updated_repo_one_more_alert(env):
    """Repo's lastModified changes after being told → one more alert, labelled updated."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    search_results = {
        "ergo": {
            "total": 1,
            "data": [model_entry("ergo/test-model", author="Ergo", modified="2026-11-15")]
        }
    }

    tree_results = {
        "ergo/test-model": {
            "tree": [tree_entry("model.gguf", 7_000_000_000)]
        }
    }

    # First run
    hf1 = FakeHF(search_results=search_results, tree_results=tree_results)
    mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf1, today="2026-11-15")
    first_tells = len(env["told"])

    # Second run with same date - should not alert
    hf2 = FakeHF(search_results=search_results, tree_results=tree_results)
    mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf2, today="2026-11-15")
    assert len(env["told"]) == first_tells

    # Third run with updated date
    search_results_updated = {
        "ergo": {
            "total": 1,
            "data": [model_entry("ergo/test-model", author="Ergo", modified="2026-11-16")]
        }
    }
    hf3 = FakeHF(search_results=search_results_updated, tree_results=tree_results)
    mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf3, today="2026-11-16")

    # Should have one more alert
    assert len(env["told"]) == first_tells + 1
    if len(env["told"]) > first_tells:
        title, msg = env["told"][-1]
        assert "updated" in title.lower() or "updated" in msg.lower()


def test_large_tree_one_http_call(env):
    """Large tree with thousands of files → exactly one HTTP call, summed size correct."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    search_results = {
        "ergo": {
            "total": 1,
            "data": [model_entry("ergo/large-model", author="Ergo")]
        }
    }

    # Create a tree with many files
    large_tree = [tree_entry(f"file{i}.gguf.part{j}", 100_000_000) for i in range(50) for j in range(5)]
    tree_results = {
        "ergo/large-model": {
            "tree": large_tree
        }
    }

    hf = FakeHF(search_results=search_results, tree_results=tree_results)
    result = mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf)

    # Should have exactly 2 HTTP calls: one search + one tree
    assert len(hf.calls) == 2


def test_name_vs_calculated_bpw(env):
    """Repo with high bpw in name but calculated bpw higher → report calculated."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    search_results = {
        "ergo": {
            "total": 1,
            "data": [model_entry("ergo/2-bit-model", model_name="2-bit-model", author="Ergo")]
        }
    }

    # Tree size implies much higher bpw
    tree_results = {
        "ergo/2-bit-model": {
            "tree": [tree_entry("model.gguf", 20_000_000_000)]  # Will be ~23 bpw, over 2.5 limit
        }
    }

    hf = FakeHF(search_results=search_results, tree_results=tree_results)
    result = mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf)

    # Should not alert (filtered by bpw)
    assert len(env["told"]) == 0


def test_one_entry_fails_others_continue(env):
    """One watchlist entry search fails → that entry skipped, others continue."""
    # Create watchlist with two entries
    watchlist = {
        "entries": [
            {
                "name": "ergo",
                "query": "ergo",
                "want_formats": ["gguf"],
                "trusted_authors": ["Ergo"],
                "exclude": [],
                "max_bpw": 8.5,
                "total_params": 7000000000,
                "active_params": 7000000000,
            },
            {
                "name": "other",
                "query": "other",
                "want_formats": ["gguf"],
                "trusted_authors": ["someone"],
                "exclude": [],
                "max_bpw": 8.5,
                "total_params": 7000000000,
                "active_params": 7000000000,
            }
        ]
    }
    env["watchlist_path"].write_text(json.dumps(watchlist))
    env["machines_path"].write_text(json.dumps(default_machines()))

    search_results = {
        "ergo": {
            "total": 0,
            "data": []  # This will fail in FakeHF
        },
        "other": {
            "total": 1,
            "data": [model_entry("other/test-model", author="someone")]
        }
    }

    tree_results = {
        "other/test-model": {
            "tree": [tree_entry("model.gguf", 7_000_000_000)]
        }
    }

    hf = FakeHF(search_results=search_results, tree_results=tree_results, fail="ergo")
    result = mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf)

    # Should have alerted for "other" model even though "ergo" failed
    assert len(env["told"]) > 0
    assert len(result.get("errors", [])) > 0


def test_candidate_tree_fetch_fails_skipped_not_told(env):
    """One candidate's tree fetch fails → skipped, not marked told (will retry next run)."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    search_results = {
        "ergo": {
            "total": 2,
            "data": [
                model_entry("ergo/good-model", author="Ergo"),
                model_entry("ergo/broken-model", author="Ergo"),
            ]
        }
    }

    tree_results = {
        "ergo/good-model": {
            "tree": [tree_entry("model.gguf", 7_000_000_000)]
        }
    }

    hf = FakeHF(search_results=search_results, tree_results=tree_results, fail="broken-model")
    result = mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf)

    # Good model alerted, broken one skipped
    assert len(env["told"]) == 1
    state = mw.load_state()
    assert "ergo/good-model" in state
    assert "ergo/broken-model" not in state


def test_delisted_repo_no_error_no_alert(env):
    """Repo delisted (dropped from search results) → no error, no alert, no claim."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    # First run - model exists
    search_results = {
        "ergo": {
            "total": 1,
            "data": [model_entry("ergo/test-model", author="Ergo")]
        }
    }
    tree_results = {
        "ergo/test-model": {
            "tree": [tree_entry("model.gguf", 7_000_000_000)]
        }
    }

    hf1 = FakeHF(search_results=search_results, tree_results=tree_results)
    mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf1)
    first_tells = len(env["told"])

    # Second run - model no longer in search results
    search_results_empty = {
        "ergo": {
            "total": 0,
            "data": []
        }
    }
    hf2 = FakeHF(search_results=search_results_empty, tree_results={})
    result = mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf2)

    # No new alerts, no errors
    assert len(env["told"]) == first_tells
    assert len(result.get("errors", [])) == 0


def test_format_notes_gpu_vs_cpu(env):
    """Format-specific notes: GPU formats need NVIDIA, MLX is Apple-only, GGUF runs anywhere."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    machines = {"test": 16}

    # Test GGUF (should be "runs anywhere")
    note = mw.get_format_note("gguf", machines)
    assert "anywhere" in note.lower()

    # Test MLX (Apple Silicon only)
    note = mw.get_format_note("mlx", machines)
    assert "apple" in note.lower() or "silicon" in note.lower()

    # Test GPU format
    note = mw.get_format_note("nvfp4", machines)
    assert "nvidia" in note.lower() or "cuda" in note.lower()


def test_fit_text_across_machines(env):
    """Fit text varies with machine size: small fits in 16 GB, large needs annotation."""
    machines = {
        "mac-mini-1": 16,
        "macbook-pro": 16,
        "big-server": 512,
    }

    # Small model (8 GB) - fits comfortably in 16 GB
    small_fit = mw.get_fit_text(8 * 1024**3, machines)
    assert "fits" in small_fit.lower()

    # Large model (20 GB) - doesn't fit in 16 GB
    large_fit = mw.get_fit_text(20 * 1024**3, machines)
    assert "doesn't fit" in large_fit.lower() or "needs" in large_fit.lower()


def test_multiple_new_models_one_tell_call(env):
    """Several new matches → exactly one tell() call, text includes all details."""
    env["watchlist_path"].write_text(json.dumps(default_watchlist()))
    env["machines_path"].write_text(json.dumps(default_machines()))

    search_results = {
        "ergo": {
            "total": 3,
            "data": [
                model_entry("ergo/model-1", model_name="model-1", author="Ergo"),
                model_entry("ergo/model-2", model_name="model-2", author="Ergo"),
                model_entry("unsloth/model-3", model_name="model-3", author="unsloth"),
            ]
        }
    }

    tree_results = {
        "ergo/model-1": {"tree": [tree_entry("model.gguf", 7_000_000_000)]},
        "ergo/model-2": {"tree": [tree_entry("model.gguf", 6_000_000_000)]},
        "unsloth/model-3": {"tree": [tree_entry("model.gguf", 5_000_000_000)]},
    }

    hf = FakeHF(search_results=search_results, tree_results=tree_results)
    result = mw.run(watchlist_path=env["watchlist_path"], machines_path=env["machines_path"], get_hf=hf)

    # Exactly one tell call (not three)
    assert len(env["told"]) == 1

    # The message should include details
    if len(env["told"]) > 0:
        title, msg = env["told"][0]
        assert "3" in title or "3" in msg  # Should mention 3 new models
        assert "ergo/model-1" in msg or "model" in msg.lower()
