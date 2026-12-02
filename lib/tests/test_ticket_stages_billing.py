#!/usr/bin/env python3
"""Tests for billing field in ticket_stages.py"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import ticket_stages


class TestBillingField:
    def test_record_stage_includes_billing(self) -> None:
        """record_stage should include billing field in event."""
        with tempfile.TemporaryDirectory() as tmp:
            stages_dir = Path(tmp) / "stages"
            stages_dir.mkdir(parents=True, exist_ok=True)

            # Temporarily override the stages dir
            original_dir = ticket_stages.STAGES_DIR
            try:
                ticket_stages.STAGES_DIR = stages_dir

                event = ticket_stages.record_stage(
                    123, "executing", "passed",
                    billing="subscription"
                )

                assert "billing" in event
                assert event["billing"] == "subscription"
            finally:
                ticket_stages.STAGES_DIR = original_dir

    def test_record_stage_billing_from_env(self) -> None:
        """record_stage should use MARVIN_BILLING env var if not provided."""
        with tempfile.TemporaryDirectory() as tmp:
            stages_dir = Path(tmp) / "stages"
            stages_dir.mkdir(parents=True, exist_ok=True)

            original_dir = ticket_stages.STAGES_DIR
            original_env = os.environ.get("MARVIN_BILLING")
            try:
                ticket_stages.STAGES_DIR = stages_dir
                os.environ["MARVIN_BILLING"] = "api"

                event = ticket_stages.record_stage(
                    124, "executing", "passed"
                )

                assert event["billing"] == "api"
            finally:
                ticket_stages.STAGES_DIR = original_dir
                if original_env:
                    os.environ["MARVIN_BILLING"] = original_env
                else:
                    os.environ.pop("MARVIN_BILLING", None)

    def test_record_stage_billing_default(self) -> None:
        """record_stage should default to 'api' if MARVIN_BILLING not set."""
        with tempfile.TemporaryDirectory() as tmp:
            stages_dir = Path(tmp) / "stages"
            stages_dir.mkdir(parents=True, exist_ok=True)

            original_dir = ticket_stages.STAGES_DIR
            original_env = os.environ.get("MARVIN_BILLING")
            try:
                ticket_stages.STAGES_DIR = stages_dir
                os.environ.pop("MARVIN_BILLING", None)

                event = ticket_stages.record_stage(
                    125, "executing", "passed"
                )

                assert event["billing"] == "api"
            finally:
                ticket_stages.STAGES_DIR = original_dir
                if original_env:
                    os.environ["MARVIN_BILLING"] = original_env

    def test_read_stages_includes_billing(self) -> None:
        """read_stages should return events with billing field."""
        with tempfile.TemporaryDirectory() as tmp:
            stages_dir = Path(tmp) / "stages"
            stages_dir.mkdir(parents=True, exist_ok=True)

            original_dir = ticket_stages.STAGES_DIR
            try:
                ticket_stages.STAGES_DIR = stages_dir

                ticket_stages.record_stage(
                    126, "executing", "passed",
                    billing="subscription"
                )

                stages = ticket_stages.read_stages(126)
                assert len(stages) > 0
                assert all("billing" in s for s in stages)
            finally:
                ticket_stages.STAGES_DIR = original_dir


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
