"""Tests for storage_view: grouped summary, catalog diffing, snapshot assembly, and master docs."""
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

import locations
import storage_view


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_grouped_summary_empty():
    """Empty record list returns empty dict."""
    result = locations.grouped_summary([])
    assert result == {}


def test_grouped_summary_single_record():
    """Single record is grouped correctly."""
    records = [{
        "id": "test:1",
        "kind": "build",
        "project": "marvin",
        "size_raw": 1_000_000,
        "size_stored": 500_000,
        "stored_at": "2026-01-01T00:00:00Z",
        "verified_at": "2026-01-01T12:00:00Z",
    }]
    result = locations.grouped_summary(records)
    assert "build" in result
    assert "marvin" in result["build"]
    group = result["build"]["marvin"]
    assert group["count"] == 1
    assert group["size_raw"] == 1_000_000
    assert group["size_stored"] == 500_000
    assert group["oldest_stored_at"] == "2026-01-01T00:00:00Z"
    assert group["newest_verified_at"] == "2026-01-01T12:00:00Z"
    assert len(group["items"]) == 1
    assert group["items"][0]["id"] == "test:1"


def test_grouped_summary_multiple_per_group():
    """Multiple records in a group are summed correctly."""
    records = [
        {
            "id": "test:1",
            "kind": "build",
            "project": "marvin",
            "size_raw": 1_000_000,
            "size_stored": 500_000,
            "stored_at": "2026-01-01T00:00:00Z",
            "verified_at": "2026-01-02T00:00:00Z",
        },
        {
            "id": "test:2",
            "kind": "build",
            "project": "marvin",
            "size_raw": 2_000_000,
            "size_stored": 1_000_000,
            "stored_at": "2026-01-02T00:00:00Z",
            "verified_at": "2026-01-03T00:00:00Z",
        },
    ]
    result = locations.grouped_summary(records)
    group = result["build"]["marvin"]
    assert group["count"] == 2
    assert group["size_raw"] == 3_000_000
    assert group["size_stored"] == 1_500_000
    assert group["oldest_stored_at"] == "2026-01-01T00:00:00Z"
    assert group["newest_verified_at"] == "2026-01-03T00:00:00Z"


def test_grouped_summary_negative_sizes_treated_as_zero():
    """Negative sizes are treated as 0, not summed as negative."""
    records = [
        {
            "id": "test:1",
            "kind": "build",
            "project": "marvin",
            "size_raw": -1_000_000,
            "size_stored": -500_000,
            "stored_at": "2026-01-01T00:00:00Z",
            "verified_at": "2026-01-02T00:00:00Z",
        },
        {
            "id": "test:2",
            "kind": "build",
            "project": "marvin",
            "size_raw": 2_000_000,
            "size_stored": 1_000_000,
            "stored_at": "2026-01-02T00:00:00Z",
            "verified_at": "2026-01-03T00:00:00Z",
        },
    ]
    result = locations.grouped_summary(records)
    group = result["build"]["marvin"]
    assert group["count"] == 2
    assert group["size_raw"] == 2_000_000  # 0 + 2_000_000
    assert group["size_stored"] == 1_000_000  # 0 + 1_000_000


def test_grouped_summary_unicode_names():
    """Unicode characters in kind and project names are handled correctly."""
    records = [
        {
            "id": "test:1",
            "kind": "构建",
            "project": "мир",
            "size_raw": 1_000_000,
            "size_stored": 500_000,
            "stored_at": "2026-01-01T00:00:00Z",
            "verified_at": "2026-01-02T00:00:00Z",
        }
    ]
    result = locations.grouped_summary(records)
    assert "构建" in result
    assert "мир" in result["构建"]


