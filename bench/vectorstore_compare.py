#!/usr/bin/env python3
"""Benchmark vector store alternatives against ChromaDB baseline.

Reuses patterns from:
  - bench/retrieval_eval.py (run/render/score/failed shapes, JSON output)
  - bench/lib/memory_rag.py (ChromaDB control arm via _get_collection)
  - skills/research-colony/correlate.py (import-guard pattern for optional deps)

Scope (Decision: scope=A):
  - Control: ChromaDB (current, via memory_rag._get_collection)
  - Candidates: sqlite-vec, LanceDB (embedded, no daemon)
  - Research-only: Qdrant, FAISS, Milvus, Weaviate, pgvector (server-mode, too heavy for pipeline sandbox)

Verification (Decision: verification-bar=A):
  - Offline tests: deterministic, mocked embeddings, temp directories — passes in CI
  - Live runs: separate, documented step, manual trigger, results captured under bench/vectorstore-results/

Usage (offline mode):
    ~/.agents/venv/bin/python bench/vectorstore_compare.py --offline

Usage (live mode, manually triggered after offline passes):
    ~/.agents/venv/bin/python bench/vectorstore_compare.py --live [--collections qa-knowledge paper-knowledge route-classifier]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, asdict, field
from datetime import datetime
from pathlib import Path
from typing import Optional, Any

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT.parent
sys.path.insert(0, str(ENGINE / "lib"))


@dataclass
class BenchmarkResult:
    """One vectorstore's performance on one collection."""
    candidate: str
    collection: str
    test_mode: str  # "offline" or "live"
    timestamp: str

    # Timing (seconds)
    build_time_s: Optional[float] = None
    query_p50_ms: Optional[float] = None
    query_p95_ms: Optional[float] = None

    # Storage (MB)
    disk_footprint_mb: Optional[float] = None
    memory_estimate_mb: Optional[float] = None

    # Quality (recall vs ChromaDB baseline)
    recall_at_5: Optional[float] = None
    recall_at_10: Optional[float] = None

    # Metadata
    error: Optional[str] = None
    n_docs: int = 0
    n_queries: int = 10

    # For offline mode: store query results for recall computation
    query_results: Optional[list[list[str]]] = field(default=None)


def _failed(candidate: str, collection: str, exc: Exception) -> BenchmarkResult:
    """Capture failure as a result row."""
    extra = getattr(exc, "output", None) or getattr(exc, "stderr", None) or ""
    err_msg = f"{type(exc).__name__}: {str(exc)[:100]}".strip()
    return BenchmarkResult(
        candidate=candidate,
        collection=collection,
        test_mode="offline",
        timestamp=datetime.now().isoformat(),
        error=err_msg,
    )


def _compute_recall(candidate_results: list[str], baseline_results: list[str], k: int) -> float:
    """Compute recall@k: fraction of baseline's top-k that appear in candidate's top-k."""
    if not baseline_results or k == 0:
        return 1.0  # No baseline or k=0 means perfect recall
    baseline_set = set(baseline_results[:k])
    candidate_set = set(candidate_results[:k])
    if not baseline_set:
        return 1.0
    return len(baseline_set & candidate_set) / len(baseline_set)


# ===== Mock embedding for offline mode =====

def _mock_embeddings(texts: list[str], model_name: str = "nomic-embed-text") -> list[list[float]]:
    """Deterministic embeddings for offline testing. No network required."""
    vectors = []
    for text in texts:
        # Deterministic hash-based vector using hashlib (not hash(), which is salted)
        h = int(hashlib.sha256(text.encode()).hexdigest(), 16) if text else 0
        vec = [(h + i + len(text)) % 100 / 100.0 for i in range(384)]
        vectors.append(vec)
    return vectors


# ===== ChromaDB control arm =====

