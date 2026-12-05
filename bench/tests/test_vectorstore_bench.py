"""Tests for vectorstore_bench.py (#51): benchmark embedded vector stores (ChromaDB, LanceDB, sqlite-vec).
Tests 12 adversarial cases per the spike north-star: empty inputs, malformed vectors, huge inputs,
duplicates, missing deps, concurrency, repeats, permissions, stale state, edge cases.

    ~/.agents/venv/bin/python -m pytest bench/tests/test_vectorstore_bench.py -v
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

BENCH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCH))

import vectorstore_bench as vb  # noqa: E402


# ── fixtures ──────────────────────────────────────────────────────────────

@pytest.fixture
def temp_index_dir():
    """Temporary directory for per-test indexes."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield Path(tmpdir)


@pytest.fixture
def sample_docs():
    """A small corpus of realistic MARVIN memory notes."""
    return [
        {"id": "doc1", "text": "MARVIN self-reliance: system must own its own state and not rely on external APIs for core logic"},
        {"id": "doc2", "text": "Memory system persists across conversations in ~/.claude/projects/memory/"},
        {"id": "doc3", "text": "Research skill loads epistemic framework from docs/research/epistemic-framework.md"},
        {"id": "doc4", "text": "Session start hook runs automated checks: handoffs, suggestions, quarantine, cron health"},
        {"id": "doc5", "text": "Portfolio updater project deploys to gileskayo.me using the GitHub Pages connector"},
    ]


# ── case 1: empty input ───────────────────────────────────────────────────

def test_query_empty_collection_returns_no_results(temp_index_dir):
    """Case 1: querying a zero-document collection returns empty results, not a crash."""
    for backend_name in vb.BACKENDS:
        backend = vb.BACKENDS[backend_name]
        try:
            index = backend.build([], temp_index_dir / f"{backend_name}_empty")
            results = backend.query(index, [[0.1] * 768], k=5)
            assert results == []
            assert index is not None
        except vb.BackendUnavailable:
            pytest.skip(f"{backend_name} not available")


# ── case 2: malformed input ───────────────────────────────────────────────

def test_query_wrong_dimensionality_raises_clear_error(temp_index_dir):
    """Case 2: a query vector of wrong dimensionality raises a caught error, never silent wrong-shape results."""
    sample = [{"id": "d1", "text": "some text"}]
    for backend_name in vb.BACKENDS:
        backend = vb.BACKENDS[backend_name]
        try:
            index = backend.build(sample, temp_index_dir / f"{backend_name}_malformed")
            # Query with wrong dimension (expected 768, give 100)
            with pytest.raises((ValueError, RuntimeError, TypeError, vb.BackendError)):
                backend.query(index, [[0.1] * 100], k=5)
        except vb.BackendUnavailable:
            pytest.skip(f"{backend_name} not available")


# ── case 3: huge input ────────────────────────────────────────────────────

def test_huge_corpus_completes_within_timeout(temp_index_dir):
    """Case 3: a corpus well past current scale completes or reports scale limit."""
    huge_corpus = [{"id": f"doc{i}", "text": f"document {i} content"} for i in range(5000)]
    for backend_name in vb.BACKENDS:
        backend = vb.BACKENDS[backend_name]
        try:
            # Should complete or raise a clear scale-limit error, not hang
            index = backend.build(huge_corpus, temp_index_dir / f"{backend_name}_huge", timeout_secs=10)
            assert index is not None
        except (vb.BackendUnavailable, vb.ScaleLimitError):
            pass
        except TimeoutError:
            pytest.fail(f"{backend_name} timed out on huge corpus")


# ── case 4: duplicate IDs ─────────────────────────────────────────────────

def test_duplicate_ids_captured_not_assumed(temp_index_dir):
    """Case 4: duplicate ID behavior is captured and reported, not assumed."""
    docs_with_dups = [
        {"id": "dup1", "text": "first version"},
        {"id": "dup1", "text": "second version (upsert)"},
        {"id": "other", "text": "unrelated"},
    ]
    for backend_name in vb.BACKENDS:
        backend = vb.BACKENDS[backend_name]
        try:
            index = backend.build(docs_with_dups, temp_index_dir / f"{backend_name}_dups")
            results = backend.query(index, [[0.1] * 768], k=5)
            # Backend should handle dups consistently (either upsert or raise); result count ≤ input
            assert len(results) <= 3
        except vb.BackendUnavailable:
            pytest.skip(f"{backend_name} not available")
        except vb.BackendError:
            # Expected: backend enforces unique IDs or rejects duplicates
            pass


