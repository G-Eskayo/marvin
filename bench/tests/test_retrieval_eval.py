"""Tests for retrieval_eval.py (marvin#705): which retriever finds the known answer to a MARVIN question.
Fixture repos in tmp_path; graphify and memory_graph are faked at the subprocess boundary.
    ~/.agents/venv/bin/python -m pytest bench/tests/test_retrieval_eval.py -v
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCH))

import retrieval_eval as re_  # noqa: E402


# ── scoring ───────────────────────────────────────────────────────────────

def test_scores_for_a_single_gold_answer():
    s = re_.score(["a.py", "b.py", "gold.py", "c.py"], {"gold.py"})
    assert s == {"hit@1": 0, "hit@5": 1, "recall@5": 1.0, "mrr": pytest.approx(1 / 3)}


def test_recall_counts_each_gold_file_once_and_duplicates_do_not_inflate():
    # raw g2 is 6th; after de-duplication (x, g1, y, z, g2) it is 5th, so a repeated hit can't push gold out of the top 5
    s = re_.score(["x", "g1", "g1", "y", "z", "g2"], {"g1", "g2"})
    assert s["recall@5"] == 1.0
    assert s["hit@1"] == 0 and s["mrr"] == pytest.approx(0.5)
    assert re_.score(["g1", "g1", "g1"], {"g1", "g2"})["recall@5"] == 0.5


def test_nothing_found_scores_zero():
    assert re_.score([], {"gold"}) == {"hit@1": 0, "hit@5": 0, "recall@5": 0.0, "mrr": 0.0}


def test_rrf_rewards_agreement():
    fused = re_.rrf([["a", "b", "c"], ["b", "d"]])
    assert fused[0] == "b" and set(fused) == {"a", "b", "c", "d"}


# ── retrievers ────────────────────────────────────────────────────────────

def make_repo(tmp_path) -> Path:
    r = tmp_path / "repo"
    (r / "lib").mkdir(parents=True)
    (r / "lib" / "locks.py").write_text("def check_dispatch_lock(path):\n    # stale lock after an hour\n    return age > 3600\n")
    (r / "lib" / "dispatch.py").write_text("def dispatch(cmd):\n    return run(cmd)\n")
    (r / "README.md").write_text("MARVIN dispatches tickets.\n")
    (r / "graphify-out").mkdir()
    (r / "graphify-out" / "GRAPH_REPORT.md").write_text("dispatch lock stale stale stale\n")
    subprocess.run(["git", "init", "-q"], cwd=r, check=True)
    subprocess.run(["git", "add", "-A"], cwd=r, check=True)
    return r


def test_keywords_drop_question_words():
    assert re_.keywords("Where is the dispatch lock checked for staleness?") == ["dispatch", "lock", "checked", "staleness"]


@pytest.mark.requires_tool("rg")
def test_rg_ranks_the_file_matching_most_distinct_keywords(tmp_path):
    r = make_repo(tmp_path)
    got = re_.rg_retrieve("where is the dispatch lock checked for being stale", r)
    assert got.ranked[0] == "lib/locks.py"
    assert "graphify-out/GRAPH_REPORT.md" not in got.ranked  # the graph's own output is never an answer
    assert got.tokens > 0


GRAPHIFY_OUT = """Graph: graphify-out/graph.json (11209 nodes) | Traversal: BFS depth=2 | 9 nodes found
NODE dispatch() [src=lib/dispatch.py loc=L200 community=x]
NODE timedelta [src= loc= community=timedelta]
NODE dispatch.py [src=lib/dispatch.py loc=L1 community=x]
NODE check_dispatch_lock() [src=lib/locks.py loc=L1 community=y]
EDGE a --calls [EXTRACTED]--> b at=lib/other.py:L3
"""


def test_graphify_output_is_parsed_into_files_in_order_of_first_mention():
    assert re_.parse_graphify(GRAPHIFY_OUT) == ["lib/dispatch.py", "lib/locks.py"]


def test_graphify_retriever_counts_its_output_as_tokens(tmp_path, monkeypatch):
    monkeypatch.setattr(re_, "_run", lambda cmd, cwd: GRAPHIFY_OUT)
    got = re_.graphify_retrieve("q", tmp_path)
    assert got.ranked == ["lib/dispatch.py", "lib/locks.py"] and got.tokens == len(GRAPHIFY_OUT) // 4


def test_a_retriever_that_fails_is_a_miss_not_a_crash(tmp_path, monkeypatch):
    def boom(cmd, cwd):
        raise subprocess.CalledProcessError(1, cmd, "graph missing")
    monkeypatch.setattr(re_, "_run", boom)
    got = re_.graphify_retrieve("q", tmp_path)
    assert got.ranked == [] and got.error and "graph missing" in got.error


MEMORY_OUT = "1.00  feedback-tests-first  — write the failing test first\n0.40  project-demo  — a demo [replaced by x]\n"


def test_memory_graph_output_is_parsed(tmp_path, monkeypatch):
    monkeypatch.setattr(re_, "_run", lambda cmd, cwd: MEMORY_OUT)
    assert re_.memory_retrieve("tests", tmp_path).ranked == ["memory:feedback-tests-first", "memory:project-demo"]


def test_embed_retriever_handles_empty_corpus(tmp_path, monkeypatch):
    # Mock chromadb to simulate empty collection
    class FakeCollection:
        def count(self):
            return 0
        def add(self, **kwargs):
            pass
        def query(self, **kwargs):
            return {"ids": [[]], "documents": [[]]}

    class FakeClient:
        def __init__(self, path=None):
            self.path = path
        def delete_collection(self, name):
            pass
        def create_collection(self, name, embedding_function=None):
            return FakeCollection()

    class FakeOllamaEmbedding:
        def __init__(self, url, model_name):
            pass

    # Mock the chromadb module
    class MockChromadb:
        PersistentClient = FakeClient
        class utils:
            class embedding_functions:
                OllamaEmbeddingFunction = FakeOllamaEmbedding

    # Patch import to return mock
    import sys
    monkeypatch.setitem(sys.modules, 'chromadb', MockChromadb)
    monkeypatch.setitem(sys.modules, 'chromadb.utils', MockChromadb.utils)
    monkeypatch.setitem(sys.modules, 'chromadb.utils.embedding_functions', MockChromadb.utils.embedding_functions)

    # Clear the cache to allow re-import
    if 're_' in sys.modules:
        monkeypatch.setattr(re_, "_embed_collection_cache", {})

    # Empty corpus should return empty ranked list, not crash
    got = re_.embed_retrieve("test query", tmp_path, embed_model="test:model")
    assert got.ranked == [] and got.error is None


def test_embed_retriever_integration_uses_unique_collections(tmp_path, monkeypatch):
    # Verify that different embed models get different collection names
    class FakeCollection:
        def __init__(self, name):
            self.name = name
        def count(self):
            return 1
        def add(self, **kwargs):
            pass
        def query(self, **kwargs):
            return {"ids": [["file1.py"]], "documents": [["some code"]]}

    created_collections = []

    class FakeClient:
        def __init__(self, path=None):
            self.path = path
        def delete_collection(self, name):
            pass
        def create_collection(self, name, embedding_function=None):
            created_collections.append(name)
            return FakeCollection(name)

    class FakeOllamaEmbedding:
        def __init__(self, url, model_name):
            pass

    # Mock the chromadb module
    class MockChromadb:
        PersistentClient = FakeClient
        class utils:
            class embedding_functions:
                OllamaEmbeddingFunction = FakeOllamaEmbedding

    import sys
    monkeypatch.setitem(sys.modules, 'chromadb', MockChromadb)
    monkeypatch.setitem(sys.modules, 'chromadb.utils', MockChromadb.utils)
    monkeypatch.setitem(sys.modules, 'chromadb.utils.embedding_functions', MockChromadb.utils.embedding_functions)

    # Clear cache
    monkeypatch.setattr(re_, "_embed_collection_cache", {})

    # Create a small test file
    (tmp_path / "test.py").write_text("def hello():\n    pass")

    # Query with two different models
    got1 = re_.embed_retrieve("test", tmp_path, embed_model="nomic-embed-text", cache_path=str(tmp_path / "cache1"))
    got2 = re_.embed_retrieve("test", tmp_path, embed_model="qwen3-embedding-0.6b", cache_path=str(tmp_path / "cache2"))

    # Verify they use different collection names
    assert len(created_collections) == 2
    assert "nomic-embed-text" in created_collections[0]
    assert "qwen3-embedding-0.6b" in created_collections[1] or "qwen3" in created_collections[1]


def test_embed_retriever_builds_index_once_not_per_query(tmp_path, monkeypatch):
    # Defect 1: embed_retrieve was rebuilding collection on every query
    # Fix: Cache collections by (cache_path, collection_name)

    class FakeCollection:
        def __init__(self, name):
            self.name = name
            self.indexed_docs = 0

        def count(self):
            return self.indexed_docs if self.indexed_docs > 0 else 1

        def add(self, **kwargs):
            self.indexed_docs = len(kwargs.get("ids", []))

        def query(self, **kwargs):
            return {"ids": [["file1.py"]], "documents": [["indexed content"]]}

    index_builds = []

    class FakeClient:
        def __init__(self, path=None):
            self.path = path
        def delete_collection(self, name):
            pass
        def create_collection(self, name, embedding_function=None):
            index_builds.append(name)
            return FakeCollection(name)

    class FakeOllamaEmbedding:
        def __init__(self, url, model_name):
            pass

    class MockChromadb:
        PersistentClient = FakeClient
        class utils:
            class embedding_functions:
                OllamaEmbeddingFunction = FakeOllamaEmbedding

    import sys
    monkeypatch.setitem(sys.modules, 'chromadb', MockChromadb)
    monkeypatch.setitem(sys.modules, 'chromadb.utils', MockChromadb.utils)
    monkeypatch.setitem(sys.modules, 'chromadb.utils.embedding_functions', MockChromadb.utils.embedding_functions)
    monkeypatch.setattr(re_, "_embed_collection_cache", {})

    # Create test file
    (tmp_path / "test.py").write_text("def hello():\n    pass")

    cache_path = str(tmp_path / "cache")
    model = "nomic-embed-text"

    # Query twice with same cache and model
    got1 = re_.embed_retrieve("first query", tmp_path, embed_model=model, cache_path=cache_path)
    got2 = re_.embed_retrieve("second query", tmp_path, embed_model=model, cache_path=cache_path)

    # Should only build index once, not twice
    assert len(index_builds) == 1, f"Built index {len(index_builds)} times, expected 1"


def test_embed_retriever_uses_temp_cache_by_default(tmp_path, monkeypatch):
    # Defect 2: Default cache_path was ~/.claude/chroma (live store), never cleaned
    # Fix: Use temp dir by default

    class FakeCollection:
        def count(self):
            return 0
        def add(self, **kwargs):
            pass
        def query(self, **kwargs):
            return {"ids": [[]], "documents": [[]]}

    actual_cache_paths = []

    class FakeClient:
        def __init__(self, path=None):
            if path is not None:
                actual_cache_paths.append(path)
        def delete_collection(self, name):
            pass
        def create_collection(self, name, embedding_function=None):
            return FakeCollection()

    class FakeOllamaEmbedding:
        def __init__(self, url, model_name):
            pass

    class MockChromadb:
        PersistentClient = FakeClient
        class utils:
            class embedding_functions:
                OllamaEmbeddingFunction = FakeOllamaEmbedding

    import sys
    monkeypatch.setitem(sys.modules, 'chromadb', MockChromadb)
    monkeypatch.setitem(sys.modules, 'chromadb.utils', MockChromadb.utils)
    monkeypatch.setitem(sys.modules, 'chromadb.utils.embedding_functions', MockChromadb.utils.embedding_functions)
    monkeypatch.setattr(re_, "_embed_collection_cache", {})

    # Call without specifying cache_path
    got = re_.embed_retrieve("test", tmp_path, embed_model="nomic-embed-text")

    # Should use temp dir, not ~/.claude/chroma
    assert len(actual_cache_paths) > 0
    cache_used = actual_cache_paths[0]
    # On macOS, temp is /var/folders/*/T; on Linux, /tmp or similar
    import tempfile
    temp_root = tempfile.gettempdir()
    assert cache_used.startswith(temp_root), f"Expected temp path under {temp_root}, got {cache_used}"
    assert ".claude/chroma" not in cache_used


def test_embed_retriever_counts_retrieved_text_tokens_not_question(tmp_path, monkeypatch):
    # Defect 5: Token count was len(question)//4, not retrieved text
    # Fix: Count tokens from retrieved text instead

    class FakeCollection:
        def count(self):
            return 1
        def add(self, **kwargs):
            pass
        def query(self, **kwargs):
            # Return a lot of text to verify token counting
            big_text = "a" * 4000  # 1000 tokens
            return {"ids": [["file1.py"]], "documents": [[big_text]]}

    class FakeClient:
        def __init__(self, path=None):
            self.path = path
        def delete_collection(self, name):
            pass
        def create_collection(self, name, embedding_function=None):
            return FakeCollection()

    class FakeOllamaEmbedding:
        def __init__(self, url, model_name):
            pass

    class MockChromadb:
        PersistentClient = FakeClient
        class utils:
            class embedding_functions:
                OllamaEmbeddingFunction = FakeOllamaEmbedding

    import sys
    monkeypatch.setitem(sys.modules, 'chromadb', MockChromadb)
    monkeypatch.setitem(sys.modules, 'chromadb.utils', MockChromadb.utils)
    monkeypatch.setitem(sys.modules, 'chromadb.utils.embedding_functions', MockChromadb.utils.embedding_functions)
    monkeypatch.setattr(re_, "_embed_collection_cache", {})

    (tmp_path / "test.py").write_text("code")

    # Question is short, but retrieved text is long
    short_question = "q"  # 1 token (len=1, 1//4=0)
    got = re_.embed_retrieve(short_question, tmp_path)

    # Token count should come from retrieved text (~1000), not question (0)
    assert got.tokens > 100, f"Expected many tokens from retrieved text, got {got.tokens}"


def test_embed_retriever_handles_connection_errors(tmp_path, monkeypatch):
    # Defect 6: Only ImportError/RuntimeError/ValueError caught, not connection errors
    # Fix: Catch ConnectionError, urllib.error.URLError, OSError

    class FakeOllamaEmbedding:
        def __init__(self, url, model_name):
            raise ConnectionError("Ollama not running")

    class FakeClient:
        def __init__(self, path=None):
            self.path = path
        def delete_collection(self, name):
            pass
        def create_collection(self, name, embedding_function=None):
            raise ConnectionError("Can't connect to Ollama")

    class MockChromadb:
        PersistentClient = FakeClient
        class utils:
            class embedding_functions:
                OllamaEmbeddingFunction = FakeOllamaEmbedding

    import sys
    monkeypatch.setitem(sys.modules, 'chromadb', MockChromadb)
    monkeypatch.setitem(sys.modules, 'chromadb.utils', MockChromadb.utils)
    monkeypatch.setitem(sys.modules, 'chromadb.utils.embedding_functions', MockChromadb.utils.embedding_functions)
    monkeypatch.setattr(re_, "_embed_collection_cache", {})

    # Should not crash, should return error
    got = re_.embed_retrieve("test", tmp_path, embed_model="test:model")
    assert got.error is not None, "Should capture connection error"
    assert got.ranked == []


def test_cli_passes_embed_model_and_cache_to_run(tmp_path, monkeypatch):
    # Defect 4: --embed-model and --embed-cache parsed but not passed to run()
    # Fix: Pass them through to embed_retrieve calls

    questions_file = tmp_path / "q.json"
    questions_file.write_text(json.dumps([
        {"id": "q1", "kind": "code", "q": "test", "gold": ["file.py"]}
    ]))

    received_args = {}

    def fake_run(questions, repo, memory_dir, embed_model=None, embed_cache=None):
        received_args["embed_model"] = embed_model
        received_args["embed_cache"] = embed_cache
        return {"rows": [], "summary": {}}

    monkeypatch.setattr(re_, "run", fake_run)
    monkeypatch.setattr(re_, "render", lambda x: "")

    # Call CLI with embed args
    argv = [
        "--questions", str(questions_file),
        "--repo", str(tmp_path),
        "--embed-model", "nomic-embed-text",
        "--embed-cache", str(tmp_path / "cache"),
    ]
    re_._cli(argv)

    # Verify args were passed through
    assert received_args["embed_model"] == "nomic-embed-text"
    # embed_cache might be a Path object or string, so compare as strings
    assert str(received_args["embed_cache"]) == str(tmp_path / "cache")


# ── a whole run ───────────────────────────────────────────────────────────

def test_run_scores_every_question_with_every_applicable_retriever(tmp_path, monkeypatch):
    questions = [
        {"id": "q1", "kind": "code", "q": "where is the dispatch lock checked", "gold": ["lib/locks.py"]},
        {"id": "q2", "kind": "memory", "q": "tests first?", "gold": ["memory:feedback-tests-first"]},
    ]
    fake = {
        "rg": lambda q, root: re_.Retrieved(["lib/locks.py"], 10),
        "graphify": lambda q, root: re_.Retrieved(["lib/dispatch.py", "lib/locks.py"], 500),
        "memory": lambda q, root: re_.Retrieved(["memory:feedback-tests-first"], 20),
    }
    monkeypatch.setattr(re_, "RETRIEVERS", fake)
    out = re_.run(questions, repo=tmp_path, memory_dir=tmp_path)
    by = {(r["id"], r["retriever"]): r for r in out["rows"]}
    assert by[("q1", "rg")]["hit@1"] == 1 and by[("q1", "graphify")]["hit@1"] == 0
    assert ("q1", "memory") not in by           # memory search only answers memory questions
    assert by[("q1", "hybrid")]["hit@5"] == 1   # fusion of rg + graphify
    assert ("q2", "rg") in by and by[("q2", "memory")]["hit@1"] == 1
    summary = out["summary"]
    assert summary["rg"]["questions"] == 2 and summary["memory"]["questions"] == 1
    assert summary["graphify"]["mean_tokens"] == 500


def test_question_file_is_validated(tmp_path):
    bad = tmp_path / "q.json"
    bad.write_text(json.dumps([{"id": "q1", "q": "x", "gold": []}]))
    with pytest.raises(ValueError, match="q1"):
        re_.load_questions(bad)


@pytest.mark.requires_tool("rg")
def test_rg_searches_the_folder_even_when_stdin_is_an_open_pipe(tmp_path):
    # 2026-10-26 real run: every rg call timed out. With no path argument and a non-tty stdin, rg searches stdin and
    # waits forever. pytest closes stdin, so only a child process with an open pipe reproduces it.
    r = make_repo(tmp_path)
    code = ("import sys; sys.path.insert(0, %r); import retrieval_eval as m; "
            "print(m.rg_retrieve('dispatch lock stale', __import__('pathlib').Path(%r)).ranked[0])") % (str(BENCH), str(r))
    p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        out = p.stdout.readline()  # stdin stays open: the child must not wait on it
    finally:
        p.kill()
    assert out.strip() == "lib/locks.py"
