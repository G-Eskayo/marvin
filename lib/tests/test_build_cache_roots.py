#!/usr/bin/env python3
"""Test suite for build_cache_roots: routing pytest, npm, pip, uv, HF cache roots per tier
(SSD default, cold drive as fallback when available and fast enough, with speed benchmarking).
Addresses marvin#1437 storage plan section 3, step 1-9."""

from __future__ import annotations
import contextlib
import json
import os
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import build_cache_roots
import cold_store
import locations


class TestBuildCacheRootsDefinitions:
    """Test that the 5 roots are defined with the correct metadata."""

    def test_all_roots_defined(self):
        """Every root in ROOTS has name, kind, default_tier, replacement_cost, write_in_process."""
        assert hasattr(build_cache_roots, 'ROOTS')
        for name, spec in build_cache_roots.ROOTS.items():
            assert 'kind' in spec, f"{name}: missing 'kind'"
            assert spec['kind'] in ('temp', 'cache'), f"{name}: kind must be temp or cache, got {spec['kind']}"
            assert 'default_tier' in spec, f"{name}: missing 'default_tier'"
            assert spec['default_tier'] in ('ssd', 'hdd'), f"{name}: default_tier must be ssd or hdd"
            assert 'replacement_cost' in spec, f"{name}: missing 'replacement_cost'"
            assert spec['replacement_cost'] == 'disposable', f"{name}: replacement_cost must be disposable"
            assert 'write_in_process' in spec, f"{name}: missing 'write_in_process'"
            assert isinstance(spec['write_in_process'], bool), f"{name}: write_in_process must be bool"

    def test_five_roots_exist(self):
        """The 5 expected roots are defined."""
        expected = {'pytest_basetemp', 'build_tmpdir', 'npm_cache', 'xcode_derived_data', 'pip_cache'}
        assert set(build_cache_roots.ROOTS.keys()) == expected, \
            f"Expected {expected}, got {set(build_cache_roots.ROOTS.keys())}"

    def test_pytest_basetemp_is_temp_kind(self):
        assert build_cache_roots.ROOTS['pytest_basetemp']['kind'] == 'temp'

    def test_build_tmpdir_is_temp_kind(self):
        assert build_cache_roots.ROOTS['build_tmpdir']['kind'] == 'temp'

    def test_cache_roots_are_cache_kind(self):
        for name in ('npm_cache', 'pip_cache', 'xcode_derived_data'):
            assert build_cache_roots.ROOTS[name]['kind'] == 'cache', f"{name} should be cache kind"

    def test_python_cache_root_has_in_process_write(self):
        """pip_cache is written by venv Python in-process."""
        assert build_cache_roots.ROOTS['pip_cache']['write_in_process'] == True

    def test_npm_cache_has_external_write(self):
        """npm_cache is written by external npm binary."""
        assert build_cache_roots.ROOTS['npm_cache']['write_in_process'] == False


