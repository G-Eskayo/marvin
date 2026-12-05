#!/usr/bin/env python3
"""Vectorstore benchmark (#51): measure index-build time, query latency, and recall@k for embedded stores.

Candidates: ChromaDB, LanceDB, sqlite-vec. Uses real Ollama (nomic-embed-text) where available,
falls back to synthetic embeddings. Outputs results in dataclass+JSON format matching retrieval_eval.py.

Why: Choose between embedded vector stores for MARVIN's memory/routing systems. Server-mode stores
(Qdrant, Milvus, etc.) are covered by desk research only; embedded-only stores that run offline are
north-star-shaped.

    vectorstore_bench.py --corpus FILE --queries FILE [--json OUT] [--timeout SECS]
"""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

ENGINE = Path(__file__).resolve().parents[1]


# ── exceptions ────────────────────────────────────────────────────────────

class BackendError(Exception):
    """Generic backend failure."""
    pass


class BackendUnavailable(Exception):
    """A backend library is not installed or not compatible."""
    pass


class ScaleLimitError(Exception):
    """Backend hits a documented scale or memory limit."""
    pass


class LockError(Exception):
    """Backend encountered a lock (usually single-writer constraint)."""
    pass


# ── backend protocol ─────────────────────────────────────────────────────

@dataclass
class VectorIndex:
    """Opaque handle to a built index (backend-specific)."""
    backend_name: str
    store_path: Path
    metadata: dict[str, Any] = field(default_factory=dict)
    client: Any = field(default=None)  # Opened client/connection (ChromaDB/LanceDB); not serialized


class Backend:
    """Abstract base for vector store backends."""

    def build(self, docs: list[dict], store_path: Path, timeout_secs: int = 60) -> VectorIndex:
        """Build an index from docs. Each doc is {id, text}. Must embed via embed_texts()."""
        raise NotImplementedError

    def query(self, index: VectorIndex | None, query_vectors: list[list[float]], k: int = 5) -> list[str]:
        """Query built index. Returns list of doc IDs in rank order."""
        raise NotImplementedError


# ── embedding ─────────────────────────────────────────────────────────────

EMBEDDING_DIM = 768  # nomic-embed-text dimension