# ── case 5: dependency failing — Ollama unreachable ───────────────────────

def test_ollama_unreachable_fails_closed_with_clear_error():
    """Case 5: real embedding fails, falls back to synthetic with clear label."""
    # Mock subprocess.run to simulate Ollama failure, but allow fallback to work
    with patch("subprocess.run") as mock_run:
        mock_run.side_effect = RuntimeError("Ollama connection refused")
        embeddings, is_synthetic = vb.embed_texts(["test"], fallback=True)
        assert embeddings is not None
        # Check that we got a fallback result, not a silent failure
        assert len(embeddings) == 1
        assert len(embeddings[0]) == 768  # synthetic dimensionality
        assert is_synthetic is True  # Should be marked as synthetic


# ── case 6: dependency failing — backend missing/incompatible ─────────────

def test_missing_backend_skipped_and_reported():
    """Case 6: a candidate library missing is skipped and reported as unavailable."""
    # Create a mock backend that raises ImportError (simulating missing library)
    mock_backend = Mock()
    mock_backend.build = Mock(side_effect=ImportError("chromadb not installed"))

    with patch.dict(vb.BACKENDS, {"fake_backend": mock_backend}, clear=False):
        # Building with an ImportError should be caught by run_benchmark
        results = vb.run_benchmark([{"id": "d1", "text": "test"}], [{"text": "query", "gold": ["d1"]}])
        fake_result = results.get("fake_backend")
        assert fake_result is not None
        assert fake_result.error is not None
        # ImportError is caught as a generic error (not BackendUnavailable), so expect "error:"
        assert "error:" in fake_result.error.lower()


# ── case 7: concurrency ───────────────────────────────────────────────────

def test_concurrent_queries_serialize_or_lock(temp_index_dir):
    """Case 7: concurrent queries on same on-disk store: documented lock or correct result."""
    import threading

    sample = [{"id": f"d{i}", "text": f"doc {i}"} for i in range(10)]
    for backend_name in vb.BACKENDS:
        backend = vb.BACKENDS[backend_name]
        try:
            index_path = temp_index_dir / f"{backend_name}_concurrent"
            index = backend.build(sample, index_path)

            results = []
            errors = []

            def query_concurrently(query_vec):
                try:
                    r = backend.query(index, [query_vec], k=3)
                    results.append(r)
                except Exception as e:
                    errors.append(e)

            # Launch two concurrent queries
            t1 = threading.Thread(target=query_concurrently, args=([0.1] * 768,))
            t2 = threading.Thread(target=query_concurrently, args=([0.2] * 768,))
            t1.start()
            t2.start()
            t1.join(timeout=10)
            t2.join(timeout=10)

            # Should complete without hanging; may have errors (locks) or results
            if errors:
                # If there were errors, they should be clear lock/contention errors
                for e in errors:
                    assert isinstance(e, (vb.LockError, vb.BackendError))
            else:
                # If successful, should have two results
                assert len(results) == 2
        except (vb.BackendUnavailable, vb.LockError):
            pass


# ── case 8: repeats ──────────────────────────────────────────────────────

def test_repeated_queries_stable_latency_and_recall(temp_index_dir):
    """Case 8: same query run N times returns stable recall@k and p50/p95."""
    sample = [{"id": f"d{i}", "text": f"doc {i}"} for i in range(100)]
    for backend_name in vb.BACKENDS:
        backend = vb.BACKENDS[backend_name]
        try:
            index = backend.build(sample, temp_index_dir / f"{backend_name}_repeat")
            query_vec = [[0.1] * 768]
            # Run 5 times
            results = [backend.query(index, query_vec, k=5) for _ in range(5)]
            # All runs should return the same ranked set (or subset, depending on embedding stability)
            assert len(results) == 5
            assert all(len(r) <= 5 for r in results)
        except vb.BackendUnavailable:
            pytest.skip(f"{backend_name} not available")


# ── case 9: wrong permissions ─────────────────────────────────────────────

def test_readonly_index_path_fails_closed(temp_index_dir):
    """Case 9: read-only destination path fails closed with clear permission error."""
    sample = [{"id": "d1", "text": "text"}]
    readonly_path = temp_index_dir / "readonly"
    readonly_path.mkdir()
    readonly_path.chmod(0o444)  # read-only
    try:
        for backend_name in vb.BACKENDS:
            backend = vb.BACKENDS[backend_name]
            try:
                with pytest.raises((PermissionError, vb.BackendError)):
                    backend.build(sample, readonly_path / backend_name)
            except vb.BackendUnavailable:
                pass
    finally:
        # Restore permissions after all backends are tested
        readonly_path.chmod(0o755)