class TestPickRoot:
    """Test pick_root(name) with drive connectivity, free space, write capability, and speed gates."""

    @pytest.fixture
    def temp_ssd_root(self):
        """A temp SSD root for testing."""
        root = Path(tempfile.mkdtemp(prefix="test-ssd-"))
        yield root
        shutil.rmtree(root, ignore_errors=True)

    @pytest.fixture
    def mock_drive(self, temp_ssd_root):
        """Mock a connected cold drive."""
        drive_root = Path(tempfile.mkdtemp(prefix="test-drive-"))
        (drive_root / ".marvin").mkdir(exist_ok=True)
        yield drive_root
        shutil.rmtree(drive_root, ignore_errors=True)

    def test_pick_root_ssd_default(self, temp_ssd_root):
        """When drive is not connected, pick_root returns SSD root with ssd tier."""
        with mock.patch('build_cache_roots.cold_store.drive_root', return_value=None):
            rec = build_cache_roots.pick_root('pytest_basetemp', ssd_root=temp_ssd_root)
            assert rec is not None
            assert rec['kind'] == 'temp'
            assert rec['tier'] == 'ssd'
            assert rec['replacement_cost'] == 'disposable'

    def test_pick_root_live_dir_form(self, temp_ssd_root):
        """Returned record has form='live-dir' and machine set."""
        with mock.patch('build_cache_roots.cold_store.drive_root', return_value=None):
            with mock.patch('build_cache_roots.machine_profile.registry_id', return_value='test-machine'):
                rec = build_cache_roots.pick_root('pytest_basetemp', ssd_root=temp_ssd_root)
                assert rec['form'] == 'live-dir'
                assert rec['machine'] == 'test-machine'

    def test_pick_root_writes_catalog(self, temp_ssd_root):
        """pick_root writes one Catalog record per decision."""
        with mock.patch('build_cache_roots.cold_store.drive_root', return_value=None):
            with mock.patch('build_cache_roots.machine_profile.registry_id', return_value='test-machine'):
                catalog_path = temp_ssd_root / "test.sqlite"
                rec = build_cache_roots.pick_root('pytest_basetemp', ssd_root=temp_ssd_root,
                                                   catalog_path=catalog_path)
                catalog = locations.Catalog(catalog_path)
                stored = catalog.get(rec['id'])
                assert stored is not None
                assert stored['form'] == 'live-dir'
                assert stored['replacement_cost'] == 'disposable'

    def test_pick_root_free_space_gate_ssd(self, temp_ssd_root):
        """pick_root checks free space: raises ValueError when SSD floor is not met."""
        # Simulate low free space on SSD
        with mock.patch('build_cache_roots.cold_store.free_bytes', return_value=5 * 10**9):
            with mock.patch('build_cache_roots.cold_store.drive_root', return_value=None):
                # pytest_basetemp floor is 15 GB, 5 GB free is below that
                with pytest.raises(ValueError, match="SSD has .* GB free, below"):
                    build_cache_roots.pick_root('pytest_basetemp', ssd_root=temp_ssd_root,
                                                ssd_floor_bytes=15 * 10**9)

    def test_pick_root_cache_kind_checks_speed(self, temp_ssd_root, mock_drive):
        """pick_root for cache-kind roots uses SpeedBenchmark to decide drive eligibility."""
        with mock.patch('build_cache_roots.cold_store.drive_root', return_value=mock_drive):
            with mock.patch('build_cache_roots.cold_store.free_bytes', return_value=100 * 10**9):
                with mock.patch('build_cache_roots.machine_profile.registry_id', return_value='test-machine'):
                    # Mock a slow drive (>10% slower than SSD)
                    with mock.patch.object(build_cache_roots.SpeedBenchmark, 'is_eligible',
                                          return_value=False):
                        rec = build_cache_roots.pick_root('npm_cache', ssd_root=temp_ssd_root)
                        assert rec['tier'] == 'ssd'  # Falls back to SSD


class TestSpeedBenchmark:
    """Test SpeedBenchmark: one-time comparison of drive vs SSD temp."""

    @pytest.fixture
    def temp_dirs(self):
        """Create temp SSD and drive directories."""
        ssd_dir = Path(tempfile.mkdtemp(prefix="test-ssd-"))
        drive_dir = Path(tempfile.mkdtemp(prefix="test-drive-"))
        yield ssd_dir, drive_dir
        shutil.rmtree(ssd_dir, ignore_errors=True)
        shutil.rmtree(drive_dir, ignore_errors=True)

    def test_speed_benchmark_measures_write_read(self, temp_dirs):
        """SpeedBenchmark measures write+read on both roots."""
        ssd_dir, drive_dir = temp_dirs
        bench = build_cache_roots.SpeedBenchmark(ssd_root=ssd_dir, drive_root=drive_dir)
        result = bench.measure(ssd_dir)
        assert result > 0, "Benchmark should return positive time in seconds"

    def test_speed_benchmark_caches_result(self, temp_dirs):
        """SpeedBenchmark caches measurement with trust window."""
        ssd_dir, drive_dir = temp_dirs
        bench = build_cache_roots.SpeedBenchmark(ssd_root=ssd_dir, drive_root=drive_dir,
                                                  cache_path=ssd_dir / "bench-cache.json")
        # First call measures
        t1 = bench.measure(ssd_dir)
        # Second call returns cached (mocked to verify cache is hit)
        with mock.patch.object(bench, '_do_measure', wraps=bench._do_measure) as mock_measure:
            t2 = bench.measure(ssd_dir)
            # With cache, _do_measure should not be called (cache hit)
            assert mock_measure.call_count == 0, "Cache should be hit on second measure() call"
            # Result should be identical (from cache)
            assert t1 == t2, "Cached result should be identical to first measurement"

    def test_speed_benchmark_10_percent_threshold(self, temp_dirs):
        """10% slower threshold: drive is eligible if ssd_time * 1.1 >= drive_time."""
        ssd_dir, drive_dir = temp_dirs

        # Test 1: drive 5% slower = eligible (1.0 * 1.1 >= 1.05)
        bench1 = build_cache_roots.SpeedBenchmark(ssd_root=ssd_dir, drive_root=drive_dir,
                                                   cache_path=ssd_dir / "bench-test1.json")
        with mock.patch.object(bench1, '_do_measure', side_effect=[1.0, 1.05]):
            assert bench1.is_eligible() == True

        # Test 2: drive 15% slower = not eligible (1.0 * 1.1 < 1.15)
        bench2 = build_cache_roots.SpeedBenchmark(ssd_root=ssd_dir, drive_root=drive_dir,
                                                   cache_path=ssd_dir / "bench-test2.json")
        with mock.patch.object(bench2, '_do_measure', side_effect=[1.0, 1.15]):
            assert bench2.is_eligible() == False