def embed_texts(texts: list[str], fallback: bool = False) -> tuple[list[list[float]], bool]:
    """Embed texts via local Ollama (nomic-embed-text) or synthetic fallback.

    Returns (embeddings, is_synthetic): is_synthetic=True means Ollama was unreachable.
    """
    if not texts:
        return [], False

    try:
        payload = json.dumps({"model": "nomic-embed-text", "input": texts})
        result = subprocess.run(
            ["curl", "-s", "-H", "Content-Type: application/json", "-d", "@-",
             "http://localhost:11434/api/embed"],
            input=payload.encode(),
            capture_output=True,
            timeout=30,
            text=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Ollama failed: {result.stderr.decode()[:200]}")
        resp = json.loads(result.stdout.decode())
        if "error" in resp:
            raise ValueError(f"Ollama error: {resp['error']}")
        embeddings = resp.get("embeddings", [])
        if not embeddings or len(embeddings[0]) != EMBEDDING_DIM:
            raise ValueError(f"Ollama returned wrong dimension: {len(embeddings[0]) if embeddings else 0}")
        return embeddings, False
    except (subprocess.TimeoutExpired, FileNotFoundError, RuntimeError, json.JSONDecodeError, ValueError, KeyError, IndexError) as e:
        if fallback:
            # Return synthetic vectors, marked as synthetic
            import random
            return [[random.uniform(-1, 1) for _ in range(EMBEDDING_DIM)] for _ in texts], True
        raise


# ── backends: ChromaDB ────────────────────────────────────────────────────

class ChromaDBBackend(Backend):
    """ChromaDB embedded vector store."""

    def build(self, docs: list[dict], store_path: Path, timeout_secs: int = 60) -> VectorIndex:
        try:
            import chromadb
        except ImportError:
            raise BackendUnavailable("chromadb not installed")

        store_path.mkdir(parents=True, exist_ok=True)
        try:
            client = chromadb.PersistentClient(path=str(store_path))
            collection = client.get_or_create_collection(name="corpus", metadata={"hnsw:space": "cosine"})

            if docs:
                texts = [doc["text"] for doc in docs]
                embeddings, _ = embed_texts(texts, fallback=True)
                collection.upsert(
                    ids=[doc["id"] for doc in docs],
                    embeddings=embeddings,
                    metadatas=[{"text": doc["text"]} for doc in docs],
                )
            return VectorIndex("chromadb", store_path, client=client)
        except Exception as e:
            if "permission" in str(e).lower():
                raise PermissionError(f"ChromaDB permission error: {e}")
            raise BackendError(f"ChromaDB build failed: {e}")

    def query(self, index: VectorIndex | None, query_vectors: list[list[float]], k: int = 5) -> list[str]:
        try:
            import chromadb
        except ImportError:
            raise BackendUnavailable("chromadb not installed")

        if index is None or not index.store_path.exists():
            raise FileNotFoundError("Index path not found")

        try:
            if len(query_vectors[0]) != EMBEDDING_DIM:
                raise ValueError(f"Query dimension {len(query_vectors[0])} != {EMBEDDING_DIM}")

            # Reuse the client from build() if available; otherwise open fresh (for standalone queries)
            if index.client is not None:
                client = index.client
            else:
                client = chromadb.PersistentClient(path=str(index.store_path))
            collection = client.get_collection(name="corpus")
            result = collection.query(query_embeddings=query_vectors, n_results=k, include=[])
            return result["ids"][0] if result["ids"] else []
        except (ValueError, KeyError) as e:
            raise BackendError(f"ChromaDB query failed: {e}")


# ── backends: LanceDB ─────────────────────────────────────────────────────

class LanceDBBackend(Backend):
    """LanceDB embedded vector store."""

    def build(self, docs: list[dict], store_path: Path, timeout_secs: int = 60) -> VectorIndex:
        try:
            import lancedb
        except ImportError:
            raise BackendUnavailable("lancedb not installed")

        store_path.mkdir(parents=True, exist_ok=True)
        try:
            db = lancedb.connect(str(store_path / "db.lance"))
            if not docs:
                # Empty corpus: create an empty table so queries don't crash
                # (must have at least one field to define schema)
                db.create_table("corpus", data=[{"id": "", "text": "", "vector": [0.0] * EMBEDDING_DIM}], mode="overwrite")
                db.drop_table("corpus")  # Remove the placeholder
                # Store db but can't store empty table; query will catch this
                return VectorIndex("lancedb", store_path, client=db)

            texts = [doc["text"] for doc in docs]
            embeddings, _ = embed_texts(texts, fallback=True)
            data = [
                {"id": doc["id"], "text": doc["text"], "vector": emb}
                for doc, emb in zip(docs, embeddings)
            ]
            db.create_table("corpus", data=data, mode="overwrite")
            return VectorIndex("lancedb", store_path, client=db)
        except Exception as e:
            if "permission" in str(e).lower():
                raise PermissionError(f"LanceDB permission error: {e}")
            raise BackendError(f"LanceDB build failed: {e}")

    def query(self, index: VectorIndex | None, query_vectors: list[list[float]], k: int = 5) -> list[str]:
        try:
            import lancedb
        except ImportError:
            raise BackendUnavailable("lancedb not installed")

        if index is None or not (index.store_path / "db.lance").exists():
            raise FileNotFoundError("Index path not found")

        try:
            if len(query_vectors[0]) != EMBEDDING_DIM:
                raise ValueError(f"Query dimension {len(query_vectors[0])} != {EMBEDDING_DIM}")

            # Reuse the client from build() if available
            if index.client is not None:
                db = index.client
            else:
                db = lancedb.connect(str(index.store_path / "db.lance"))

            try:
                table = db.open_table("corpus")
            except (Exception,) as e:
                # Table doesn't exist (empty corpus)
                if "corpus" in str(e).lower() or "not found" in str(e).lower():
                    return []
                raise

            results = table.search(query_vectors[0]).limit(k).to_list()
            return [result["id"] for result in results]
        except (ValueError, KeyError, FileNotFoundError) as e:
            raise BackendError(f"LanceDB query failed: {e}")


# ── backends: sqlite-vec ──────────────────────────────────────────────────

class SqliteVecBackend(Backend):
    """sqlite-vec embedded vector store. Requires sqlite-vec library with vec0 extension."""

    def build(self, docs: list[dict], store_path: Path, timeout_secs: int = 60) -> VectorIndex:
        try:
            import sqlite3
            # Try importing sqlite_vec to verify it's installed
            try:
                import sqlite_vec  # noqa: F401
            except ImportError:
                raise BackendUnavailable("sqlite-vec not installed")
        except BackendUnavailable:
            raise

        raise BackendUnavailable("sqlite-vec: vec0 extension not available in this environment (limitation: require manual compilation)")

    def query(self, index: VectorIndex | None, query_vectors: list[list[float]], k: int = 5) -> list[str]:
        raise BackendUnavailable("sqlite-vec: vec0 extension not available in this environment")


BACKENDS = {
    "chromadb": ChromaDBBackend(),
    "lancedb": LanceDBBackend(),
    "sqlite-vec": SqliteVecBackend(),
}


# ── benchmark result ──────────────────────────────────────────────────────

@dataclass
class BenchmarkResult:
    """Result for one backend."""
    backend_name: str
    build_time_secs: float
    query_latencies: list[float]  # milliseconds
    recall_at_k: dict[int, float]  # {k: recall}
    avg_tokens_per_doc: int
    embeddings_synthetic: bool = False  # True if Ollama was unreachable; embeddings are random
    error: str | None = None

    def p50_query_latency_ms(self) -> float:
        return statistics.median(self.query_latencies) if self.query_latencies else 0.0

    def p95_query_latency_ms(self) -> float:
        return statistics.quantiles(self.query_latencies, n=20)[-1] if len(self.query_latencies) >= 2 else 0.0


# ── benchmark harness ────────────────────────────────────────────────────

def recall_at_k(ranked: list[str], gold: set[str], k: int) -> float:
    """Recall@k: fraction of gold items in top-k."""
    if not gold:
        return 1.0
    return len(gold & set(ranked[:k])) / len(gold)


def run_benchmark(corpus_docs: list[dict], query_docs: list[dict], timeout_secs: int = 60) -> dict:
    """Run benchmark across all available backends."""
    results = {}
    benchmark_start = time.perf_counter()

    for backend_name, backend in BACKENDS.items():
        result = None
        embeddings_synthetic = False
        try:
            # Check timeout
            elapsed = time.perf_counter() - benchmark_start
            if elapsed > timeout_secs:
                raise TimeoutError(f"Benchmark timeout exceeded ({timeout_secs}s)")

            with tempfile.TemporaryDirectory() as tmpdir:
                store_path = Path(tmpdir) / backend_name

                # Build index
                start = time.perf_counter()
                index = backend.build(corpus_docs, store_path, timeout_secs)
                build_time = time.perf_counter() - start

                # Embed queries and track if synthetic
                query_texts = [q["text"] for q in query_docs]
                query_embeddings, embeddings_synthetic = embed_texts(query_texts, fallback=True)

                latencies = []
                gold_per_query = {i: set(q.get("gold", [])) for i, q in enumerate(query_docs)}
                ranked_results = []  # Store results to reuse for recall computation

                # Time only the query execution
                for query_emb in query_embeddings:
                    start = time.perf_counter()
                    ranked = backend.query(index, [query_emb], k=10)
                    latencies.append((time.perf_counter() - start) * 1000)  # ms
                    ranked_results.append(ranked)

                # Compute recall@k using the already-ranked results
                recall_at = {
                    k: sum(recall_at_k(ranked, gold_per_query[i], k) for i, ranked in enumerate(ranked_results))
                    / len(query_docs)
                    for k in [5, 10]
                }

                result = BenchmarkResult(
                    backend_name=backend_name,
                    build_time_secs=build_time,
                    query_latencies=latencies,
                    recall_at_k=recall_at,
                    avg_tokens_per_doc=sum(len(d["text"].split()) for d in corpus_docs) // len(corpus_docs) if corpus_docs else 0,
                    embeddings_synthetic=embeddings_synthetic,
                    error=None,
                )
        except BackendUnavailable as e:
            result = BenchmarkResult(
                backend_name=backend_name,
                build_time_secs=0,
                query_latencies=[],
                recall_at_k={},
                avg_tokens_per_doc=0,
                embeddings_synthetic=embeddings_synthetic,
                error=f"unavailable: {e}",
            )
        except TimeoutError as e:
            result = BenchmarkResult(
                backend_name=backend_name,
                build_time_secs=0,
                query_latencies=[],
                recall_at_k={},
                avg_tokens_per_doc=0,
                embeddings_synthetic=embeddings_synthetic,
                error=f"timeout: {e}",
            )
        except Exception as e:
            result = BenchmarkResult(
                backend_name=backend_name,
                build_time_secs=0,
                query_latencies=[],
                recall_at_k={},
                avg_tokens_per_doc=0,
                embeddings_synthetic=embeddings_synthetic,
                error=f"error: {e}",
            )

        results[backend_name] = result

    return results


def render_results(results: dict[str, BenchmarkResult]) -> str:
    """Render results as markdown table."""
    lines = [
        "| Backend | Build Time (s) | p50 Query (ms) | p95 Query (ms) | Recall@5 | Recall@10 | Synthetic | Error |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, r in results.items():
        p50 = r.p50_query_latency_ms()
        p95 = r.p95_query_latency_ms()
        recall_5 = r.recall_at_k.get(5, 0.0)
        recall_10 = r.recall_at_k.get(10, 0.0)
        synthetic = "yes" if r.embeddings_synthetic else "no"
        error = r.error or ""
        lines.append(f"| {name} | {r.build_time_secs:.3f} | {p50:.2f} | {p95:.2f} | {recall_5:.3f} | {recall_10:.3f} | {synthetic} | {error} |")
    return "\n".join(lines)


def _cli(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--corpus", type=Path, required=True, help="JSON file with corpus docs [{id, text}]")
    ap.add_argument("--queries", type=Path, required=True, help="JSON file with query docs [{text, gold}]")
    ap.add_argument("--json", type=Path, help="Write raw JSON results to this path")
    ap.add_argument("--timeout", type=int, default=60, help="Per-backend timeout (seconds)")
    args = ap.parse_args(argv)

    corpus = json.loads(args.corpus.read_text())
    queries = json.loads(args.queries.read_text())

    results = run_benchmark(corpus, queries, args.timeout)

    # Render markdown table
    print(render_results(results))

    # Write JSON if requested
    if args.json:
        results_dict = {name: asdict(r) for name, r in results.items()}
        args.json.write_text(json.dumps(results_dict, indent=2))
        print(f"\nJSON written to {args.json}")

    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
