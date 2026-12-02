#!/usr/bin/env python3
"""Tests for job_needs.py: resource requirement discovery."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import job_needs


def test_needs_uses_catalog_override():
    """Catalog overrides take precedence."""
    catalog = {"my-job": {"reservation": {"memory_mb": 512, "cores": 2}}}
    result = job_needs.needs("my-job", catalog_lookup=lambda j: catalog.get(j))
    assert result == {"memory_bytes": 512 * 2**20, "cores": 2, "duration_s": 300}


def test_needs_ignores_invalid_catalog():
    """Invalid catalog entries are skipped."""
    catalog = {"my-job": {}}  # no reservation
    result = job_needs.needs("my-job", catalog_lookup=lambda j: catalog.get(j))
    assert result["memory_bytes"] == job_needs.DEFAULT_MEMORY_MB * 2**20
    assert result["cores"] == job_needs.DEFAULT_CORES


def test_needs_uses_recorded_history(tmp_path):
    """Falls back to recorded runs when no override exists."""
    jobs_dir = tmp_path / "jobs"
    jobs_dir.mkdir()
    job_file = jobs_dir / "slow-job.json"
    job_file.write_text(json.dumps({
        "runs": [
            {"resources": {"memory_mb": 100, "cores": 1, "duration_s": 500}},
            {"resources": {"memory_mb": 150, "cores": 2, "duration_s": 600}},
            {"resources": {"memory_mb": 200, "cores": 1, "duration_s": 700}},
        ]
    }))
    result = job_needs.needs("slow-job", catalog_lookup=lambda j: None, jobs_dir=jobs_dir)
    # p95 of [100, 150, 200] is 200 (at index int(0.95*3)=2 of [100, 150, 200])
    # With 1.2 margin: 200 * 1.2 = 240 MB
    assert result["memory_bytes"] == int(200 * 1.2) * 2**20
    # p95 of [1, 2, 1] is 2 (at index 2 of sorted [1, 1, 2])
    assert result["cores"] == int(2 * 1.2)
    # p95 of [500, 600, 700] is 700, with 1.2 margin = 840
    assert result["duration_s"] == int(700 * 1.2)


def test_needs_uses_default_when_no_history(tmp_path):
    """Defaults when job has no recorded history."""
    jobs_dir = tmp_path / "jobs"
    result = job_needs.needs("unknown-job", catalog_lookup=lambda j: None, jobs_dir=jobs_dir)
    assert result == {
        "memory_bytes": job_needs.DEFAULT_MEMORY_MB * 2**20,
        "cores": job_needs.DEFAULT_CORES,
        "duration_s": job_needs.DEFAULT_DURATION_S,
    }


def test_needs_handles_empty_history_file(tmp_path):
    """Empty run history falls back to defaults."""
    jobs_dir = tmp_path / "jobs"
    jobs_dir.mkdir()
    job_file = jobs_dir / "empty-job.json"
    job_file.write_text(json.dumps({"runs": []}))
    result = job_needs.needs("empty-job", catalog_lookup=lambda j: None, jobs_dir=jobs_dir)
    assert result["memory_bytes"] == job_needs.DEFAULT_MEMORY_MB * 2**20


def test_needs_ignores_invalid_resource_entries(tmp_path):
    """Skips runs with malformed or missing resources."""
    jobs_dir = tmp_path / "jobs"
    jobs_dir.mkdir()
    job_file = jobs_dir / "partial-job.json"
    job_file.write_text(json.dumps({
        "runs": [
            {"resources": {"memory_mb": 100, "cores": 1}},
            {"resources": {}},  # no memory_mb
            {"resources": {"memory_mb": 200}},  # no cores
            {},  # no resources
            {"resources": {"memory_mb": 150, "cores": 2}},
        ]
    }))
    result = job_needs.needs("partial-job", catalog_lookup=lambda j: None, jobs_dir=jobs_dir)
    # Only [100, 150, 200] are valid memory entries
    assert result["memory_bytes"] > 0


def test_percentile_95_minimum_two():
    """p95 requires at least 2 values."""
    assert job_needs._percentile_95([100]) is None
    assert job_needs._percentile_95([]) is None
    assert job_needs._percentile_95([100, 200]) is not None


def test_percentile_95_calculation():
    """95th percentile calculation is correct."""
    values = list(range(1, 101))  # 1..100
    p95 = job_needs._percentile_95(values)
    assert p95 >= 94 and p95 <= 100  # Should be in the top 5


def test_needs_respects_caps():
    """Resource needs are capped at machine maximums."""
    catalog = {"huge-job": {"reservation": {"memory_mb": 20000, "cores": 100}}}
    result = job_needs.needs("huge-job", catalog_lookup=lambda j: catalog.get(j))
    assert result["memory_bytes"] <= job_needs.MAX_MEMORY_MB * 2**20
    assert result["cores"] <= job_needs.MAX_CORES


def test_needs_all_keys_present():
    """Result always has all three keys."""
    result = job_needs.needs("any-job", catalog_lookup=lambda j: None)
    assert "memory_bytes" in result
    assert "cores" in result
    assert "duration_s" in result
    assert all(isinstance(result[k], int) for k in result)
