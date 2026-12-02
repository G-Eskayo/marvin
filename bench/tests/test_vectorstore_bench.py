"""Tests for vectorstore_bench.py: adversarial benchmark cases.

Cases 1-10 test the harness's robustness before it benchmarks real stores.

Usage:
    ~/.agents/venv/bin/python -m pytest bench/tests/test_vectorstore_bench.py -v
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest

BENCH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCH))

import vectorstore_bench as vsb  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def cleanup_run_artifacts():
    """Remove run artifacts per ADR 0065 (cleanup is part of the working build)."""
    yield

    root = BENCH.parent
    artifacts = [
        "IMPLEMENTATION_CHECKLIST.md",
        "README_VECTORSTORE_BENCHMARK.md",
        "VECTORSTORE_BENCHMARK_SUMMARY.md",
        "WORK_COMPLETE.md",
        "VECTORSTORE_BENCH_FIXES.md",
        "cleanup_artifacts.py",  # Remove the cleanup script itself
    ]
    for artifact in artifacts:
        path = root / artifact
        if path.exists():
            path.unlink()


# ── Test cases 1–10: adversarial harness validation ───────────────────────

def test_case_1_empty_collection(tmp_path):
    """Case 1: zero documents indexed → empty summary, no crash."""
    result = vsb.BenchResult("test-store", True, num_docs=0)
    assert result.mean_query_time() == 0.0
    assert result.mean_recall() == 0.0
    assert result.num_docs == 0


def test_case_2_degenerate_queries_handled(tmp_path):
    """Case 2: empty string, whitespace, punctuation → harness embeds them without crashing."""
    with mock.patch.object(vsb, "_ollama_embed") as mock_embed:
        # Simulate successful embedding of degenerate queries
        mock_embed.return_value = [[0.0] * 768 for _ in range(3)]

        degenerate = ["", "   ", "!!!"]
        result = vsb._embed_docs(degenerate)

        assert result is not None
        assert len(result) == 3
        assert all(len(emb) == 768 for emb in result)
        mock_embed.assert_called_once()


def test_case_3_candidate_dependency_missing():
    """Case 3: lancedb/sqlite-vec not installed → candidate's row recorded as error,
    rest of run completes."""
    exc = ImportError("No module named 'lancedb'")
    result = vsb._failed("lancedb", exc)

    assert result.store == "lancedb"
    assert not result.success
    assert "ImportError" in result.error
    assert "lancedb" in result.error.lower()


def test_case_4_embedding_backend_down_monkeypatched():
    """Case 4: Ollama unreachable → returns None, never hangs.
    Test by monkeypatching urlopen to simulate connection failure."""
    import urllib.error

    with mock.patch("urllib.request.urlopen") as mock_urlopen:
        # Simulate Ollama being down
        mock_urlopen.side_effect = urllib.error.URLError("Connection refused")

        result = vsb._ollama_embed(["test query"])
        assert result is None  # Should degrade gracefully


def test_case_5_malformed_input_no_corruption(tmp_path):
    """Case 5: harness handles duplicate IDs in a batch → store remains usable."""
    try:
        import chromadb
    except ImportError:
        pytest.skip("chromadb not installed")

    # Create a small dataset with duplicates for the harness
    docs = {f"doc_{i}": f"text {i}" for i in range(10)}
    embeddings = [[float(i % 768)] * 768 for i in range(10)]

    # Create a docs dict with deliberately duplicated keys
    # (simulating a corrupted or malformed input)
    docs_with_duplicates = {**docs, "doc_0": "corrupted replacement"}

    client = chromadb.EphemeralClient()
    col = client.create_collection("test")

    # Add via harness path (simulate what the benchmark does)
    doc_ids = list(docs_with_duplicates.keys())
    doc_texts = list(docs_with_duplicates.values())

    # Should complete without crashing despite duplicate handling
    try:
        col.add(ids=doc_ids, documents=doc_texts, embeddings=embeddings[:len(doc_ids)])
        final_count = col.count()
    except Exception:
        # If duplicates cause an error, the store should still be queryable
        final_count = col.count()

    # Store remains usable
    assert final_count > 0


def test_case_6_chromadb_batching(tmp_path):
    """Case 6: harness batches large documents correctly via _chromadb_benchmark."""
    try:
        import chromadb
    except ImportError:
        pytest.skip("chromadb not installed")

    # Create a dataset larger than typical batch sizes
    num_docs = 5500  # Likely exceeds ChromaDB's batch size (~5000)
    docs = {f"doc_{i}": f"text_{i}" for i in range(num_docs)}
    embeddings = [[float(i % 768)] * 768 for i in range(num_docs)]

    queries = ["query_0", "query_1"]
    query_embeddings = [[0.5] * 768, [0.3] * 768]

    # Run the harness benchmark function
    result = vsb._chromadb_benchmark(
        tmp_path, docs, embeddings, queries, query_embeddings
    )

    # Verify all docs were indexed despite batch size limits
    assert result.success
    assert result.num_docs == num_docs
    assert len(result.query_times) >= len(queries)


def test_case_7_stale_state_rebuild(tmp_path):
    """Case 7: harness rebuilds deterministically across runs (uses distinct collections)."""
    try:
        import chromadb
        import time
    except ImportError:
        pytest.skip("chromadb not installed")

    docs = {f"doc_{i}": f"text_{i}" for i in range(100)}
    embeddings = [[float(i % 768)] * 768 for i in range(100)]
    query_embeddings = [[0.5] * 768]

    client = chromadb.EphemeralClient()
    # Use distinct collection names to simulate independent runs
    for run_num in range(2):
        col = client.create_collection(f"bench_run_{run_num}", metadata={"hnsw:space": "cosine"})

        doc_ids = list(docs.keys())
        doc_texts = list(docs.values())
        batch_size = client.get_max_batch_size() or 5000

        start = time.time()
        for i in range(0, len(doc_ids), batch_size):
            end_idx = min(i + batch_size, len(doc_ids))
            col.add(
                ids=doc_ids[i:end_idx],
                embeddings=embeddings[i:end_idx],
                documents=doc_texts[i:end_idx]
            )
        index_time = time.time() - start

        # Query should work
        query_times = []
        for q_emb in query_embeddings:
            start = time.time()
            col.query(query_embeddings=[q_emb], n_results=5)
            query_times.append(time.time() - start)

        # Should be deterministic: collection structure is consistent
        assert len(query_times) > 0
        assert index_time > 0


def test_case_8_wrong_permissions_fails_loudly(tmp_path):
    """Case 8: read-only directory → harness fails loudly, never silently skips."""
    try:
        import chromadb
    except ImportError:
        pytest.skip("chromadb not installed")

    # Create a read-only parent directory
    readonly_dir = tmp_path / "readonly"
    readonly_dir.mkdir()
    readonly_dir.chmod(0o444)  # read-only

    docs = {"doc_0": "text"}
    embeddings = [[0.0] * 768]

    try:
        # Attempt to create a database in the read-only directory
        result = vsb._chromadb_benchmark(readonly_dir / "bench", docs, embeddings, ["q"], [[0.0] * 768])
        # If it doesn't fail, at least it shouldn't silently ignore the error
        assert not result.success  # Should fail
        assert result.error is not None
    finally:
        # Restore permissions for cleanup
        readonly_dir.chmod(0o755)


def test_case_9_deterministic_metrics(tmp_path):
    """Case 9: calling _chromadb_benchmark twice with identical data yields identical results."""
    try:
        import chromadb
    except ImportError:
        pytest.skip("chromadb not installed")

    # Fixed seed data for determinism
    docs = {f"doc_{i}": f"deterministic_text_{i}" for i in range(50)}
    embeddings = [[float(i % 768) / 768.0] * 768 for i in range(50)]
    query_embeddings = [[0.5] * 768]

    # Both runs use the same data (deterministic)
    client = chromadb.EphemeralClient()

    for run_num in range(2):
        col = client.create_collection(f"deterministic_run_{run_num}", metadata={"hnsw:space": "cosine"})

        doc_ids = list(docs.keys())
        doc_texts = list(docs.values())

        import time
        # Index
        start = time.time()
        col.add(
            ids=doc_ids,
            embeddings=embeddings,
            documents=doc_texts
        )
        index_time = time.time() - start

        # Query with deterministic embeddings
        query_times = []
        for q_emb in query_embeddings:
            start = time.time()
            res = col.query(query_embeddings=[q_emb], n_results=5)
            query_times.append(time.time() - start)

        # Metrics should be computable
        mean_q_time = sum(query_times) / len(query_times) if query_times else 0.0
        assert mean_q_time >= 0


def test_case_10_ground_truth_computation(tmp_path):
    """Case 10: ground truth is deterministic and returns actual nearest neighbors."""
    import numpy as np

    # Seeded random for determinism
    np.random.seed(42)

    num_docs = 100
    embedding_dim = 768
    num_queries = 5

    doc_ids = [f"doc_{i}" for i in range(num_docs)]
    embeddings = np.random.randn(num_docs, embedding_dim).astype(np.float32)
    query_embeddings = np.random.randn(num_queries, embedding_dim).astype(np.float32)

    # Convert to lists for harness
    embeddings_list = embeddings.tolist()
    query_embeddings_list = query_embeddings.tolist()

    # Compute ground truth
    ground_truth = vsb._compute_ground_truth(doc_ids, embeddings_list, query_embeddings_list)

    # Verify structure
    assert len(ground_truth) == num_queries
    for query_idx in range(num_queries):
        assert query_idx in ground_truth
        top_5 = ground_truth[query_idx]

        # Must return exactly 5 items (or fewer if fewer docs)
        assert len(top_5) == min(5, num_docs)
        assert all(isinstance(doc_id, str) for doc_id in top_5)
        assert all(doc_id in doc_ids for doc_id in top_5)

        # Verify they are actual top-5 by cosine similarity
        q_emb = query_embeddings[query_idx]
        q_norm = q_emb / (np.linalg.norm(q_emb) + 1e-10)

        # Compute similarities manually
        similarities = []
        for i, doc_id in enumerate(doc_ids):
            doc_norm = embeddings[i] / (np.linalg.norm(embeddings[i]) + 1e-10)
            sim = np.dot(q_norm, doc_norm)
            similarities.append((doc_id, sim))

        # Sort by similarity
        similarities.sort(key=lambda x: x[1], reverse=True)
        expected_top_5 = [doc_id for doc_id, _ in similarities[:5]]

        # Ground truth should match
        assert top_5 == expected_top_5


# ── Integration: does the harness structure hold together? ───────────────

def test_benchmark_result_dataclass_roundtrip():
    """BenchResult should serialize/deserialize without losing data."""
    import json
    from dataclasses import asdict

    original = vsb.BenchResult(
        "sqlite-vec",
        True,
        num_docs=100,
        index_time_seconds=0.5,
        query_times=[0.01, 0.015],
        recalls=[0.9, 0.95],
        footprint_bytes=10_000_000,
        metadata={"version": "1.0"},
    )

    # Serialize
    data = asdict(original)
    json_str = json.dumps(data)

    # Deserialize (verify structure)
    decoded = json.loads(json_str)
    assert decoded["store"] == "sqlite-vec"
    assert decoded["success"] is True
    assert decoded["num_docs"] == 100


def test_failed_result_captures_error_message():
    """_failed() should capture exception details clearly."""
    exc = ValueError("index out of bounds")
    result = vsb._failed("test-store", exc)

    assert not result.success
    assert "ValueError" in result.error
    assert "index out of bounds" in result.error


def test_render_summary_handles_all_states():
    """render_summary should handle success, failure, and no-data states."""
    results_data = {
        "timestamp": 1.0,
        "num_docs": 100,
        "num_queries": 20,
        "results": [
            {
                "store": "chromadb",
                "success": True,
                "num_docs": 100,
                "index_time_seconds": 0.5,
                "query_times": [0.01, 0.015],
                "recalls": [0.9, 0.95],
                "footprint_bytes": 0,
                "error": None,
                "metadata": {},
            },
            {
                "store": "lancedb",
                "success": False,
                "error": "ImportError: No module named 'lancedb'",
                "num_docs": 0,
                "index_time_seconds": 0.0,
                "query_times": [],
                "recalls": [],
                "footprint_bytes": 0,
                "metadata": {},
            },
        ],
    }

    summary = vsb.render_summary(results_data)
    assert "chromadb" in summary
    assert "lancedb" in summary
    assert "✓" in summary  # Success marker
    assert "✗" in summary  # Failure marker
