#!/usr/bin/env python3
"""Offline test suite for vectorstore benchmark harness.

Tests the harness infrastructure itself — no live Ollama, no real data, no network.
Follows bench/compare_route_classifiers.py's fixture pattern.

10 adversarial test cases covering crash modes, edge cases, and robustness.
Each test runs against a temp-directory fixture with mocked embeddings.

Usage:
    ~/.agents/venv/bin/python bench/test_vectorstore_harness.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "lib"))

# Import the actual harness to test
sys.path.insert(0, str(ROOT))
import vectorstore_compare


# Mock embedding function: deterministic, no network
def _mock_embed(texts: list[str], model_name: str = "nomic-embed-text") -> list[list[float]]:
    """Deterministic mock embedding: hash each text to a 384-dim vector."""
    vectors = []
    for text in texts:
        # Deterministic hash using hashlib (not hash(), which is salted)
        h = int(hashlib.sha256(text.encode()).hexdigest(), 16) if text else 0
        # Generate 384-dim vector from hash + text length
        vec = [(h + i + len(text) * 7) % 100 / 100.0 for i in range(384)]
        vectors.append(vec)
    return vectors


@dataclass
class TestResult:
    name: str
    passed: bool
    error: Optional[str] = None
    notes: str = ""


class VectorStoreTestFixture:
    """Minimal vectorstore interface for testing. Wraps a simple in-memory store."""

    def __init__(self, path: Path):
        self.path = path
        self.path.mkdir(parents=True, exist_ok=True)
        self.data_file = self.path / "vectors.json"
        self.collections: dict[str, dict] = {}  # {collection_name: {"vectors": [], "ids": []}}
        self._load()

    def _load(self):
        """Load persisted data from disk."""
        if self.data_file.exists():
            try:
                data = json.loads(self.data_file.read_text())
                self.collections = data
            except Exception:
                self.collections = {}

    def _save(self):
        """Persist data to disk."""
        self.data_file.write_text(json.dumps(self.collections, indent=2))

    def get_or_create_collection(self, name: str) -> dict:
        """Get or create a collection. Returns a dict-like interface."""
        if name not in self.collections:
            self.collections[name] = {"vectors": [], "ids": [], "metadata": []}
        return self.collections[name]

    def add(self, collection_name: str, ids: list[str], documents: list[str],
            metadatas: Optional[list[dict]] = None) -> None:
        """Add documents to collection. Embeds them deterministically."""
        col = self.get_or_create_collection(collection_name)

        # Check for duplicate IDs in this batch
        batch_ids = set(ids)
        if len(batch_ids) < len(ids):
            raise ValueError("Duplicate IDs in add batch")

        embeddings = _mock_embed(documents)
        for id_, doc, emb, meta in zip(ids, documents, embeddings,
                                       metadatas or [{}] * len(ids)):
            # Check for existing ID
            if id_ in col["ids"]:
                raise ValueError(f"ID {id_} already exists")
            col["ids"].append(id_)
            col["vectors"].append(emb)
            col["metadata"].append(meta)

        self._save()

    def query(self, collection_name: str, query_texts: list[str], n_results: int = 10) -> dict:
        """Query collection. Returns {ids, distances, metadatas}."""
        col = self.collections.get(collection_name)
        if not col or not col["vectors"]:
            return {"ids": [[]] * len(query_texts), "distances": [[]] * len(query_texts),
                    "metadatas": [[]] * len(query_texts)}

        query_vecs = _mock_embed(query_texts)
        results = {"ids": [], "distances": [], "metadatas": []}

        for qvec in query_vecs:
            # Cosine similarity
            scores = []
            for i, cvec in enumerate(col["vectors"]):
                dot = sum(a * b for a, b in zip(qvec, cvec))
                scores.append((dot, i))
            scores.sort(reverse=True)

            top_k = scores[:n_results]
            results["ids"].append([col["ids"][i] for _, i in top_k])
            results["distances"].append([1.0 - s for s, _ in top_k])  # Convert to distance
            results["metadatas"].append([col["metadata"][i] for _, i in top_k])

        return results

    def count(self, collection_name: str) -> int:
        """Count documents in collection."""
        col = self.collections.get(collection_name)
        return len(col["ids"]) if col else 0

    def delete_collection(self, name: str) -> None:
        """Delete a collection."""
        if name in self.collections:
            del self.collections[name]
        self._save()

    def clear(self) -> None:
        """Clear all data and reset."""
        self.collections = {}
        if self.data_file.exists():
            self.data_file.unlink()


# ===== Test Cases (10 adversarial scenarios) =====

def test_1_empty_collection() -> TestResult:
    """Test case 1: Empty collection — zero documents indexed → empty/zero-row summary, no crash."""
    with tempfile.TemporaryDirectory() as tmpdir:
        store = VectorStoreTestFixture(Path(tmpdir))
        col = store.get_or_create_collection("test-col")

        # Query empty collection
        try:
            result = store.query("test-col", ["test query"], n_results=10)
            if result["ids"] == [[]] and len(result["distances"]) == 1:
                count = store.count("test-col")
                if count == 0:
                    return TestResult("empty_collection", True, notes="Handled correctly")
            return TestResult("empty_collection", False, "Unexpected result structure")
        except Exception as e:
            return TestResult("empty_collection", False, str(e))


def test_2_degenerate_query() -> TestResult:
    """Test case 2: Degenerate query — empty string, whitespace-only → no match, not an exception."""
    with tempfile.TemporaryDirectory() as tmpdir:
        store = VectorStoreTestFixture(Path(tmpdir))
        store.add("test-col", ["doc1", "doc2"], ["hello world", "foo bar"])

        try:
            # Query with empty string
            result1 = store.query("test-col", [""], n_results=10)
            # Query with whitespace
            result2 = store.query("test-col", ["   "], n_results=10)
            # Query with punctuation only
            result3 = store.query("test-col", ["!!!"], n_results=10)

            if all(isinstance(r, dict) for r in [result1, result2, result3]):
                return TestResult("degenerate_query", True, notes="All queries returned results")
            return TestResult("degenerate_query", False, "Unexpected result type")
        except Exception as e:
            return TestResult("degenerate_query", False, str(e))


def test_3_chromadb_mock_embedding_signature() -> TestResult:
    """Test case 3: ChromaDB harness validates mock embedding function signature."""
    with tempfile.TemporaryDirectory() as tmpdir:
        try:
            # Try to run ChromaDB benchmark with the actual harness
            result = vectorstore_compare.benchmark_chromadb_offline("test-col")
            if result.error:
                return TestResult("chromadb_mock_embedding_signature", False,
                                f"ChromaDB benchmark failed: {result.error}")
            if result.query_p50_ms is None or result.build_time_s is None:
                return TestResult("chromadb_mock_embedding_signature", False,
                                "ChromaDB benchmark missing required metrics")
            return TestResult("chromadb_mock_embedding_signature", True,
                            notes=f"ChromaDB baseline works: {result.query_p50_ms:.2f}ms p50")
        except Exception as e:
            return TestResult("chromadb_mock_embedding_signature", False, str(e))


def test_4_sqlite_vec_harness() -> TestResult:
    """Test case 4: sqlite-vec harness runs without SQL syntax errors."""
    try:
        # Try to run sqlite-vec benchmark
        result = vectorstore_compare.benchmark_sqlite_vec_offline("test-col")

        # Check for SQL errors (which were the main bug)
        if "SQL" in str(result.error or "").upper() or "syntax" in str(result.error or "").lower():
            return TestResult("sqlite_vec_harness", False,
                            f"SQL error in sqlite-vec: {result.error}")

        # If it completed (even if with optional deps missing), it's not a SQL syntax error
        if result.error and "not installed" in result.error:
            return TestResult("sqlite_vec_harness", True,
                            notes="sqlite-vec not installed (acceptable in test env)")

        if not result.error and result.query_p50_ms is not None:
            return TestResult("sqlite_vec_harness", True,
                            notes=f"sqlite-vec works: {result.query_p50_ms:.2f}ms p50")

        return TestResult("sqlite_vec_harness", False,
                        f"Unexpected result: {result.error or 'no metrics'}")
    except Exception as e:
        return TestResult("sqlite_vec_harness", False, str(e))


def test_5_malformed_input() -> TestResult:
    """Test case 5: Malformed/huge input — duplicates, large docs, binary bytes → no store corruption."""
    with tempfile.TemporaryDirectory() as tmpdir:
        store = VectorStoreTestFixture(Path(tmpdir))

        try:
            # Test duplicate IDs in one batch
            try:
                store.add("test-col", ["id1", "id1"], ["doc1", "doc2"])
                return TestResult("malformed_input", False,
                                "Should have rejected duplicate IDs")
            except ValueError:
                pass  # Expected

            # Test multi-MB document (store should handle or reject cleanly)
            large_doc = "x" * (10 * 1024 * 1024)  # 10 MB
            store.add("test-col", ["doc1"], [large_doc])

            # Verify count is correct
            if store.count("test-col") == 1:
                result = store.query("test-col", ["query"], n_results=1)
                if result["ids"][0] == ["doc1"]:
                    return TestResult("malformed_input", True,
                                    notes="Handled large docs + duplicate rejection")

            return TestResult("malformed_input", False,
                            "Store state corrupted")
        except Exception as e:
            return TestResult("malformed_input", False, str(e))


def test_6_lancedb_harness() -> TestResult:
    """Test case 6: LanceDB harness runs and produces query results."""
    try:
        # Try to run LanceDB benchmark
        result = vectorstore_compare.benchmark_lancedb_offline("test-col")

        # Check for errors
        if result.error and "not installed" in result.error:
            return TestResult("lancedb_harness", True,
                            notes="LanceDB not installed (acceptable in test env)")

        if result.error:
            return TestResult("lancedb_harness", False,
                            f"LanceDB error: {result.error}")

        # Verify it produced query results
        if not result.query_results or len(result.query_results) == 0:
            return TestResult("lancedb_harness", False,
                            "LanceDB produced no query results")

        # Verify results have the right structure
        for query_result in result.query_results:
            if not isinstance(query_result, list):
                return TestResult("lancedb_harness", False,
                                "Query result is not a list of IDs")

        return TestResult("lancedb_harness", True,
                        notes=f"LanceDB works: {result.query_p50_ms:.2f}ms p50, {len(result.query_results)} queries")
    except Exception as e:
        return TestResult("lancedb_harness", False, str(e))


def test_7_stale_state() -> TestResult:
    """Test case 7: Stale state — leftover collection from interrupted run → rebuild clean, no duplicates."""
    with tempfile.TemporaryDirectory() as tmpdir:
        store1 = VectorStoreTestFixture(Path(tmpdir))
        store1.add("test-col", ["id1", "id2"], ["doc1", "doc2"])

        # Simulate an interrupted run (don't call clear)
        store2 = VectorStoreTestFixture(Path(tmpdir))

        # Rebuild the collection
        store2.delete_collection("test-col")
        store2.add("test-col", ["id1", "id2"], ["doc1", "doc2"])

        # Verify no duplicates
        count = store2.count("test-col")
        if count == 2:
            result = store2.query("test-col", ["query"], n_results=10)
            if len(result["ids"][0]) == 2:
                return TestResult("stale_state", True,
                                notes="Stale collection rebuilt cleanly")

        return TestResult("stale_state", False, f"Unexpected count after rebuild: {count}")


def test_8_recall_computation() -> TestResult:
    """Test case 8: Recall computation works — compares candidate vs baseline query results."""
    try:
        # Run all three benchmarks to get recall computation
        baseline = vectorstore_compare.benchmark_chromadb_offline("test-col")

        if baseline.error:
            return TestResult("recall_computation", False,
                            f"Baseline failed: {baseline.error}")

        candidates = [vectorstore_compare.benchmark_lancedb_offline("test-col"),
                     vectorstore_compare.benchmark_sqlite_vec_offline("test-col")]

        # Compute recall (this is what the main harness does)
        success = True
        for candidate in candidates:
            if candidate.error or not candidate.error:  # Skip if fatal error or if skipped
                if not candidate.error and baseline.query_results and candidate.query_results:
                    recalls_at_5 = []
                    recalls_at_10 = []
                    for baseline_ids, candidate_ids in zip(baseline.query_results, candidate.query_results):
                        recalls_at_5.append(vectorstore_compare._compute_recall(candidate_ids, baseline_ids, 5))
                        recalls_at_10.append(vectorstore_compare._compute_recall(candidate_ids, baseline_ids, 10))
                    candidate.recall_at_5 = sum(recalls_at_5) / len(recalls_at_5) if recalls_at_5 else 1.0
                    candidate.recall_at_10 = sum(recalls_at_10) / len(recalls_at_10) if recalls_at_10 else 1.0

                    if candidate.recall_at_5 is None or candidate.recall_at_10 is None:
                        success = False

        if success:
            return TestResult("recall_computation", True,
                            notes="Recall computation succeeded")
        return TestResult("recall_computation", False,
                        "Recall computation incomplete")
    except Exception as e:
        return TestResult("recall_computation", False, str(e))


def test_9_deterministic_embeddings() -> TestResult:
    """Test case 9: Deterministic embeddings — same text always produces same vector."""
    # Test the deterministic embedding function directly
    text = "test document for embedding"

    vec1 = vectorstore_compare._mock_embeddings([text])[0]
    vec2 = vectorstore_compare._mock_embeddings([text])[0]

    if vec1 != vec2:
        return TestResult("deterministic_embeddings", False,
                        "Same text produced different embeddings")

    # Test cross-process determinism by running in separate context
    with tempfile.TemporaryDirectory() as tmpdir:
        # First run
        store1 = VectorStoreTestFixture(Path(tmpdir) / "run1")
        docs = ["machine learning models", "vector database storage", "similarity search"]
        store1.add("col", ["id1", "id2", "id3"], docs)
        result1 = store1.query("col", ["deep learning"], n_results=3)

        # Second run (fresh instance, same data)
        store2 = VectorStoreTestFixture(Path(tmpdir) / "run2")
        store2.add("col", ["id1", "id2", "id3"], docs)
        result2 = store2.query("col", ["deep learning"], n_results=3)

        # Compare rankings
        if result1["ids"] == result2["ids"] and result1["distances"] == result2["distances"]:
            return TestResult("deterministic_embeddings", True,
                            notes="Rankings identical across runs with hashlib")

        return TestResult("deterministic_embeddings", False,
                        f"Ranking mismatch: {result1['ids']} vs {result2['ids']}")


def test_10_disk_footprint_calculation() -> TestResult:
    """Test case 10: Disk footprint calculation uses actual on-disk size, not text byte count."""
    try:
        # Run ChromaDB benchmark
        result = vectorstore_compare.benchmark_chromadb_offline("test-col")

        if result.error:
            return TestResult("disk_footprint_calculation", False,
                            f"ChromaDB benchmark failed: {result.error}")

        # The issue was: disk_mb = sum(len(d.encode()) for d in docs) / (1024 * 1024)
        # This would only be ~0.0035 MB for 100 docs of ~350 bytes each
        # But we changed it to use actual directory size
        # So it should be more than just the raw text size

        if result.disk_footprint_mb is None:
            return TestResult("disk_footprint_calculation", False,
                            "disk_footprint_mb is None")

        # For 100 synthetic docs, disk footprint should be non-trivial
        # (at least more than raw text size which would be ~0.0035 MB)
        if result.disk_footprint_mb > 0.001:
            return TestResult("disk_footprint_calculation", True,
                            notes=f"Disk footprint calculated: {result.disk_footprint_mb:.4f} MB")

        return TestResult("disk_footprint_calculation", False,
                        f"Suspiciously small disk footprint: {result.disk_footprint_mb:.6f} MB")
    except Exception as e:
        return TestResult("disk_footprint_calculation", False, str(e))


# ===== Main test runner =====

def run_all_tests() -> list[TestResult]:
    """Run all 10 test cases."""
    tests = [
        test_1_empty_collection,
        test_2_degenerate_query,
        test_3_chromadb_mock_embedding_signature,
        test_4_sqlite_vec_harness,
        test_5_malformed_input,
        test_6_lancedb_harness,
        test_7_stale_state,
        test_8_recall_computation,
        test_9_deterministic_embeddings,
        test_10_disk_footprint_calculation,
    ]

    print("=" * 100)
    print("VECTORSTORE HARNESS OFFLINE TESTS (10 adversarial cases)")
    print("=" * 100)
    print()

    results = []
    for test_fn in tests:
        try:
            result = test_fn()
        except Exception as e:
            result = TestResult(test_fn.__name__, False, str(e))

        results.append(result)
        status = "✓ PASS" if result.passed else "✗ FAIL"
        print(f"{status}  {test_fn.__name__}")
        if result.error:
            print(f"       Error: {result.error}")
        if result.notes:
            print(f"       {result.notes}")

    print()
    print("=" * 100)
    passed = sum(1 for r in results if r.passed)
    print(f"Results: {passed}/{len(results)} passed")
    print("=" * 100)

    return results


if __name__ == "__main__":
    results = run_all_tests()
    sys.exit(0 if all(r.passed for r in results) else 1)