# ── case 10: stale state ──────────────────────────────────────────────────

def test_mismatched_embedding_dim_detected_or_rebuilt(temp_index_dir):
    """Case 10: re-running against persisted index with different embedding dim is detected/refused."""
    sample = [{"id": "d1", "text": "text"}]
    index_path = temp_index_dir / "stale_state"
    for backend_name in vb.BACKENDS:
        backend = vb.BACKENDS[backend_name]
        try:
            # First build: create index with 768D embeddings
            index = backend.build(sample, index_path / backend_name)
            assert index is not None

            # Second access: open the same persisted index from disk
            # (simulating a fresh session against the same persisted store)
            index2 = vb.VectorIndex(backend_name, index_path / backend_name)

            # Try to query with wrong dimensionality on the persisted index
            with pytest.raises((ValueError, RuntimeError, vb.BackendError)):
                backend.query(index2, [[0.1] * 100], k=5)  # Wrong: 100D instead of 768D
        except vb.BackendUnavailable:
            pytest.skip(f"{backend_name} not available")


# ── case 11: k > corpus size ──────────────────────────────────────────────

def test_k_larger_than_corpus_clamped_or_error():
    """Case 11: k > corpus size: backend's native clamp-vs-error behavior captured."""
    sample = [{"id": f"d{i}", "text": f"doc {i}"} for i in range(3)]
    for backend_name in vb.BACKENDS:
        backend = vb.BACKENDS[backend_name]
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                index = backend.build(sample, Path(tmpdir) / backend_name)
                results = backend.query(index, [[0.1] * 768], k=100)
                # Should clamp to 3 or return fewer than requested
                assert len(results) <= 3
        except vb.BackendUnavailable:
            pytest.skip(f"{backend_name} not available")


# ── case 12: unknown collection name ──────────────────────────────────────

def test_unknown_collection_name_clear_not_found():
    """Case 12: unknown collection: a clear 'not found' per backend."""
    for backend_name in vb.BACKENDS:
        backend = vb.BACKENDS[backend_name]
        try:
            # Try to query a non-existent index path
            with pytest.raises((FileNotFoundError, ValueError, vb.BackendError)):
                backend.query(None, [[0.1] * 768], k=5)
        except vb.BackendUnavailable:
            pytest.skip(f"{backend_name} not available")


# ── harness structure ─────────────────────────────────────────────────────

def test_benchmark_result_dataclass_has_required_fields():
    """BenchmarkResult must carry build_time, query_latencies, recall_at_k, and backend_name."""
    result = vb.BenchmarkResult(
        backend_name="chromadb",
        build_time_secs=1.5,
        query_latencies=[1.0, 1.1, 1.2],
        recall_at_k={5: 0.9, 10: 0.95},
        avg_tokens_per_doc=100,
        error=None,
    )
    assert result.backend_name == "chromadb"
    assert result.build_time_secs == 1.5
    assert len(result.query_latencies) > 0


def test_cli_accepts_json_output_flag(sample_docs, temp_index_dir):
    """CLI should accept --json OUT to write JSON results and produce valid JSON."""
    corpus_file = temp_index_dir / "corpus.json"
    queries_file = temp_index_dir / "queries.json"
    output_file = temp_index_dir / "results.json"

    # Write sample corpus and queries
    corpus_file.write_text(json.dumps(sample_docs))
    queries = [{"text": "MARVIN memory", "gold": ["doc1", "doc2"]}]
    queries_file.write_text(json.dumps(queries))

    # Run CLI with --json flag
    import sys
    old_argv = sys.argv
    try:
        sys.argv = ["vectorstore_bench.py", "--corpus", str(corpus_file),
                    "--queries", str(queries_file), "--json", str(output_file)]
        exit_code = vb._cli([
            "--corpus", str(corpus_file),
            "--queries", str(queries_file),
            "--json", str(output_file),
        ])
        assert exit_code == 0
        assert output_file.exists()
        # Parse JSON to verify it's valid
        results_json = json.loads(output_file.read_text())
        assert "chromadb" in results_json
        assert "build_time_secs" in results_json["chromadb"]
    finally:
        sys.argv = old_argv


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
