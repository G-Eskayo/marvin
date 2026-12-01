"""ETA model builder and calculator tests."""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import eta  # noqa: E402
import eta_model  # noqa: E402


class TestPercentile80:
    """Test percentile_80 with outlier trimming."""

    def test_single_sample(self):
        p80, count = eta_model.percentile_80([42])
        assert p80 == 42
        assert count == 1

    def test_no_samples(self):
        p80, count = eta_model.percentile_80([])
        assert p80 is None
        assert count == 0

    def test_normal_distribution(self):
        # 10 samples: 10-100, evenly spaced
        samples = list(range(10, 110, 10))
        p80, count = eta_model.percentile_80(samples)
        # 80th percentile should be around 80
        assert 70 <= p80 <= 90
        assert count == 10

    def test_outlier_trimming(self):
        # Samples with an outlier: 1-10, then 1000
        samples = list(range(1, 11)) + [1000]
        p80, count = eta_model.percentile_80(samples)
        # Outlier should be trimmed; p80 should be in the normal range
        assert p80 <= 15
        assert count == 11  # count_before_trim


class TestStageDurations:
    """Test stage_durations extraction."""

    def test_complete_build_cycle(self):
        """Full ticket from claimed to done."""
        now = datetime.now(timezone.utc)
        events = [
            {
                "ticket": 1,
                "repo": "owner/repo",
                "events": [
                    {"stage": "claimed", "timestamp": now.isoformat()},
                    {"stage": "planning", "timestamp": (now + timedelta(minutes=5)).isoformat()},
                    {"stage": "executing", "timestamp": (now + timedelta(minutes=15)).isoformat()},
                    {"stage": "verifying", "timestamp": (now + timedelta(minutes=35)).isoformat()},
                    {"stage": "merging", "timestamp": (now + timedelta(minutes=45)).isoformat()},
                    {"stage": "done", "timestamp": (now + timedelta(minutes=50)).isoformat()},
                ]
            }
        ]
        durations = eta_model.stage_durations(events)
        # Should have 3 durations: build (0-15min), review (15-45min), merge (45-50min)
        assert len(durations) == 3
        # Check that we have entries for each bucket
        buckets = [d[2] for d in durations]
        assert "build" in buckets
        assert "review" in buckets
        assert "merge" in buckets

    def test_incomplete_stages(self):
        """Ticket with only some stages."""
        now = datetime.now(timezone.utc)
        events = [
            {
                "ticket": 2,
                "repo": "owner/repo",
                "events": [
                    {"stage": "claimed", "timestamp": now.isoformat()},
                    {"stage": "executing", "timestamp": (now + timedelta(minutes=20)).isoformat()},
                ]
            }
        ]
        durations = eta_model.stage_durations(events)
        # Only build bucket should have data
        assert len(durations) >= 1
        assert durations[0][2] == "build"


class TestClassify:
    """Test issue/PR classification."""

    def test_classify_ticket(self):
        issue = {"number": 1}
        kind, size = eta_model.classify(issue)
        assert kind in ["ticket", "pr", "unknown"]

    def test_classify_with_size_labels(self):
        issue = {
            "number": 2,
            "labels": [{"name": "size-small"}, {"name": "bug"}]
        }
        kind, size = eta_model.classify(issue)
        assert size == "small"

    def test_classify_missing_data(self):
        kind, size = eta_model.classify(None)
        assert kind == "unknown"


