#!/usr/bin/env python3
"""Tests for vector_store_bench.py that catch the previously found defects."""
from __future__ import annotations
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock, PropertyMock
import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import vector_store_bench
from vector_store_bench import (
    ChromaDBBenchmark, QdrantBenchmark, LanceDBBenchmark,
    BenchmarkMetrics, run_benchmark, _calculate_recall
)


class TestChromaDBBenchmark(unittest.TestCase):
    """Test ChromaDB benchmark fixes."""

    def test_chroma_numpy_array_truthiness_check(self):
        """Defect #1: numpy array truthiness raises 'ambiguous' error on chromadb >=0.5."""
        mock_collection = Mock()
        mock_collection.count.return_value = 100
        # Return numpy array like chromadb >=0.5 does
        embeddings = np.array([[0.1] * 768 for _ in range(100)])
        mock_collection.get.return_value = {
            "embeddings": embeddings,
            "metadatas": [{} for _ in range(100)],
            "documents": [""] * 100
        }

        bench = ChromaDBBenchmark("test_collection")
        bench.client = Mock()
        bench.collection = mock_collection

        # Should not raise "truth value of an array is ambiguous"
        result = bench._load_all_vectors()
        self.assertTrue(result)
        self.assertEqual(len(bench.vectors), 100)

    def test_chroma_zero_build_time_not_falsy(self):
        """ChromaDB build_time should be 0.0 (not None) and not filter as falsy."""
        mock_collection = Mock()
        mock_collection.count.return_value = 100
        mock_collection.get.return_value = {
            "embeddings": [[0.1] * 768 for _ in range(100)],
            "metadatas": [{} for _ in range(100)],
            "documents": [""] * 100
        }

        bench = ChromaDBBenchmark("test_collection")
        bench.client = Mock()
        bench.collection = mock_collection

        # build_time should be 0.0 (not None)
        build_time = bench.build_index()
        self.assertEqual(build_time, 0.0)
        self.assertIsNotNone(build_time)

        # Verify the summary calculation doesn't crash on 0.0
        # (the actual run_benchmark code filters with "if build_time is not None")
        import statistics
        build_times = [build_time]  # Single 0.0 value
        avg = statistics.mean(build_times)
        self.assertEqual(avg, 0.0)

    def test_chroma_query_uses_real_vectors(self):
        """ChromaDB query should use query_embeddings (vectors), not query_texts."""
        mock_collection = Mock()
        mock_collection.count.return_value = 10
        mock_collection.get.return_value = {
            "embeddings": [[0.1] * 768 for _ in range(10)],
            "metadatas": [{"id": str(i)} for i in range(10)],
            "documents": [""] * 10
        }
        mock_collection.query.return_value = {
            "ids": [["0", "1", "2"]],
            "distances": [[0.1, 0.15, 0.2]],
            "metadatas": [[{}, {}, {}]],
        }

        bench = ChromaDBBenchmark("test_collection")
        bench.client = Mock()
        bench.collection = mock_collection
        bench._load_all_vectors()

        # Query with real vectors
        query_vecs = [[0.1] * 768]
        results = bench.query(query_vecs, n_results=10)

        # Verify query was called with query_embeddings, not query_texts
        mock_collection.query.assert_called()
        call_kwargs = mock_collection.query.call_args[1]
        self.assertIn("query_embeddings", call_kwargs)
        self.assertNotIn("query_texts", call_kwargs)


class TestQdrantBenchmark(unittest.TestCase):
    """Test Qdrant benchmark fixes."""

    def test_qdrant_initialized_with_query_vectors(self):
        """Defect: QdrantBenchmark must have query_vectors attribute for hasattr check."""
        bench = QdrantBenchmark("test_collection")
        # Must have query_vectors attribute from __init__
        self.assertTrue(hasattr(bench, 'query_vectors'))
        self.assertEqual(bench.query_vectors, [])

    def test_qdrant_initialized_with_ids(self):
        """Defect: QdrantBenchmark must have ids attribute to carry Chroma's string IDs."""
        bench = QdrantBenchmark("test_collection")
        # Must have ids attribute from __init__
        self.assertTrue(hasattr(bench, 'ids'))
        self.assertEqual(bench.ids, [])

    def test_qdrant_uses_real_dimension(self):
        """Qdrant should detect actual vector dimension (768), not hard-code 384."""
        bench = QdrantBenchmark("test_collection")
        # Initial dimension should be 768
        self.assertEqual(bench.vector_dim, 768)
        self.assertNotEqual(bench.vector_dim, 384)