class TestDisposableBasetempRun:
    """Test disposable_basetemp_run(run): replaces old disposable_basetemp."""

    @pytest.fixture
    def temp_ssd_root(self):
        """A temp SSD root for testing."""
        root = Path(tempfile.mkdtemp(prefix="test-ssd-"))
        yield root
        shutil.rmtree(root, ignore_errors=True)

    def test_disposable_basetemp_run_creates_temp(self, temp_ssd_root):
        """disposable_basetemp_run creates a temp folder and runs the function."""
        called = []

        def run(root):
            called.append(str(root))
            return "result"

        with mock.patch('build_cache_roots.cold_store.drive_root', return_value=None):
            with mock.patch('build_cache_roots.machine_profile.registry_id', return_value='test-machine'):
                result = build_cache_roots.disposable_basetemp_run(run, ssd_root=temp_ssd_root)
                assert result == "result"
                assert len(called) == 1
                assert Path(called[0]).parent.name.startswith('pytest-of-')

    def test_disposable_basetemp_run_cleans_up(self, temp_ssd_root):
        """disposable_basetemp_run cleans up the temp folder after run."""
        temp_path = None

        def run(root):
            nonlocal temp_path
            temp_path = root
            root.mkdir(parents=True, exist_ok=True)
            (root / "test-file").write_text("test")
            return root

        with mock.patch('build_cache_roots.cold_store.drive_root', return_value=None):
            with mock.patch('build_cache_roots.machine_profile.registry_id', return_value='test-machine'):
                build_cache_roots.disposable_basetemp_run(run, ssd_root=temp_ssd_root)
                # Folder should be cleaned up
                assert not temp_path.exists(), "disposable_basetemp_run should clean up after itself"

    def test_disposable_basetemp_run_retries_ssd_on_gone(self, temp_ssd_root):
        """disposable_basetemp_run retries on SSD when run raises OSError with errno in _GONE."""
        import errno
        attempt = [0]
        drive_root = Path(tempfile.mkdtemp(prefix="test-drive-"))
        try:
            def run(root):
                attempt[0] += 1
                if attempt[0] == 1:
                    # First attempt on drive: fail with _GONE error (errno.ENODEV)
                    err = OSError("No such device")
                    err.errno = errno.ENODEV
                    raise err
                # Second attempt on SSD: succeed
                return attempt[0]

            with mock.patch('build_cache_roots.cold_store.drive_root', return_value=drive_root):
                with mock.patch('build_cache_roots.cold_store.free_bytes',
                               return_value=200 * 10**9):  # Mock sufficient free space
                    with mock.patch('build_cache_roots.machine_profile.registry_id', return_value='test-machine'):
                        result = build_cache_roots.disposable_basetemp_run(run, ssd_root=temp_ssd_root)
                        assert result == 2, "Should have retried once after _GONE error"
        finally:
            shutil.rmtree(drive_root, ignore_errors=True)


