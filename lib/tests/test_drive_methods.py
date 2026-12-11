"""Tests for new Drive methods: set_pinned and compare_catalogs."""
import json
from pathlib import Path

import pytest

import cold_store
import locations


def test_set_pinned_on_ssd_persists(tmp_path):
    """set_pinned on SSD marks an item as pinned and persists to catalog."""
    catalog_path = tmp_path / "catalog.sqlite"
    drive_root = tmp_path / "drive"
    drive_root.mkdir(exist_ok=True)

    catalog = locations.Catalog(catalog_path)
    rec = {
        "id": "test:1",
        "kind": "build",
        "project": "marvin",
        "tier": "ssd",
        "size_raw": 1_000_000,
        "size_stored": 500_000,
        "stored_at": "2026-01-01T00:00:00Z",
        "verified_at": "2026-01-02T00:00:00Z",
    }
    catalog.put(rec)

    drive = cold_store.Drive(root=drive_root, machine="test-machine", catalog_path=catalog_path)
    result = drive.set_pinned("test:1", True)

    assert result["pinned"] == 1
    assert "last_used" in result

    persisted = catalog.get("test:1")
    assert persisted["pinned"] == 1


def test_set_pinned_unpin_no_restore_called(tmp_path):
    """Unpinning an HDD item should not restore it."""
    catalog_path = tmp_path / "catalog.sqlite"
    drive_root = tmp_path / "drive"
    drive_root.mkdir(exist_ok=True)

    catalog = locations.Catalog(catalog_path)
    rec = {
        "id": "test:1",
        "kind": "build",
        "project": "marvin",
        "tier": "hdd",
        "size_raw": 1_000_000,
        "size_stored": 500_000,
        "stored_at": "2026-01-01T00:00:00Z",
        "verified_at": "2026-01-02T00:00:00Z",
        "checksum": "sha256:abc",
        "origin": json.dumps({"path": str(tmp_path / "orig")}),
        "location": "build/test/leftovers.tar.zst",
        "pinned": 0,
    }
    catalog.put(rec)

    drive = cold_store.Drive(root=drive_root, machine="test-machine", catalog_path=catalog_path)
    result = drive.set_pinned("test:1", False)

    assert result["pinned"] == 0
    assert result["tier"] == "hdd"

    persisted = catalog.get("test:1")
    assert persisted["pinned"] == 0
    assert persisted["tier"] == "hdd"


def test_set_pinned_nonexistent_raises(tmp_path):
    """set_pinned on a nonexistent item raises ColdError."""
    catalog_path = tmp_path / "catalog.sqlite"
    drive_root = tmp_path / "drive"
    drive_root.mkdir(exist_ok=True)

    locations.Catalog(catalog_path)
    drive = cold_store.Drive(root=drive_root, machine="test-machine", catalog_path=catalog_path)

    with pytest.raises(cold_store.ColdError) as exc_info:
        drive.set_pinned("nonexistent:1", True)
    assert exc_info.value.code == cold_store.NOT_PARKED


def test_set_pinned_disappears_between_reads_raises(tmp_path):
    """set_pinned raises ColdError if record disappears between reads."""
    catalog_path = tmp_path / "catalog.sqlite"
    drive_root = tmp_path / "drive"
    drive_root.mkdir(exist_ok=True)

    catalog = locations.Catalog(catalog_path)
    rec = {
        "id": "test:1",
        "kind": "build",
        "project": "marvin",
        "tier": "ssd",
        "size_raw": 1_000_000,
        "size_stored": 500_000,
        "stored_at": "2026-01-01T00:00:00Z",
        "verified_at": "2026-01-02T00:00:00Z",
    }
    catalog.put(rec)

    drive = cold_store.Drive(root=drive_root, machine="test-machine", catalog_path=catalog_path)

    read_count = [0]
    original_record = drive._record
    def mock_record_disappears(item_id):
        read_count[0] += 1
        if read_count[0] == 1:
            return original_record(item_id)
        return None
    drive._record = mock_record_disappears

    with pytest.raises(cold_store.ColdError) as exc_info:
        drive.set_pinned("test:1", True)
    assert exc_info.value.code == cold_store.NOT_PARKED


def test_compare_catalogs_empty(tmp_path):
    """compare_catalogs returns empty diffs when catalogs match."""
    local_path = tmp_path / "local.sqlite"
    drive_path = tmp_path / "drive.sqlite"
    drive_root = tmp_path / "drive"
    drive_root.mkdir(exist_ok=True)

    local_catalog = locations.Catalog(local_path)
    drive_catalog = locations.Catalog(drive_path)

    rec = {
        "id": "test:1",
        "kind": "build",
        "project": "marvin",
        "tier": "hdd",
        "size_raw": 1_000_000,
        "size_stored": 500_000,
        "checksum": "sha256:abc123",
        "stored_at": "2026-01-01T00:00:00Z",
        "verified_at": "2026-01-02T00:00:00Z",
    }
    local_catalog.put(rec)
    drive_catalog.put(rec)

    drive = cold_store.Drive(root=drive_root, machine="test-machine", catalog_path=local_path)
    drive.drive_catalog.put(rec)

    result = drive.compare_catalogs()

    assert result["only_local"] == []
    assert result["only_drive"] == []
    assert result["differ"] == []


def test_compare_catalogs_differ(tmp_path):
    """compare_catalogs detects differences in checksums."""
    local_path = tmp_path / "local.sqlite"
    drive_path = tmp_path / "drive.sqlite"
    drive_root = tmp_path / "drive"
    drive_root.mkdir(exist_ok=True)

    local_catalog = locations.Catalog(local_path)
    drive_catalog = locations.Catalog(drive_path)

    rec_local = {
        "id": "test:1",
        "kind": "build",
        "project": "marvin",
        "tier": "hdd",
        "size_raw": 1_000_000,
        "size_stored": 500_000,
        "checksum": "sha256:abc123",
        "stored_at": "2026-01-01T00:00:00Z",
        "verified_at": "2026-01-02T00:00:00Z",
    }

    rec_drive = {**rec_local, "checksum": "sha256:xyz789"}

    local_catalog.put(rec_local)
    drive_catalog.put(rec_drive)

    drive = cold_store.Drive(root=drive_root, machine="test-machine", catalog_path=local_path)
    drive.drive_catalog.put(rec_drive)

    result = drive.compare_catalogs()

    assert result["differ"] == ["test:1"]
    assert result["only_local"] == []
    assert result["only_drive"] == []


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


def test_pinning_a_drive_item_with_the_drive_unplugged_says_unplugged_not_missing(tmp_path):
    """#1611 review: set_pinned skipped _connected(), so an unplugged drive read as VERIFY_FAILED "archive is missing"."""
    catalog_path = tmp_path / "catalog.sqlite"
    catalog = locations.Catalog(catalog_path)
    catalog.put({"id": "test:1", "kind": "build", "project": "marvin", "tier": "hdd", "size_raw": 1, "size_stored": 1,
                 "stored_at": "2026-01-01T00:00:00Z", "verified_at": "2026-01-02T00:00:00Z", "checksum": "sha256:abc",
                 "origin": json.dumps({"path": str(tmp_path / "orig")}), "location": "build/test/x.tar.zst", "pinned": 0})
    drive = cold_store.Drive(root=tmp_path / "unplugged", machine="test-machine", catalog_path=catalog_path)
    with pytest.raises(cold_store.ColdError) as e:
        drive.set_pinned("test:1", True)
    assert e.value.code == cold_store.UNREACHABLE
    assert catalog.get("test:1")["pinned"] == 0          # nothing changed