def test_grouped_summary_missing_kind_project():
    """Missing kind or project defaults to 'unknown' and 'unset'."""
    records = [
        {"id": "test:1", "size_raw": 1_000_000, "size_stored": 500_000,
         "stored_at": "2026-01-01T00:00:00Z", "verified_at": "2026-01-02T00:00:00Z"},
        {"id": "test:2", "kind": "build", "size_raw": 2_000_000, "size_stored": 1_000_000,
         "stored_at": "2026-01-01T00:00:00Z", "verified_at": "2026-01-02T00:00:00Z"},
        {"id": "test:3", "project": "marvin", "size_raw": 3_000_000, "size_stored": 1_500_000,
         "stored_at": "2026-01-01T00:00:00Z", "verified_at": "2026-01-02T00:00:00Z"},
    ]
    result = locations.grouped_summary(records)
    assert result["unknown"]["unset"]["count"] == 1
    assert result["build"]["unset"]["count"] == 1
    assert result["unknown"]["marvin"]["count"] == 1


def test_grouped_summary_items_limited_to_ten():
    """Items list is capped at 10, most recent first."""
    records = [
        {
            "id": f"test:{i}",
            "kind": "build",
            "project": "marvin",
            "size_raw": 1_000_000,
            "size_stored": 500_000,
            "stored_at": f"2026-01-01T{i:02d}:00:00Z",
            "verified_at": f"2026-01-02T{i:02d}:00:00Z",
        }
        for i in range(15)
    ]
    result = locations.grouped_summary(records)
    group = result["build"]["marvin"]
    assert group["count"] == 15
    assert len(group["items"]) == 10
    # Most recent first
    assert group["items"][0]["id"] == "test:14"
    assert group["items"][-1]["id"] == "test:5"


def test_grouped_summary_malformed_dates():
    """Missing or malformed dates are handled gracefully."""
    records = [
        {
            "id": "test:1",
            "kind": "build",
            "project": "marvin",
            "size_raw": 1_000_000,
            "size_stored": 500_000,
        },
        {
            "id": "test:2",
            "kind": "build",
            "project": "marvin",
            "size_raw": 2_000_000,
            "size_stored": 1_000_000,
            "stored_at": "invalid-date",
            "verified_at": "also-invalid",
        },
    ]
    result = locations.grouped_summary(records)
    group = result["build"]["marvin"]
    assert group["count"] == 2
    assert group["oldest_stored_at"] is None or group["oldest_stored_at"] == "invalid-date"


def test_write_where_things_are():
    """Master doc is written atomically to the drive."""
    with tempfile.TemporaryDirectory() as tmpdir:
        drive_root = Path(tmpdir)
        records = [
            {
                "id": "test:1",
                "kind": "build",
                "project": "marvin",
                "size_raw": 1_000_000_000,
                "size_stored": 500_000_000,
                "stored_at": "2026-01-01T00:00:00Z",
                "verified_at": "2026-01-02T00:00:00Z",
            },
            {
                "id": "test:2",
                "kind": "cache",
                "project": "portfolio",
                "size_raw": 2_000_000_000,
                "size_stored": 1_000_000_000,
                "stored_at": "2026-01-03T00:00:00Z",
                "verified_at": "2026-01-04T00:00:00Z",
            },
        ]
        storage_view.write_where_things_are(drive_root, records)

        doc_path = drive_root / "_WHERE-THINGS-ARE.md"
        assert doc_path.exists()
        content = doc_path.read_text()
        assert "Where Things Are" in content
        assert "build" in content
        assert "cache" in content
        assert "marvin" in content
        assert "portfolio" in content
        assert "1.00 GB" in content or "1.0 GB" in content


def test_snapshot_basic(monkeypatch, tmp_path):
    """Snapshot collects catalog, cold drive, and dispatch info."""
    with tempfile.TemporaryDirectory() as tmpdir:
        catalog_path = Path(tmpdir) / "test.sqlite"
        catalog = locations.Catalog(catalog_path)
        catalog.put({
            "id": "test:1",
            "kind": "build",
            "project": "marvin",
            "size_raw": 1_000_000,
            "size_stored": 500_000,
            "stored_at": "2026-01-01T00:00:00Z",
            "verified_at": "2026-01-02T00:00:00Z",
        })

        monkeypatch.setattr(locations, "default_path", lambda m: catalog_path)
        monkeypatch.setattr("cold_drive.check", lambda: {"status": "ok"})
        monkeypatch.setattr("cold_store.drive_root", lambda: None)

        result = storage_view.snapshot("test-machine")

        assert result["machine"] == "test-machine"
        assert "timestamp" in result
        assert "catalog" in result
        assert result["catalog"]["total_count"] == 1
        assert "cold_drive" in result