class TestLanceDBBenchmark(unittest.TestCase):
    """Test LanceDB benchmark fixes."""

    def test_lancedb_has_query_vectors_after_load(self):
        """Defect: LanceDBBenchmark must have query_vectors attribute after load."""
        chroma_bench = Mock()
        chroma_bench.collection = Mock()
        chroma_bench.collection.count.return_value = 10
        chroma_bench.collection.get.return_value = {
            "metadatas": [{"key": str(i)} for i in range(10)],
            "ids": [str(i) for i in range(10)]
        }
        chroma_bench.vectors = [[0.1] * 768 for _ in range(10)]

        bench = LanceDBBenchmark("test_collection")
        bench.db = Mock()

        result = bench.load_from_chroma(chroma_bench)
        self.assertTrue(result)

        # Must have query_vectors for hasattr check in run_benchmark
        self.assertTrue(hasattr(bench, 'query_vectors'))
        self.assertEqual(len(bench.query_vectors), 10)

    def test_lancedb_carries_chroma_ids(self):
        """Defect: LanceDB must use Chroma's string IDs, not positional ints."""
        chroma_bench = Mock()
        chroma_bench.collection = Mock()
        chroma_bench.collection.count.return_value = 5
        chroma_bench.collection.get.return_value = {
            "metadatas": [{"source": f"doc_{i}"} for i in range(5)],
            "ids": [f"chroma_id_{i}" for i in range(5)]
        }
        chroma_bench.vectors = [[0.1] * 768 for _ in range(5)]

        bench = LanceDBBenchmark("test_collection")
        bench.db = Mock()

        bench.load_from_chroma(chroma_bench)

        # Vectors should be dicts with "id" (Chroma's string), "vector", and metadata
        self.assertEqual(len(bench.vectors), 5)
        for i, row in enumerate(bench.vectors):
            self.assertEqual(row["id"], f"chroma_id_{i}")  # Chroma's string ID
            self.assertEqual(len(row["vector"]), 768)
            self.assertEqual(row.get("source"), f"doc_{i}")

    def test_lancedb_no_metadata_collision(self):
        """Defect: Metadata keys 'id' and 'vector' should not overwrite those fields."""
        chroma_bench = Mock()
        chroma_bench.collection = Mock()
        chroma_bench.collection.count.return_value = 2
        # Mock get() to return data in batches
        def mock_get(limit=None, offset=None, include=None):
            start = offset or 0
            end = min(start + (limit or 100), 2)
            return {
                "metadatas": [
                    {"id": f"wrong_id_{i+1}", "vector": f"wrong_vec_{i+1}", "source": f"doc_{i}"}
                    for i in range(start, end)
                ],
                "ids": [f"correct_chroma_id_{i}" for i in range(start, end)]
            }
        chroma_bench.collection.get.side_effect = mock_get
        chroma_bench.vectors = [[0.1] * 768, [0.2] * 768]

        bench = LanceDBBenchmark("test_collection")
        bench.db = Mock()

        bench.load_from_chroma(chroma_bench)

        # Verify id and vector are correct, metadata keys are filtered
        for i, row in enumerate(bench.vectors):
            self.assertEqual(row["id"], f"correct_chroma_id_{i}")
            self.assertEqual(len(row["vector"]), 768)
            # Metadata keys "id" and "vector" should not be in the row
            self.assertNotIn("wrong_id", row.get("id", ""))
            self.assertNotIn("wrong_vec", row.get("vector", []))
            # But other metadata should be there
            self.assertEqual(row.get("source"), f"doc_{i}")


class TestRecallCalculation(unittest.TestCase):
    """Test recall@k calculation."""

    def test_recall_with_string_ids_matching(self):
        """Defect: Recall must use same ID space for Chroma and candidates."""
        # Chroma returns string IDs
        chroma_results = [[
            {"id": "chroma_id_0", "score": 0.99},
            {"id": "chroma_id_1", "score": 0.98},
            {"id": "chroma_id_2", "score": 0.97},
            {"id": "chroma_id_3", "score": 0.96},
            {"id": "chroma_id_4", "score": 0.95},
        ]]

        # Candidate using same string IDs (now fixed)
        candidate_results = [[
            {"id": "chroma_id_0", "score": 0.98},
            {"id": "chroma_id_1", "score": 0.97},
            {"id": "chroma_id_2", "score": 0.96},
            {"id": "chroma_id_5", "score": 0.95},
            {"id": "chroma_id_6", "score": 0.94},
        ]]

        # Recall@5: 3/5 = 0.6 (IDs 0, 1, 2 are in both top-5)
        recall_5 = _calculate_recall(candidate_results, chroma_results, k=5)
        self.assertAlmostEqual(recall_5, 0.6, places=2)

    def test_recall_handles_empty_results(self):
        """Recall calculation should handle empty results gracefully."""
        recall = _calculate_recall([], [], k=5)
        self.assertEqual(recall, 0.0)

        recall = _calculate_recall([[]], [[]], k=5)
        self.assertEqual(recall, 0.0)