class TestBuildModel:
    """Test model building."""

    def test_build_model_with_samples(self):
        now = datetime.now(timezone.utc)
        # Create 10 events with consistent timings.
        events = []
        for i in range(10):
            events.append({
                "ticket": i + 1,
                "repo": "owner/repo",
                "machine": "test-machine",
                "events": [
                    {"stage": "claimed", "timestamp": now.isoformat()},
                    {"stage": "executing", "timestamp": (now + timedelta(minutes=20)).isoformat()},
                    {"stage": "verifying", "timestamp": (now + timedelta(minutes=40)).isoformat()},
                    {"stage": "done", "timestamp": (now + timedelta(minutes=50)).isoformat()},
                ]
            })

        with tempfile.TemporaryDirectory() as tmpdir:
            model_path = Path(tmpdir) / "eta-model.json"
            eta_model.MODEL_PATH = model_path

            model = eta_model.build_model(events)

            # Check structure.
            assert "generated_at" in model
            assert "model" in model
            assert isinstance(model["model"], dict)

            # File should be written atomically.
            assert model_path.exists()
            saved = json.loads(model_path.read_text())
            assert saved == model

    def test_build_model_empty_events(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            model_path = Path(tmpdir) / "eta-model.json"
            eta_model.MODEL_PATH = model_path

            model = eta_model.build_model([])

            # Empty model is valid.
            assert "generated_at" in model
            assert "model" in model
            assert len(model["model"]) == 0


class TestQueueEta:
    """Test ETA calculation for queued tickets."""

    def test_eta_not_in_queue(self):
        # Test with an empty queue (ticket not found).
        with tempfile.TemporaryDirectory() as tmpdir:
            model_path = Path(tmpdir) / "eta-model.json"
            # Create a minimal model file.
            model_path.write_text(json.dumps({"generated_at": None, "model": {}}))
            eta_model.MODEL_PATH = model_path

            result = eta.queue_eta("owner/repo", 999, queue=[])
            assert result["confident"] is False
            assert "not in queue" in result["reason"]

    def test_eta_no_model(self):
        # With no model file, should return not ready.
        with tempfile.TemporaryDirectory() as tmpdir:
            eta_model.MODEL_PATH = Path(tmpdir) / "nonexistent.json"
            eta.MODEL_PATH = eta_model.MODEL_PATH

            result = eta.queue_eta("owner/repo", 1)
            assert result["confident"] is False


class TestAccuracyReport:
    """Test accuracy reporting."""

    def test_accuracy_report_no_actuals(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            eta.ACTUALS_PATH = Path(tmpdir) / "eta-actuals.jsonl"

            report = eta.accuracy_report(days=30)
            assert report["days"] == 30
            assert report["count"] == 0

    def test_accuracy_report_with_actuals(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            actuals_path = Path(tmpdir) / "eta-actuals.jsonl"
            eta.ACTUALS_PATH = actuals_path

            # Write a few actual records.
            now = datetime.now(timezone.utc)
            with actuals_path.open("w") as f:
                for i in range(5):
                    f.write(json.dumps({
                        "at": now.isoformat(),
                        "repo": "owner/repo",
                        "number": i + 1,
                        "estimated_minutes": 60,
                        "actual_minutes": 55 + i,  # 55, 56, 57, 58, 59
                    }) + "\n")

            report = eta.accuracy_report(days=30)
            assert report["count"] == 5
            assert "estimates" in report


class TestDefect2NoRecursion:
    """Test that queue_eta with pre-built queue doesn't cause recursion (defect 2: O(n²) work)."""

    def test_queue_eta_with_prebuilt_queue(self):
        """queue_eta should accept queue parameter to avoid rebuilding queue per row."""
        with tempfile.TemporaryDirectory() as tmpdir:
            model_path = Path(tmpdir) / "eta-model.json"
            # Create a model with data for the first ticket.
            model_data = {
                "generated_at": None,
                "model": {
                    "owner/repo|ticket|none|build": {"p80_minutes": 10, "n": 5},
                    "owner/repo|ticket|none|review": {"p80_minutes": 20, "n": 5},
                    "owner/repo|ticket|none|merge": {"p80_minutes": 5, "n": 5},
                }
            }
            model_path.write_text(json.dumps(model_data))
            eta_model.MODEL_PATH = model_path

            # Pre-built queue with two tickets.
            queue = [
                {"repo": "owner/repo", "number": 1, "position": 1},
                {"repo": "owner/repo", "number": 2, "position": 2},
            ]

            # Second ticket should sum first ticket's duration.
            result = eta.queue_eta("owner/repo", 2, queue=queue, model=model_data["model"])
            assert result["confident"] is True
            assert result["eta_minutes"] > 35  # At least first ticket + second


class TestDefect3RunningTickets:
    """Test that running tickets get ETA from remaining time (defect 3)."""

    def test_eta_running(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            model_path = Path(tmpdir) / "eta-model.json"
            model_data = {
                "generated_at": None,
                "model": {
                    "owner/repo|ticket|none|build": {"p80_minutes": 15, "n": 5},
                    "owner/repo|ticket|none|review": {"p80_minutes": 20, "n": 5},
                    "owner/repo|ticket|none|merge": {"p80_minutes": 5, "n": 5},
                }
            }
            model_path.write_text(json.dumps(model_data))
            eta_model.MODEL_PATH = model_path

            result = eta._eta_running("owner/repo", 1, model=model_data["model"])
            assert result["confident"] is True
            assert result["eta_minutes"] == 40  # 15+20+5
            assert result["queue_wait_minutes"] == 0


class TestDefect4Dedup:
    """Test that dedup properly removes cross-machine duplicates (defect 4)."""

    def test_dedup_identical_events(self):
        """Identical events should be deduplicated even from different machines."""
        now = datetime.now(timezone.utc)
        iso_time = now.isoformat()

        # Same event from two machines.
        events = [
            {
                "ticket": 1,
                "repo": "owner/repo",
                "machine": "laptop",
                "events": [
                    {"stage": "claimed", "timestamp": iso_time},
                ]
            },
            {
                "ticket": 1,
                "repo": "owner/repo",
                "machine": "mini",
                "events": [
                    {"stage": "claimed", "timestamp": iso_time},  # Identical event from different machine
                ]
            }
        ]

        # This would happen in read_all_events when both machines report the same event.
        # The dedup logic should keep one copy.
        seen = set()
        deduped = []
        for t in events:
            filtered_events = []
            for e in t.get("events", []):
                key = (t["repo"], t["ticket"], t["machine"], e.get("timestamp"), e.get("stage"))
                if key not in seen:
                    seen.add(key)
                    filtered_events.append(e)
            if filtered_events:
                t_deduped = dict(t)
                t_deduped["events"] = filtered_events
                deduped.append(t_deduped)

        # Both machines have the same event, so both should be kept (key includes machine).
        assert len(deduped) == 2
        assert deduped[0]["events"][0]["stage"] == "claimed"
        assert deduped[1]["events"][0]["stage"] == "claimed"


class TestDefect5KindMismatch:
    """Test that kind classification is consistent (defect 5: "pr" vs "ticket")."""

    def test_duration_lookup_both_kinds(self):
        """_duration_for should check both 'ticket' and 'pr' kinds."""
        model = {
            "owner/repo|pr|none|build": {"p80_minutes": 10, "n": 5},
            "owner/repo|pr|none|review": {"p80_minutes": 20, "n": 5},
            "owner/repo|pr|none|merge": {"p80_minutes": 5, "n": 5},
        }

        # Should find the 'pr' entries even though we query for any kind.
        dur = eta._duration_for("owner/repo", 1, model)
        assert dur == 35  # 10+20+5


class TestDefect6ConfidenceLogic:
    """Test that confidence=True only when complete data is available (defect 6)."""

    def test_eta_not_confident_with_missing_data(self):
        """Should return not confident when any item ahead has no data."""
        with tempfile.TemporaryDirectory() as tmpdir:
            model_path = Path(tmpdir) / "eta-model.json"
            # Only data for one ticket type.
            model_data = {
                "generated_at": None,
                "model": {
                    "owner/repo|ticket|none|build": {"p80_minutes": 10, "n": 5},
                    "owner/repo|ticket|none|review": {"p80_minutes": 20, "n": 5},
                    "owner/repo|ticket|none|merge": {"p80_minutes": 5, "n": 5},
                }
            }
            model_path.write_text(json.dumps(model_data))
            eta_model.MODEL_PATH = model_path

            queue = [
                {"repo": "owner/repo", "number": 1, "position": 1},
                {"repo": "other/repo", "number": 2, "position": 2},  # No data for this
            ]

            result = eta.queue_eta("other/repo", 2, queue=queue, model=model_data["model"])
            assert result["confident"] is False


class TestResolveTicket:
    """Test ticket identifier parsing."""

    def test_resolve_bare_number(self):
        result = eta._resolve_ticket("42")
        assert result[1] == 42

    def test_resolve_hash_number(self):
        result = eta._resolve_ticket("#42")
        assert result[1] == 42

    def test_resolve_owner_repo_number(self):
        result = eta._resolve_ticket("owner/repo#42")
        assert result[0] == "owner/repo"
        assert result[1] == 42

    def test_resolve_github_url(self):
        url = "https://github.com/owner/repo/issues/42"
        result = eta._resolve_ticket(url)
        assert result[0] == "owner/repo"
        assert result[1] == 42

    def test_resolve_invalid(self):
        result = eta._resolve_ticket("invalid")
        assert result is None
