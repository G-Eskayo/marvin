#!/usr/bin/env python3
"""Tests for tier field and shed_order in job_catalog.py"""
from __future__ import annotations

from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import job_catalog


class TestJobTiers:
    def test_all_jobs_have_tier(self) -> None:
        """Every job should have a tier field."""
        for name, job in job_catalog.JOBS.items():
            assert "tier" in job, f"Job {name} missing 'tier' field"
            assert job["tier"] in ("core", "background"), f"Job {name} has invalid tier: {job['tier']}"

    def test_core_jobs(self) -> None:
        """Check some core jobs are marked correctly."""
        core_jobs = ["ticket-pipeline", "dashboard-webhook", "code-sync-push", "health-check"]
        for name in core_jobs:
            assert job_catalog.JOBS[name]["tier"] == "core", f"{name} should be core"

    def test_background_jobs(self) -> None:
        """Check some background jobs are marked correctly."""
        background_jobs = ["daily-digest", "research-colony", "cleanup-sweep", "auto-fix"]
        for name in background_jobs:
            assert job_catalog.JOBS[name]["tier"] == "background", f"{name} should be background"


class TestShedOrder:
    def test_shed_order_returns_list(self) -> None:
        order = job_catalog.shed_order()
        assert isinstance(order, list)
        assert len(order) > 0

    def test_shed_order_all_background(self) -> None:
        """Every job returned by shed_order should be background tier."""
        order = job_catalog.shed_order()
        for job_name in order:
            assert job_catalog.JOBS[job_name]["tier"] == "background"

    def test_shed_order_deterministic(self) -> None:
        """shed_order should return jobs in catalog order."""
        order1 = job_catalog.shed_order()
        order2 = job_catalog.shed_order()
        assert order1 == order2

    def test_shed_order_respects_declaration_order(self) -> None:
        """Jobs should be in the order declared in JOBS dict."""
        order = job_catalog.shed_order()
        job_names = list(job_catalog.JOBS.keys())
        background_in_order = [n for n in job_names if job_catalog.JOBS[n]["tier"] == "background"]
        assert order == background_in_order


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