def test_dispatch_guard_checks_disk_space(monkeypatch, tmp_path):
    """dispatch_guard checks actual available disk space against min_disk_gb."""
    catalog_path = tmp_path / "test.sqlite"

    # Mock dispatch_concurrency to return config with machine_slots
    class MockDispatch:
        @staticmethod
        def load():
            return {
                "machine_slots": {"test-machine": 2},
                "guards": {"min_disk_gb": 10}
            }

    monkeypatch.setattr("dispatch_concurrency.load", MockDispatch.load)
    monkeypatch.setattr(locations, "default_path", lambda m: catalog_path)
    monkeypatch.setattr("cold_drive.check", lambda: {"status": "ok"})
    monkeypatch.setattr("cold_store.drive_root", lambda: None)

    result = storage_view.snapshot("test-machine")

    # Should have available_gb field
    assert "dispatch_guard" in result
    assert "available_gb" in result["dispatch_guard"]
    assert result["dispatch_guard"]["min_disk_gb"] == 10

    # has_slots should be True if available >= min_disk_gb, False otherwise
    if result["dispatch_guard"]["available_gb"] >= 10:
        assert result["dispatch_guard"]["has_slots"] is True
    else:
        assert result["dispatch_guard"]["has_slots"] is False


def test_dispatch_guard_no_slots_when_machine_not_configured(monkeypatch, tmp_path):
    """dispatch_guard has_slots is False when machine is not in machine_slots."""
    catalog_path = tmp_path / "test.sqlite"

    # Mock dispatch_concurrency to NOT include our machine
    class MockDispatch:
        @staticmethod
        def load():
            return {
                "machine_slots": {"other-machine": 2},
                "guards": {"min_disk_gb": 10}
            }

    monkeypatch.setattr("dispatch_concurrency.load", MockDispatch.load)
    monkeypatch.setattr(locations, "default_path", lambda m: catalog_path)
    monkeypatch.setattr("cold_drive.check", lambda: {"status": "ok"})
    monkeypatch.setattr("cold_store.drive_root", lambda: None)

    result = storage_view.snapshot("test-machine")

    # has_slots should be False since machine is not configured
    assert result["dispatch_guard"]["has_slots"] is False


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


# ── #1611 review findings ──

@pytest.mark.parametrize("bad", ["12 GB", None, "", [], {"x": 1}, True])
def test_a_malformed_size_counts_as_zero_and_never_blanks_the_summary(bad):
    good = {"id": "a", "kind": "build", "project": "marvin", "size_raw": 1_000, "size_stored": 500}
    broken = {"id": "b", "kind": "build", "project": "marvin", "size_raw": bad, "size_stored": bad}
    out = locations.grouped_summary([good, broken])
    assert out["build"]["marvin"]["size_raw"] == 1_000 and out["build"]["marvin"]["size_stored"] == 500


def test_a_numeric_string_size_is_read_as_a_number():
    rec = {"id": "a", "kind": "build", "project": "marvin", "size_raw": "2000", "size_stored": "1000.0"}
    out = locations.grouped_summary([rec])
    assert out["build"]["marvin"]["size_raw"] == 2000 and out["build"]["marvin"]["size_stored"] == 1000


def test_the_drive_doc_lists_only_what_is_on_the_drive(tmp_path):
    on_drive = {"id": "x:1", "kind": "build", "project": "on-the-drive", "tier": "hdd", "size_raw": 1, "size_stored": 1}
    restored = {"id": "x:2", "kind": "build", "project": "back-on-the-ssd", "tier": "ssd", "size_raw": 1, "size_stored": 1}
    storage_view.write_where_things_are(tmp_path, [on_drive, restored])
    doc = (tmp_path / "_WHERE-THINGS-ARE.md").read_text()
    assert "on-the-drive" in doc and "back-on-the-ssd" not in doc