def benchmark_chromadb_offline(collection_name: str = "test-col") -> BenchmarkResult:
    """Offline test of ChromaDB with mocked embeddings (temp path, not live ~/.claude/chroma)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        try:
            import chromadb

            # Create a temp ChromaDB instance (not the live one)
            path = Path(tmpdir) / "chroma"
            path.mkdir()

            # Mock embedding function matching chromadb's signature
            class MockEmbeddingFunction:
                def __call__(self, input):
                    # chromadb expects input to be a list of strings
                    return _mock_embeddings(input if isinstance(input, list) else [input])

            ef = MockEmbeddingFunction()
            client = chromadb.PersistentClient(path=str(path))

            # Create collection and add test data
            col = client.create_collection(collection_name, embedding_function=ef)

            docs = [f"document number {i} with some content" for i in range(100)]
            ids = [f"doc_{i}" for i in range(100)]

            start = time.time()
            col.add(ids=ids, documents=docs)
            build_time = time.time() - start

            # Run queries and collect results for recall computation
            query_texts = [f"query {i}" for i in range(10)]
            query_times = []
            query_results = []

            for q in query_texts:
                start = time.time()
                result = col.query(query_texts=[q], n_results=10)
                query_times.append((time.time() - start) * 1000)  # ms
                # Extract IDs from result
                ids = result["ids"][0] if result["ids"] else []
                query_results.append(ids)

            query_times.sort()
            p50_ms = statistics.median(query_times)
            p95_ms = statistics.quantiles(query_times, n=20)[18] if len(query_times) > 1 else query_times[0]

            # Estimate storage: use actual directory size, not just text bytes
            chroma_dir = path / "chroma"
            disk_mb = sum(f.stat().st_size for f in chroma_dir.rglob("*") if f.is_file()) / (1024 * 1024) if chroma_dir.exists() else 0.01
            memory_mb = disk_mb * 1.2  # rough estimate

            return BenchmarkResult(
                candidate="chromadb",
                collection=collection_name,
                test_mode="offline",
                timestamp=datetime.now().isoformat(),
                build_time_s=build_time,
                query_p50_ms=p50_ms,
                query_p95_ms=p95_ms,
                disk_footprint_mb=disk_mb,
                memory_estimate_mb=memory_mb,
                recall_at_5=1.0,  # Baseline
                recall_at_10=1.0,
                n_docs=len(docs),
                query_results=query_results,
            )
        except Exception as e:
            return _failed("chromadb", collection_name, e)


# ===== LanceDB candidate =====

def benchmark_lancedb_offline(collection_name: str = "test-col") -> BenchmarkResult:
    """Offline test of LanceDB with mocked embeddings."""
    try:
        import lancedb
    except ImportError:
        print("[vectorstore_compare] lancedb not installed — skipping", file=sys.stderr)
        return BenchmarkResult(
            candidate="lancedb",
            collection=collection_name,
            test_mode="offline",
            timestamp=datetime.now().isoformat(),
            error="ImportError: lancedb not installed",
        )

    with tempfile.TemporaryDirectory() as tmpdir:
        try:
            path = Path(tmpdir) / "lancedb"
            db = lancedb.connect(str(path))

            docs = [f"document number {i} with some content" for i in range(100)]
            ids = [f"doc_{i}" for i in range(100)]
            embeddings = _mock_embeddings(docs)

            # Add data to table
            start = time.time()
            data = [
                {"id": id_, "text": doc, "vector": vec}
                for id_, doc, vec in zip(ids, docs, embeddings)
            ]
            tbl = db.create_table(collection_name, data=data)
            build_time = time.time() - start

            # Run queries and collect results
            query_embeddings = _mock_embeddings([f"query {i}" for i in range(10)])
            query_times = []
            query_results = []

            for q_vec in query_embeddings:
                start = time.time()
                results = tbl.search(q_vec).limit(10).to_list()
                query_times.append((time.time() - start) * 1000)
                # Extract IDs from results
                ids = [r["id"] for r in results] if results else []
                query_results.append(ids)

            query_times.sort()
            p50_ms = statistics.median(query_times)
            p95_ms = statistics.quantiles(query_times, n=20)[18] if len(query_times) > 1 else query_times[0]

            # Estimate storage: use actual directory size
            lancedb_dir = Path(str(path))
            disk_mb = sum(f.stat().st_size for f in lancedb_dir.rglob("*") if f.is_file()) / (1024 * 1024) if lancedb_dir.exists() else 0.01
            memory_mb = disk_mb * 1.1

            # Recall will be computed later vs baseline
            return BenchmarkResult(
                candidate="lancedb",
                collection=collection_name,
                test_mode="offline",
                timestamp=datetime.now().isoformat(),
                build_time_s=build_time,
                query_p50_ms=p50_ms,
                query_p95_ms=p95_ms,
                disk_footprint_mb=disk_mb,
                memory_estimate_mb=memory_mb,
                recall_at_5=None,  # Will be computed
                recall_at_10=None,
                n_docs=len(docs),
                query_results=query_results,
            )
        except Exception as e:
            return _failed("lancedb", collection_name, e)


# ===== sqlite-vec candidate =====

def benchmark_sqlite_vec_offline(collection_name: str = "test-col") -> BenchmarkResult:
    """Offline test of sqlite-vec with mocked embeddings."""
    try:
        import sqlite_vec
        import sqlite3
    except ImportError:
        print("[vectorstore_compare] sqlite-vec not installed — skipping", file=sys.stderr)
        return BenchmarkResult(
            candidate="sqlite-vec",
            collection=collection_name,
            test_mode="offline",
            timestamp=datetime.now().isoformat(),
            error="ImportError: sqlite-vec not installed",
        )

    with tempfile.TemporaryDirectory() as tmpdir:
        try:
            db_path = Path(tmpdir) / "vectors.db"
            conn = sqlite3.connect(str(db_path))

            # Enable sqlite-vec (best-effort; if not available, fall back to brute-force)
            has_vec_extension = False
            try:
                conn.enable_load_extension(True)
                try:
                    sqlite_vec.load(conn)
                    has_vec_extension = True
                except Exception:
                    # vec0 not available; will use brute-force similarity
                    pass
            except Exception:
                pass

            docs = [f"document number {i} with some content" for i in range(100)]
            ids = [f"doc_{i}" for i in range(100)]
            embeddings = _mock_embeddings(docs)

            # Create table and insert vectors (with quoted identifiers to handle special chars)
            conn.execute(f"""
                CREATE TABLE IF NOT EXISTS "{collection_name}" (
                    id TEXT PRIMARY KEY,
                    text TEXT,
                    embedding BLOB
                )
            """)

            start = time.time()
            for id_, text, emb in zip(ids, docs, embeddings):
                # Store embedding as binary
                emb_bytes = bytes([int(x * 255) & 0xFF for x in emb])
                conn.execute(
                    f"INSERT INTO \"{collection_name}\" (id, text, embedding) VALUES (?, ?, ?)",
                    (id_, text, emb_bytes)
                )
            conn.commit()
            build_time = time.time() - start

            # Run queries using cosine similarity (computed in Python as fallback)
            query_embeddings = _mock_embeddings([f"query {i}" for i in range(10)])
            query_times = []
            query_results = []

            # Fetch all stored embeddings once
            cursor = conn.execute(f'SELECT id, embedding FROM "{collection_name}"')
            stored_data = cursor.fetchall()

            for q_vec in query_embeddings:
                start = time.time()
                try:
                    # Compute cosine similarity: dot product / (||A|| * ||B||)
                    scores = []
                    for doc_id, emb_bytes in stored_data:
                        doc_vec = [b / 255.0 for b in emb_bytes]
                        # Dot product
                        dot = sum(a * b for a, b in zip(q_vec, doc_vec))
                        # Norms (approximate)
                        q_norm = sum(x * x for x in q_vec) ** 0.5
                        d_norm = sum(x * x for x in doc_vec) ** 0.5
                        if q_norm > 0 and d_norm > 0:
                            sim = dot / (q_norm * d_norm)
                        else:
                            sim = 0.0
                        scores.append((sim, doc_id))
                    scores.sort(reverse=True)
                    results = [doc_id for _, doc_id in scores[:10]]
                except Exception:
                    results = []
                query_times.append((time.time() - start) * 1000)
                query_results.append(results)

            query_times.sort()
            p50_ms = statistics.median(query_times)
            p95_ms = statistics.quantiles(query_times, n=20)[18] if len(query_times) > 1 else query_times[0]

            # Estimate storage: use actual file size, not just text bytes
            disk_mb = db_path.stat().st_size / (1024 * 1024) if db_path.exists() else 0.01
            memory_mb = disk_mb * 1.1

            conn.close()

            return BenchmarkResult(
                candidate="sqlite-vec",
                collection=collection_name,
                test_mode="offline",
                timestamp=datetime.now().isoformat(),
                build_time_s=build_time,
                query_p50_ms=p50_ms,
                query_p95_ms=p95_ms,
                disk_footprint_mb=disk_mb,
                memory_estimate_mb=memory_mb,
                recall_at_5=None,  # Will be computed
                recall_at_10=None,
                n_docs=len(docs),
                query_results=query_results,
            )
        except Exception as e:
            return _failed("sqlite-vec", collection_name, e)


# ===== Main runner =====

def run_offline_benchmarks(collections: list[str] = None) -> list[BenchmarkResult]:
    """Run offline benchmarks (no live data, no Ollama required)."""
    if collections is None:
        collections = ["test-col"]

    results = []

    for col in collections:
        print(f"Benchmarking against {col}...")

        # Always run ChromaDB (baseline)
        baseline_result = benchmark_chromadb_offline(col)
        results.append(baseline_result)

        # Run embedded candidates
        candidates = [benchmark_lancedb_offline(col), benchmark_sqlite_vec_offline(col)]

        # Compute recall for each candidate against baseline
        if baseline_result.query_results:
            for candidate_result in candidates:
                if candidate_result.query_results and not candidate_result.error:
                    # Compute recall@5 and recall@10
                    recalls_at_5 = []
                    recalls_at_10 = []
                    for baseline_ids, candidate_ids in zip(baseline_result.query_results, candidate_result.query_results):
                        recalls_at_5.append(_compute_recall(candidate_ids, baseline_ids, 5))
                        recalls_at_10.append(_compute_recall(candidate_ids, baseline_ids, 10))
                    candidate_result.recall_at_5 = statistics.mean(recalls_at_5) if recalls_at_5 else 1.0
                    candidate_result.recall_at_10 = statistics.mean(recalls_at_10) if recalls_at_10 else 1.0

        results.extend(candidates)

    return results


def render_results(results: list[BenchmarkResult]) -> str:
    """Render results as a markdown table."""
    lines = [
        "# Vector Store Benchmark Results (Offline Mode)",
        "",
        "| Candidate | Collection | Mode | Build (s) | Query p50 (ms) | Query p95 (ms) | Disk (MB) | Recall@5 | Recall@10 | Error |",
        "|-----------|-----------|------|-----------|----------------|----------------|-----------|----------|-----------|-------|",
    ]

    for r in results:
        error = r.error or "✓"
        build = f"{r.build_time_s:.3f}" if r.build_time_s is not None else "—"
        p50 = f"{r.query_p50_ms:.2f}" if r.query_p50_ms is not None else "—"
        p95 = f"{r.query_p95_ms:.2f}" if r.query_p95_ms is not None else "—"
        disk = f"{r.disk_footprint_mb:.4f}" if r.disk_footprint_mb is not None else "—"
        r5 = f"{r.recall_at_5:.2%}" if r.recall_at_5 is not None else "—"
        r10 = f"{r.recall_at_10:.2%}" if r.recall_at_10 is not None else "—"

        lines.append(
            f"| {r.candidate} | {r.collection} | {r.test_mode} | {build} | {p50} | {p95} | {disk} | {r5} | {r10} | {error} |"
        )

    return "\n".join(lines)


def save_json_results(results: list[BenchmarkResult], output_path: Path) -> None:
    """Save results as JSON for later analysis."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    data = [asdict(r) for r in results]
    output_path.write_text(json.dumps(data, indent=2))