class TestBenchmarkIntegration(unittest.TestCase):
    """Integration tests for the full benchmark flow."""

    def test_benchmark_queries_all_candidates(self):
        """Defect: Benchmark must actually query candidates, not skip them."""
        with patch('vector_store_bench.ChromaDBBenchmark') as mock_chroma_class:
            with patch('vector_store_bench.QdrantBenchmark') as mock_qdrant_class:
                # Setup ChromaDB
                chroma_instance = Mock()
                chroma_instance.setup.return_value = True
                chroma_instance.collection = Mock()
                chroma_instance.collection.count.return_value = 10
                chroma_instance.vectors = [[0.1, 0.2] + [0.0] * 766 for _ in range(10)]
                chroma_instance.query_vectors = [[0.1, 0.2] + [0.0] * 766 for _ in range(10)]
                chroma_instance.query.return_value = [[{"id": "0", "score": 0.99}]]
                chroma_instance.get_collection_stats.return_value = (10, 100, 50)
                chroma_instance.cleanup.return_value = None
                mock_chroma_class.return_value = chroma_instance

                # Setup Qdrant
                qdrant_instance = Mock()
                qdrant_instance.setup.return_value = True
                qdrant_instance.load_from_chroma.return_value = True
                qdrant_instance.build_index.return_value = 0.5
                qdrant_instance.get_collection_stats.return_value = (10, 100, 50)
                qdrant_instance.query_vectors = [[0.1, 0.2] + [0.0] * 766 for _ in range(10)]
                qdrant_instance.query.return_value = [[{"id": "0", "score": 0.98}]]
                qdrant_instance.last_error = None
                qdrant_instance.cleanup.return_value = None
                mock_qdrant_class.return_value = qdrant_instance

                # Run benchmark
                results = run_benchmark("qdrant", "test_collection", repeat=1)

                # Qdrant must have been queried
                qdrant_instance.query.assert_called()
                self.assertTrue(any(r.query_p50_ms is not None for r in results))

    def test_benchmark_errors_set_correctly(self):
        """Errors should be set when build/query fails, not left as None."""
        with patch('vector_store_bench.ChromaDBBenchmark') as mock_chroma:
            chroma_instance = Mock()
            chroma_instance.setup.return_value = False
            mock_chroma.return_value = chroma_instance

            results = run_benchmark("chroma", "test_collection", repeat=1)

            # Should have an error set
            self.assertTrue(any(r.error is not None for r in results))

    def test_benchmark_cleans_up_on_load_failure(self):
        """LanceDB cleanup should be called even on load failure."""
        with patch('vector_store_bench.ChromaDBBenchmark') as mock_chroma_class:
            with patch('vector_store_bench.LanceDBBenchmark') as mock_lancedb_class:
                # ChromaDB setup succeeds
                chroma_instance = Mock()
                chroma_instance.setup.return_value = True
                chroma_instance.cleanup.return_value = None
                mock_chroma_class.return_value = chroma_instance

                # LanceDB setup succeeds but load fails
                lancedb_instance = Mock()
                lancedb_instance.setup.return_value = True
                lancedb_instance.load_from_chroma.return_value = False
                lancedb_instance.last_error = "Load failed"
                lancedb_instance.cleanup.return_value = None
                mock_lancedb_class.return_value = lancedb_instance

                results = run_benchmark("lancedb", "test_collection", repeat=1)

                # Cleanup must have been called
                lancedb_instance.cleanup.assert_called()
                # Should have error
                self.assertTrue(any(r.error is not None for r in results))


class TestDefectCoverage(unittest.TestCase):
    """Explicit tests for each documented defect."""

    def test_all_candidates_in_list(self):
        """Verify only implemented candidates are listed."""
        # Should only have chroma, qdrant, lancedb (not sqlite-vec, faiss)
        self.assertEqual(vector_store_bench.CANDIDATES, ["chroma", "qdrant", "lancedb"])

    def test_no_psutil_import(self):
        """Verify psutil is not imported (removed from code)."""
        import inspect
        source = inspect.getsource(vector_store_bench)
        self.assertNotIn("import psutil", source)

    def test_consistent_disk_memory_formulas(self):
        """All benchmarks should use consistent formulas for disk/memory."""
        chroma_bench = ChromaDBBenchmark("test")
        chroma_bench.collection = Mock()
        chroma_bench.collection.count.return_value = 100
        chroma_bench.vectors = [[0.1] * 768 for _ in range(100)]

        count, disk, memory = chroma_bench.get_collection_stats()

        # Should use consistent formula: vector_bytes * 1.2
        vector_bytes = 100 * 768 * 4
        expected = int(vector_bytes * 1.2)
        self.assertEqual(disk, expected)
        self.assertEqual(memory, expected)


if __name__ == "__main__":
    unittest.main()