class TestPytestTempRootsExtended:
    """Test pytest_temp_roots extended to include drive root."""

    def test_pytest_temp_roots_includes_drive(self):
        """pytest_temp_roots includes cold drive root when connected."""
        drive_root = Path(tempfile.mkdtemp(prefix="test-drive-"))
        try:
            with mock.patch('build_cache_roots.cold_store.drive_root', return_value=drive_root):
                roots = build_cache_roots.pytest_temp_roots()
                # Compare resolved paths since pytest_temp_roots calls .resolve()
                resolved_drive = drive_root.resolve()
                assert any(r == resolved_drive for r in roots), \
                    f"Expected {resolved_drive} in {roots}"
        finally:
            shutil.rmtree(drive_root, ignore_errors=True)

    def test_pytest_temp_roots_without_drive(self):
        """pytest_temp_roots works when drive is not connected."""
        with mock.patch('build_cache_roots.cold_store.drive_root', return_value=None):
            roots = build_cache_roots.pytest_temp_roots()
            assert len(roots) > 0
            assert all(isinstance(r, Path) for r in roots)


class TestDriveScrubLiveDir:
    """Test Drive.scrub extended to check form='live-dir' records."""

    @pytest.fixture
    def drive_instance(self):
        """Create a Drive instance with temp storage."""
        root = Path(tempfile.mkdtemp(prefix="test-drive-"))
        (root / ".marvin").mkdir(exist_ok=True)
        catalog_path = root / ".marvin" / "locations.sqlite"
        drive = cold_store.Drive(root=root, machine='test-machine', catalog_path=catalog_path)
        yield drive
        shutil.rmtree(root, ignore_errors=True)

    def test_scrub_checks_live_dir_existence(self, drive_instance):
        """Drive.scrub checks existence of form='live-dir' records (no checksum)."""
        # Create a live-dir record
        live_dir = drive_instance.root / "pytest" / "mytest"
        live_dir.mkdir(parents=True, exist_ok=True)
        rec = {
            'id': 'test-live-1',
            'kind': 'pytest',
            'tier': 'hdd',
            'machine': 'test-machine',
            'location': str(live_dir.relative_to(drive_instance.root)),
            'origin': '{}',
            'form': 'live-dir',
            'size_raw': 100,
            'replacement_cost': 'disposable'
        }
        drive_instance.catalog.put(rec)

        result = drive_instance.scrub()
        assert 'test-live-1' in result['ok']

    def test_scrub_marks_missing_live_dir(self, drive_instance):
        """Drive.scrub marks missing form='live-dir' records as missing."""
        rec = {
            'id': 'test-live-missing',
            'kind': 'pytest',
            'tier': 'hdd',
            'machine': 'test-machine',
            'location': 'pytest/nonexistent',
            'origin': '{}',
            'form': 'live-dir',
            'size_raw': 100,
            'replacement_cost': 'disposable'
        }
        drive_instance.catalog.put(rec)

        result = drive_instance.scrub()
        assert 'test-live-missing' in result['missing']