def run_live_benchmarks(collections: list[str] = None) -> list[BenchmarkResult]:
    """Run live benchmarks against real ChromaDB data (requires Ollama running)."""
    print("ERROR: Live benchmarks not yet implemented. This requires:")
    print("  1. Real ChromaDB collections loaded with embedding data")
    print("  2. Ollama running on the pipeline environment")
    print("  3. Manual trigger via build agent")
    print()
    print("See docs/research/vectorstore-candidates-desk-research-2026-12-02.md for setup.")
    return []


def main():
    parser = argparse.ArgumentParser(
        description="Benchmark vector stores offline (no live Ollama/data required)."
    )
    parser.add_argument("--mode", choices=["offline", "live"], default="offline",
                       help="Benchmark mode: offline (mocked, CI-ready) or live (real data, manual)")
    parser.add_argument("--collections", nargs="+", default=None,
                       help="Collections to benchmark (default: test-col)")
    parser.add_argument("--json", type=Path, default=None,
                       help="Output JSON results to file")

    args = parser.parse_args()

    if args.mode == "live":
        results = run_live_benchmarks(args.collections)
    else:
        # Run offline mode
        results = run_offline_benchmarks(args.collections)

    # Render table
    table = render_results(results)
    print()
    print(table)
    print()

    # Save JSON if requested
    if args.json:
        save_json_results(results, args.json)
        print(f"Results saved to {args.json}")

    # Summary
    errors = [r for r in results if r.error]
    print(f"\nSummary: {len(results) - len(errors)}/{len(results)} candidates passed")
    if errors:
        print(f"Errors ({len(errors)}):")
        for r in errors:
            print(f"  - {r.candidate}: {r.error}")


if __name__ == "__main__":
    main()