class TestDisposableBasetempRunCleanup:
    """Test that disposable_basetemp_run only removes the basetemp, not parent dirs."""

    @pytest.fixture
    def temp_ssd_root(self):
        """A temp SSD root for testing."""
        root = Path(tempfile.mkdtemp(prefix="test-ssd-"))
        yield root
        shutil.rmtree(root, ignore_errors=True)

    def test_disposable_basetemp_run_removes_only_basetemp(self, temp_ssd_root):
        """disposable_basetemp_run removes only the basetemp, not pytest-of-* or $TMPDIR."""
        temp_basetemp = None
        parent_before = None

        def run(root):
            nonlocal temp_basetemp, parent_before
            temp_basetemp = root
            parent_before = temp_basetemp.parent
            # Create a file to verify parent is not removed
            (temp_basetemp / "test-file").write_text("test")
            # Also create a sibling basetemp to ensure it survives
            sibling = parent_before / f"marvin-pytest-sibling"
            sibling.mkdir(exist_ok=True)
            (sibling / "sibling-file").write_text("sibling")
            return "done"

        with mock.patch('build_cache_roots.cold_store.drive_root', return_value=None):
            with mock.patch('build_cache_roots.machine_profile.registry_id', return_value='test-machine'):
                build_cache_roots.disposable_basetemp_run(run, ssd_root=temp_ssd_root)
                # Basetemp should be removed
                assert not temp_basetemp.exists(), "Basetemp should be removed"
                # Parent (pytest-of-*) should still exist
                assert parent_before.exists(), "Parent pytest-of-* dir should not be removed"
                # Sibling basetemp should still exist
                sibling = parent_before / f"marvin-pytest-sibling"
                assert sibling.exists(), "Sibling basetemp should not be removed"
                assert (sibling / "sibling-file").exists(), "Sibling basetemp's files should not be removed"

    def test_disposable_basetemp_run_cleanup_on_gone_error(self, temp_ssd_root):
        """disposable_basetemp_run removes only the drive basetemp before retrying on SSD after _GONE."""
        import errno
        drive_root = Path(tempfile.mkdtemp(prefix="test-drive-"))
        try:
            drive_basetemp = None
            drive_parent_before = None
            attempt = [0]

            def run(root):
                nonlocal drive_basetemp, drive_parent_before, attempt
                attempt[0] += 1
                if attempt[0] == 1:
                    # First attempt on drive
                    drive_basetemp = root
                    drive_parent_before = root.parent
                    (root / "test-file").write_text("test")
                    # Create a sibling to ensure it survives cleanup
                    sibling = drive_parent_before / f"marvin-pytest-sibling"
                    sibling.mkdir(exist_ok=True)
                    (sibling / "sibling-file").write_text("sibling")
                    # Fail with _GONE error
                    err = OSError("No such device")
                    err.errno = errno.ENODEV
                    raise err
                # Second attempt on SSD: succeed
                return "retried"

            with mock.patch('build_cache_roots.cold_store.drive_root', return_value=drive_root):
                with mock.patch('build_cache_roots.cold_store.free_bytes', return_value=200 * 10**9):
                    with mock.patch('build_cache_roots.machine_profile.registry_id', return_value='test-machine'):
                        build_cache_roots.disposable_basetemp_run(run, ssd_root=temp_ssd_root)
                        # Drive basetemp should be removed
                        assert not drive_basetemp.exists(), "Drive basetemp should be cleaned up after _GONE error"
                        # Parent on drive should still exist
                        assert drive_parent_before.exists(), "Parent on drive should not be removed during _GONE cleanup"
                        # Sibling should still exist
                        sibling = drive_parent_before / f"marvin-pytest-sibling"
                        assert sibling.exists(), "Sibling basetemp should not be removed during _GONE cleanup"
        finally:
            shutil.rmtree(drive_root, ignore_errors=True)


class TestPickRootWriteCapability:
    """Test that pick_root checks write-capability for external binaries."""

    @pytest.fixture
    def mock_drive(self):
        """Mock a connected cold drive."""
        drive_root = Path(tempfile.mkdtemp(prefix="test-drive-"))
        (drive_root / ".marvin").mkdir(exist_ok=True)
        yield drive_root
        shutil.rmtree(drive_root, ignore_errors=True)

    def test_pick_root_external_binary_requires_write_probe(self, mock_drive):
        """pick_root for external-write roots (npm, xcode) checks write-capability via probe."""
        with mock.patch('build_cache_roots.cold_store.drive_root', return_value=mock_drive):
            with mock.patch('build_cache_roots.cold_store.free_bytes', return_value=100 * 10**9):
                with mock.patch('build_cache_roots._probe_drive_writable', return_value=False) as mock_probe:
                    with mock.patch('build_cache_roots.machine_profile.registry_id', return_value='test-machine'):
                        # npm_cache is external write, so probe should be called
                        rec = build_cache_roots.pick_root('npm_cache', drive_root=mock_drive)
                        assert mock_probe.called, "_probe_drive_writable() should be called for external-write roots"
                        assert rec['tier'] == 'ssd', "Should fall back to SSD when probe returns False"

    def test_pick_root_in_process_write_no_probe_needed(self, mock_drive):
        """pick_root for in-process roots (pip_cache) doesn't need write probe."""
        with mock.patch('build_cache_roots.cold_store.drive_root', return_value=mock_drive):
            with mock.patch('build_cache_roots.cold_store.free_bytes', return_value=100 * 10**9):
                with mock.patch('build_cache_roots.cold_store.probe') as mock_probe:
                    with mock.patch('build_cache_roots.SpeedBenchmark.is_eligible', return_value=True):
                        with mock.patch('build_cache_roots.machine_profile.registry_id', return_value='test-machine'):
                            # pip_cache is in-process, probe should not be called
                            rec = build_cache_roots.pick_root('pip_cache')
                            # probe should not be called for in-process roots
                            assert not mock_probe.called, "probe() should not be called for in-process roots"
                            # Should use drive if it's fast enough
                            assert rec['tier'] == 'hdd', "Should use drive for in-process roots when fast enough"


class TestConcurrentBuildsUniquePaths:
    """Test that concurrent builds get unique derived-data paths."""

    def test_with_build_folder_generates_unique_paths(self):
        """_with_build_folder generates unique paths for concurrent builds."""
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import evidence_capture

        paths_captured = []

        def capture1(path):
            paths_captured.append(path)
            return "build1"

        def capture2(path):
            paths_captured.append(path)
            return "build2"

        with mock.patch('evidence_capture.build_cache_roots.pick_root') as mock_pick:
            # Use same root for both calls
            temp_root = Path(tempfile.mkdtemp(prefix="test-evidence-"))
            try:
                mock_pick.return_value = {'path': temp_root}

                evidence_capture._with_build_folder("test-build-", capture1)
                evidence_capture._with_build_folder("test-build-", capture2)

                # Paths should be different (different UUIDs)
                assert len(paths_captured) == 2
                assert paths_captured[0] != paths_captured[1], "Concurrent builds should have unique paths"
                # Both should be under the root
                assert paths_captured[0].parent == temp_root
                assert paths_captured[1].parent == temp_root
            finally:
                shutil.rmtree(temp_root, ignore_errors=True)


class TestDriveReconcileLiveDir:
    """Test Drive.reconcile extended to list unregistered live-dir directories."""

    @pytest.fixture
    def drive_instance(self):
        """Create a Drive instance with temp storage."""
        root = Path(tempfile.mkdtemp(prefix="test-drive-"))
        (root / ".marvin").mkdir(exist_ok=True)
        catalog_path = root / ".marvin" / "locations.sqlite"
        drive = cold_store.Drive(root=root, machine='test-machine', catalog_path=catalog_path)
        yield drive
        shutil.rmtree(root, ignore_errors=True)

    def test_reconcile_lists_orphan_live_dirs(self, drive_instance):
        """Drive.reconcile lists unregistered directories as orphans under build-cache namespace."""
        # Create an orphan live directory under cache namespace
        orphan_dir = drive_instance.root / "cache" / "pip_cache" / "orphan"
        orphan_dir.mkdir(parents=True, exist_ok=True)
        (orphan_dir / "test-file").write_text("orphan data")

        result = drive_instance.reconcile()
        orphan_rel = str(orphan_dir.relative_to(drive_instance.root))
        assert orphan_rel in result['orphans'] or any(orphan_rel in o for o in result.get('orphans', []))

    def test_reconcile_excludes_records_from_temp_catalog(self, drive_instance):
        """Drive.reconcile checks .build_cache_roots.sqlite to avoid false orphan reports."""
        import tempfile as tempfile_module
        # Create a live-dir on the drive
        live_dir = drive_instance.root / "cache" / "npm_cache" / "live"
        live_dir.mkdir(parents=True, exist_ok=True)
        (live_dir / "package.json").write_text("{}")

        # Write a record to the temp catalog (simulating pick_root's behavior)
        temp_catalog_path = Path(tempfile_module.gettempdir()) / ".build_cache_roots.sqlite"
        temp_catalog = locations.Catalog(temp_catalog_path)
        temp_rec = {
            'id': 'test-machine:npm_cache',
            'kind': 'cache',
            'tier': 'hdd',
            'machine': 'test-machine',
            'location': 'cache/npm_cache/live',
            'origin': '{}',
            'form': 'live-dir',
            'replacement_cost': 'disposable'
        }
        temp_catalog.put(temp_rec)

        try:
            result = drive_instance.reconcile()
            # The directory should NOT be listed as an orphan because it's in the temp catalog
            assert 'cache/npm_cache/live' not in result['orphans'], \
                "Directory registered in temp catalog should not be listed as orphan"
        finally:
            # Cleanup temp catalog
            if temp_catalog_path.exists():
                temp_catalog_path.unlink()
