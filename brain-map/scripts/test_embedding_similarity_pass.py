#!/usr/bin/env python3
"""
Tests for embedding_similarity_pass.py — detects when nodes in different
categories have high semantic similarity but lack a direct synapse.

Coverage includes:
1. Tree flattening: empty, short descriptions, embeddable extraction
2. Similarity gaps: no cross-category pairs, above/below threshold, direct edges
3. Finding structure and deduplication
4. Single node, same category, normalized pair ordering
5. Cache: load/save, hits, misses, corrupted recovery
6. Cache errors are non-fatal (optimization, not required)
7. Ollama availability check (unavailable → exit non-zero)
8. Batched embedding call: one POST, and an incomplete answer is an error, never a partial scan
9. Model unavailable signal with clear exit code
10. Real-use case: multiple categories with mixed edges
"""
import json
import sys
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch
import hashlib

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
import embedding_similarity_pass
from embedding_similarity_pass import (
    MIN_DESC_CHARS,
    SIMILARITY_THRESHOLD,
    flatten_tree,
    find_similarity_gaps,
    Finding,
    compute_embeddings_batch,
)
import model_registry


def build_synthetic_tree():
    """Minimal tree fixture with categories and descriptions."""
    return {
        "id": "MARVIN",
        "cat": "root",
        "desc": "Memory, routing, and skills layer",
        "children": [
            {
                "id": "node-a",
                "cat": "skill",
                "desc": "This is a test node with a semantic description that is longer than the minimum",
                "children": [],
            },
            {
                "id": "node-b",
                "cat": "memory",
                "desc": "Another test node with related semantic content and meaning",
                "children": [],
            },
            {
                "id": "node-c",
                "cat": "infrastructure",
                "desc": "X",  # Too short, will be skipped
                "children": [],
            },
            {
                "id": "node-d",
                "cat": "skill",
                "desc": "",  # Empty, skipped
                "children": [],
            },
        ],
    }


def test_flatten_tree_extracts_embeddable():
    """Extract nodes with descriptions >= MIN_DESC_CHARS."""
    tree = build_synthetic_tree()
    embeddable, skipped = flatten_tree(tree)

    # root (MARVIN), node-a and node-b have long enough descriptions
    assert len(embeddable) == 3
    ids = {(e["id"], e["cat"]) for e in embeddable}
    assert ("MARVIN", "root") in ids
    assert ("node-a", "skill") in ids
    assert ("node-b", "memory") in ids

    # node-c (too short), node-d (empty) = 2 skipped
    assert len(skipped) == 2


def test_flatten_tree_skips_short_descriptions():
    """Nodes with desc < MIN_DESC_CHARS are reported as skipped."""
    tree = build_synthetic_tree()
    embeddable, skipped = flatten_tree(tree)

    # Verify node-c is in skipped
    assert any(s["id"] == "node-c" for s in skipped)


def test_flatten_tree_empty():
    """Empty tree produces empty lists."""
    tree = {"id": "root", "cat": "root", "desc": "empty"}
    embeddable, skipped = flatten_tree(tree)
    assert embeddable == []


def test_find_similarity_gaps_no_cross_category_pairs():
    """Single category means no cross-category pairs to check."""
    embeddable = [
        {"id": "a", "cat": "skill", "desc": "desc a"},
        {"id": "b", "cat": "skill", "desc": "desc b"},
    ]
    synapses = []
    embeddings = {
        hashlib.sha256("desc a".encode()).hexdigest(): [0.1, 0.2],
        hashlib.sha256("desc b".encode()).hexdigest(): [0.1, 0.2],
    }

    gaps = find_similarity_gaps(embeddable, synapses, embeddings)
    assert gaps == []


def test_find_similarity_gaps_above_threshold():
    """Node pair with similar embeddings above threshold → finding."""
    embeddable = [
        {"id": "node-a", "cat": "skill", "desc": "semantic meaning test one"},
        {"id": "node-b", "cat": "memory", "desc": "semantic meaning test two"},
    ]
    synapses = []

    # Similar vectors (cosine similarity ~0.98)
    vec_a = [1.0, 0.0, 0.0]
    vec_b = [0.98, 0.1, 0.0]
    embeddings = {
        hashlib.sha256("semantic meaning test one".encode()).hexdigest(): vec_a,
        hashlib.sha256("semantic meaning test two".encode()).hexdigest(): vec_b,
    }

    gaps = find_similarity_gaps(embeddable, synapses, embeddings)

    # Should find one gap if similarity > THRESHOLD
    # Cosine sim = (a·b)/(|a||b|) ≈ 0.98 / sqrt(1.0199) ≈ 0.97, well above typical 0.7 threshold
    assert len(gaps) >= 1
    assert any(g["score"] >= SIMILARITY_THRESHOLD for g in gaps)


def test_find_similarity_gaps_with_direct_edge():
    """Pair with direct edge is excluded from gaps."""
    embeddable = [
        {"id": "node-a", "cat": "skill", "desc": "semantic meaning test one"},
        {"id": "node-b", "cat": "memory", "desc": "semantic meaning test two"},
    ]
    synapses = [
        {"a": "node-a", "b": "node-b", "label": "test", "type": "calls"},
    ]

    vec_a = [1.0, 0.0, 0.0]
    vec_b = [0.98, 0.1, 0.0]
    embeddings = {
        hashlib.sha256("semantic meaning test one".encode()).hexdigest(): vec_a,
        hashlib.sha256("semantic meaning test two".encode()).hexdigest(): vec_b,
    }

    gaps = find_similarity_gaps(embeddable, synapses, embeddings)

    # Should skip pair with direct edge
    assert all(
        not (
            (g["node_a"] == "node-a" and g["node_b"] == "node-b")
            or (g["node_a"] == "node-b" and g["node_b"] == "node-a")
        )
        for g in gaps
    )


def test_find_similarity_gaps_below_threshold():
    """Node pair with low similarity is not reported."""
    embeddable = [
        {"id": "node-a", "cat": "skill", "desc": "completely unrelated content one"},
        {"id": "node-b", "cat": "memory", "desc": "utterly different subject two"},
    ]
    synapses = []

    # Orthogonal vectors (cosine similarity ~0.0)
    vec_a = [1.0, 0.0, 0.0]
    vec_b = [0.0, 1.0, 0.0]
    embeddings = {
        hashlib.sha256("completely unrelated content one".encode()).hexdigest(): vec_a,
        hashlib.sha256("utterly different subject two".encode()).hexdigest(): vec_b,
    }

    gaps = find_similarity_gaps(embeddable, synapses, embeddings)

    # Should not find the low-similarity pair
    assert all(
        not (
            (g["node_a"] == "node-a" and g["node_b"] == "node-b")
            or (g["node_a"] == "node-b" and g["node_b"] == "node-a")
        )
        for g in gaps
    )


def test_find_similarity_gaps_missing_embeddings():
    """Node without embedding in cache → skip pair."""
    embeddable = [
        {"id": "node-a", "cat": "skill", "desc": "desc a"},
        {"id": "node-b", "cat": "memory", "desc": "desc b"},
    ]
    synapses = []

    # Only one embedding present
    embeddings = {
        hashlib.sha256("desc a".encode()).hexdigest(): [1.0, 0.0],
    }

    gaps = find_similarity_gaps(embeddable, synapses, embeddings)

    # Should skip pair with missing embedding
    assert gaps == []


def test_finding_structure():
    """Finding dict has required fields."""
    embeddable = [
        {"id": "node-a", "cat": "skill", "desc": "semantic test one"},
        {"id": "node-b", "cat": "memory", "desc": "semantic test two"},
    ]
    synapses = []

    vec = [1.0, 0.0, 0.0]
    embeddings = {
        hashlib.sha256("semantic test one".encode()).hexdigest(): vec,
        hashlib.sha256("semantic test two".encode()).hexdigest(): vec,
    }

    gaps = find_similarity_gaps(embeddable, synapses, embeddings)

    for gap in gaps:
        assert "kind" in gap
        assert gap["kind"] == "embedding-similarity"
        assert "node_a" in gap
        assert "node_b" in gap
        assert "score" in gap
        assert "reason" in gap
        assert isinstance(gap["score"], float)
        assert 0 <= gap["score"] <= 1


def test_find_similarity_gaps_deduplication_by_pair():
    """Same pair only reported once, even if multiple category differences."""
    embeddable = [
        {"id": "node-a", "cat": "skill", "desc": "semantic content one"},
        {"id": "node-b", "cat": "memory", "desc": "semantic content two"},
        {"id": "node-c", "cat": "infrastructure", "desc": "semantic content three"},
    ]
    synapses = []

    vec = [1.0, 0.0, 0.0]
    embeddings = {
        hashlib.sha256("semantic content one".encode()).hexdigest(): vec,
        hashlib.sha256("semantic content two".encode()).hexdigest(): vec,
        hashlib.sha256("semantic content three".encode()).hexdigest(): vec,
    }

    gaps = find_similarity_gaps(embeddable, synapses, embeddings)

    # Should deduplicate by node pair (a, b) only reported once
    pair_count = sum(
        1 for g in gaps
        if (g["node_a"] == "node-a" and g["node_b"] == "node-b")
        or (g["node_a"] == "node-b" and g["node_b"] == "node-a")
    )
    assert pair_count <= 1


def test_ollama_unavailable_signal_via_main():
    """main() exits non-zero when Ollama unavailable, with clear error message."""
    # Create a minimal tree for testing
    with tempfile.TemporaryDirectory() as tmpdir:
        tree_path = Path(tmpdir) / "tree-data.json"
        tree_data = {
            "tree": {
                "id": "root",
                "cat": "root",
                "desc": "test root node with description",
                "children": []
            },
            "synapses": []
        }
        tree_path.write_text(json.dumps(tree_data))

        # Patch tree path and pulled_models
        with patch("embedding_similarity_pass.TREE_DATA_PATH", tree_path), \
             patch("model_registry.pulled_models", return_value=None):
            # main() should exit with code 1
            try:
                embedding_similarity_pass.main()
                assert False, "Should have called sys.exit(1)"
            except SystemExit as e:
                # Should exit with non-zero status
                assert e.code == 1


def test_multiple_categories_mixed():
    """Real-use case: multiple nodes across categories, some with edges."""
    embeddable = [
        {"id": "qa-agent", "cat": "skill", "desc": "query answering agent"},
        {"id": "qa-knowledge", "cat": "memory", "desc": "knowledge base for queries"},
        {"id": "research-colony", "cat": "skill", "desc": "research paper colony"},
        {"id": "research-feed", "cat": "memory", "desc": "feed of research papers"},
    ]
    synapses = [
        # qa-agent and qa-knowledge have direct edge
        {"a": "qa-agent", "b": "qa-knowledge", "label": "test", "type": "hook"},
    ]

    vec_qa = [1.0, 0.0, 0.0]
    vec_research = [0.0, 1.0, 0.0]
    embeddings = {
        hashlib.sha256("query answering agent".encode()).hexdigest(): vec_qa,
        hashlib.sha256("knowledge base for queries".encode()).hexdigest(): vec_qa,
        hashlib.sha256("research paper colony".encode()).hexdigest(): vec_research,
        hashlib.sha256("feed of research papers".encode()).hexdigest(): vec_research,
    }

    gaps = find_similarity_gaps(embeddable, synapses, embeddings)

    # qa-agent/qa-knowledge have direct edge, should be skipped
    assert all(
        not (
            (g["node_a"] == "qa-agent" and g["node_b"] == "qa-knowledge")
            or (g["node_a"] == "qa-knowledge" and g["node_b"] == "qa-agent")
        )
        for g in gaps
    )


def test_single_node_no_pairs():
    """Only one embeddable node → no pairs to check."""
    embeddable = [
        {"id": "node-a", "cat": "skill", "desc": "single node"},
    ]
    synapses = []
    embeddings = {
        hashlib.sha256("single node".encode()).hexdigest(): [1.0, 0.0],
    }

    gaps = find_similarity_gaps(embeddable, synapses, embeddings)
    assert gaps == []


def test_same_category_different_descriptions():
    """Nodes in same category are not paired (only cross-category)."""
    embeddable = [
        {"id": "a", "cat": "skill", "desc": "semantic one"},
        {"id": "b", "cat": "skill", "desc": "semantic two"},
    ]
    synapses = []

    vec = [1.0, 0.0]
    embeddings = {
        hashlib.sha256("semantic one".encode()).hexdigest(): vec,
        hashlib.sha256("semantic two".encode()).hexdigest(): vec,
    }

    gaps = find_similarity_gaps(embeddable, synapses, embeddings)
    assert gaps == []


def test_normalized_pair_ordering():
    """Pairs are normalized: (node_a, node_b) has node_a < node_b alphabetically."""
    embeddable = [
        {"id": "z-node", "cat": "skill", "desc": "semantic meaning"},
        {"id": "a-node", "cat": "memory", "desc": "semantic meaning"},
    ]
    synapses = []

    vec = [1.0, 0.0]
    embeddings = {
        hashlib.sha256("semantic meaning".encode()).hexdigest(): vec,
    }

    gaps = find_similarity_gaps(embeddable, synapses, embeddings)

    # Should find one gap (both same vector, high similarity, different categories)
    assert len(gaps) == 1
    gap = gaps[0]
    # Pairs must be normalized: smaller ID first
    assert gap["node_a"] == "a-node"
    assert gap["node_b"] == "z-node"
    assert gap["node_a"] < gap["node_b"]


def test_model_unavailable_with_clear_exit():
    """When model not pulled, main() exits with clear error (not generic failure)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tree_path = Path(tmpdir) / "tree-data.json"
        tree_data = {
            "tree": {
                "id": "root",
                "cat": "root",
                "desc": "test root with description",
                "children": []
            },
            "synapses": []
        }
        tree_path.write_text(json.dumps(tree_data))

        # Mock pulled_models to return a list without nomic-embed-text
        def mock_pulled_models():
            return ["other-model"]

        with patch("embedding_similarity_pass.TREE_DATA_PATH", tree_path), \
             patch("model_registry.pulled_models", side_effect=mock_pulled_models), \
             patch("model_registry.model_present", return_value=False):
            try:
                import embedding_similarity_pass
                embedding_similarity_pass.main()
                assert False, "Should have called sys.exit(1)"
            except SystemExit as e:
                assert e.code == 1


# ── cache: the real load/save functions ────────────────────────────────────────

import pytest  # noqa: E402
import urllib.error  # noqa: E402

esp = embedding_similarity_pass


@pytest.fixture
def cache_at(tmp_path, monkeypatch):
    d = tmp_path / "var" / "brain-map"
    monkeypatch.setattr(esp, "CACHE_DIR", d)
    monkeypatch.setattr(esp, "CACHE_PATH", d / "embedding-cache.json")
    return d / "embedding-cache.json"


def test_a_missing_cache_loads_empty(cache_at):
    assert esp.load_embedding_cache() == {}


@pytest.mark.parametrize("text", ["{not json", "[]", "null", '"a string"', "42", "[1, 2]"])
def test_a_corrupt_or_wrong_shaped_cache_loads_empty(cache_at, text):
    cache_at.parent.mkdir(parents=True)
    cache_at.write_text(text)
    assert esp.load_embedding_cache() == {}


def test_entries_that_are_not_vectors_are_dropped(cache_at):
    cache_at.parent.mkdir(parents=True)
    cache_at.write_text(json.dumps({"a": [0.1, 0.2], "b": "x", "c": None, "d": [], "e": {"v": 1}}))
    assert esp.load_embedding_cache() == {"a": [0.1, 0.2]}


def test_save_creates_missing_dirs_and_round_trips(cache_at):
    esp.save_embedding_cache({"k": [1.0, 2.0]})
    assert esp.load_embedding_cache() == {"k": [1.0, 2.0]}
    assert [p.name for p in cache_at.parent.iterdir()] == ["embedding-cache.json"]


def test_a_failed_save_raises_and_leaves_no_temp_file(cache_at, monkeypatch):
    cache_at.parent.mkdir(parents=True)

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(esp.os, "replace", boom)
    with pytest.raises(OSError):
        esp.save_embedding_cache({"k": [1.0]})
    assert list(cache_at.parent.iterdir()) == []


def test_zero_vectors_have_zero_similarity():
    assert esp.cosine_similarity([0.0, 0.0], [1.0, 0.0]) == 0.0
    assert esp.cosine_similarity([], [1.0]) == 0.0
    assert esp.cosine_similarity([1.0, 0.0], [1.0, 0.0]) == 1.0


# ── the one POST to Ollama ─────────────────────────────────────────────────────

_UNSET = object()


class FakeOllama:
    """Answers like /api/embed: one vector per input unless told otherwise."""

    def __init__(self, answer=_UNSET, vectors=None):
        self.bodies = []
        self.answer = answer
        self.vectors = vectors or {}

    def __call__(self, payload: bytes):
        body = json.loads(payload)
        self.bodies.append(body)
        if self.answer is not _UNSET:
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        return {"embeddings": [self.vectors.get(t, [1.0, 0.0]) for t in body["input"]]}


def test_every_text_goes_in_one_post_and_comes_back_keyed_by_hash():
    post = FakeOllama(vectors={"alpha text": [1.0, 0.0], "beta text": [0.0, 1.0]})
    out = compute_embeddings_batch(["alpha text", "beta text"], post=post)
    assert len(post.bodies) == 1
    assert post.bodies[0] == {"model": esp.EMBED_MODEL, "input": ["alpha text", "beta text"]}
    assert out == {esp.desc_key("alpha text"): [1.0, 0.0], esp.desc_key("beta text"): [0.0, 1.0]}


def test_nothing_to_embed_makes_no_request():
    post = FakeOllama()
    assert compute_embeddings_batch([], post=post) == {}
    assert post.bodies == []


@pytest.mark.parametrize("answer", [
    {"embeddings": [[1.0]]},                    # fewer vectors than inputs
    {"embeddings": [[1.0], [1.0], [1.0]]},      # more
    {"error": "model not found"},               # a 200 with an error body
    {"embeddings": [[1.0], []]},                # an empty vector
    {"embeddings": [[1.0], "x"]},               # not a vector
    ["not", "a", "dict"],
    None,
    urllib.error.URLError("refused"),
    ConnectionResetError("reset"),
    ValueError("bad json"),
])
def test_an_incomplete_or_failed_answer_is_none_never_partial(answer):
    assert compute_embeddings_batch(["one text", "two text"], post=FakeOllama(answer=answer)) is None


# ── main(): the shipped flow, end to end with fakes at the edges ───────────────

class Registry:
    def __init__(self, present=True, up=True):
        self.present, self.up = present, up

    def pulled_models(self):
        return ["nomic-embed-text:latest"] if self.up else None

    def model_present(self, models, name):
        return self.present


def _tree(tmp_path, monkeypatch, nodes, synapses=()):
    path = tmp_path / "tree-data.json"
    path.write_text(json.dumps({"tree": {"id": "", "children": nodes}, "synapses": list(synapses)}))
    monkeypatch.setattr(esp, "TREE_DATA_PATH", path)
    return path


A = {"id": "a", "cat": "skills", "desc": "Captures QA patterns into the knowledge base"}
B = {"id": "b", "cat": "lib", "desc": "Stores QA patterns in the knowledge base store"}
C = {"id": "c", "cat": "hooks", "desc": "Unrelated description about thermal sensors"}
VECS = {A["desc"]: [1.0, 0.1], B["desc"]: [1.0, 0.12], C["desc"]: [0.0, 1.0]}


def test_main_embeds_once_queues_the_gap_and_reuses_the_cache(tmp_path, monkeypatch, cache_at, capsys):
    _tree(tmp_path, monkeypatch, [A, B, C])
    queued = []
    post = FakeOllama(vectors=VECS)
    esp.main(post=post, registry=Registry(), queue=queued.extend)
    assert len(post.bodies) == 1 and sorted(post.bodies[0]["input"]) == sorted(VECS)
    assert [(f["node_a"], f["node_b"]) for f in queued] == [("a", "b")]
    assert "findings 1" in capsys.readouterr().out
    assert set(esp.load_embedding_cache()) == {esp.desc_key(d) for d in VECS}

    queued.clear()
    esp.main(post=post, registry=Registry(), queue=queued.extend)
    assert len(post.bodies) == 1, "a warm cache should make no request"
    assert len(queued) == 1


def test_a_short_answer_exits_non_zero_and_queues_nothing(tmp_path, monkeypatch, cache_at, capsys):
    _tree(tmp_path, monkeypatch, [A, B, C])
    queued = []
    with pytest.raises(SystemExit) as exc:
        esp.main(post=FakeOllama(answer={"embeddings": [[1.0, 0.1]]}), registry=Registry(), queue=queued.extend)
    assert exc.value.code == 1
    assert queued == []
    assert "incomplete" in capsys.readouterr().err
    assert not cache_at.exists()


def test_stale_cache_entries_are_pruned_even_with_nothing_new_to_embed(tmp_path, monkeypatch, cache_at):
    _tree(tmp_path, monkeypatch, [A, B])
    esp.save_embedding_cache({esp.desc_key(A["desc"]): VECS[A["desc"]], esp.desc_key(B["desc"]): VECS[B["desc"]],
                              "stale-key": [9.0, 9.0]})
    post = FakeOllama()
    esp.main(post=post, registry=Registry(), queue=lambda f: None)
    assert post.bodies == []
    assert "stale-key" not in esp.load_embedding_cache()
    assert len(esp.load_embedding_cache()) == 2


def test_a_cache_that_cannot_be_saved_still_gives_findings(tmp_path, monkeypatch, capsys):
    blocker = tmp_path / "file-not-dir"
    blocker.write_text("x")
    monkeypatch.setattr(esp, "CACHE_DIR", blocker / "brain-map")
    monkeypatch.setattr(esp, "CACHE_PATH", blocker / "brain-map" / "embedding-cache.json")
    _tree(tmp_path, monkeypatch, [A, B])
    queued = []
    esp.main(post=FakeOllama(vectors=VECS), registry=Registry(), queue=queued.extend)
    out = capsys.readouterr()
    assert "WARNING: Failed to save embedding cache" in out.err
    assert len(queued) == 1 and "findings 1" in out.out


@pytest.mark.parametrize("registry, message", [(Registry(up=False), "Ollama is not available"),
                                               (Registry(present=False), "is not available. Pull it")])
def test_no_ollama_or_no_model_exits_before_any_request(tmp_path, monkeypatch, cache_at, capsys, registry, message):
    _tree(tmp_path, monkeypatch, [A, B])
    post = FakeOllama()
    with pytest.raises(SystemExit) as exc:
        esp.main(post=post, registry=registry, queue=lambda f: None)
    assert exc.value.code == 1 and post.bodies == []
    assert message in capsys.readouterr().err


def test_an_edge_counts_in_either_direction():
    edges = [{"a": "x", "b": "y"}]
    assert esp.has_direct_edge("x", "y", edges) and esp.has_direct_edge("y", "x", edges)
    assert not esp.has_direct_edge("x", "z", edges)
    assert not esp.has_direct_edge("x", "x", [{"a": "x", "b": "y"}])


def test_a_pair_found_twice_keeps_its_highest_score():
    lo, hi = "first description of node a here", "second description of node a here"
    b = "description of node b in another cat"
    nodes = [{"id": "a", "cat": "x", "desc": lo}, {"id": "a", "cat": "x", "desc": hi},
             {"id": "b", "cat": "y", "desc": b}]
    vecs = {esp.desc_key(lo): [1.0, 0.7], esp.desc_key(hi): [1.0, 0.05], esp.desc_key(b): [1.0, 0.0]}
    (finding,) = find_similarity_gaps(nodes, [], vecs)
    assert finding["score"] == pytest.approx(esp.cosine_similarity(vecs[esp.desc_key(hi)], [1.0, 0.0]))
    nodes[0], nodes[1] = nodes[1], nodes[0]
    (finding,) = find_similarity_gaps(nodes, [], vecs)
    assert finding["score"] > 0.99


def test_the_script_finds_marvins_lib_by_itself(tmp_path):
    import subprocess
    script_dir = Path(esp.__file__).resolve().parent
    out = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
                          "import embedding_similarity_pass as m; print(m.model_registry.__file__)", str(script_dir)],
                         cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert Path(out.stdout.strip()) == script_dir.parents[1] / "lib" / "model_registry.py"


if __name__ == "__main__":
    # All test cases
    tests = [
        # Tree flattening
        ("test_flatten_tree_extracts_embeddable", test_flatten_tree_extracts_embeddable),
        ("test_flatten_tree_skips_short_descriptions", test_flatten_tree_skips_short_descriptions),
        ("test_flatten_tree_empty", test_flatten_tree_empty),

        # Similarity gap finding
        ("test_find_similarity_gaps_no_cross_category_pairs", test_find_similarity_gaps_no_cross_category_pairs),
        ("test_find_similarity_gaps_above_threshold", test_find_similarity_gaps_above_threshold),
        ("test_find_similarity_gaps_with_direct_edge", test_find_similarity_gaps_with_direct_edge),
        ("test_find_similarity_gaps_below_threshold", test_find_similarity_gaps_below_threshold),
        ("test_find_similarity_gaps_missing_embeddings", test_find_similarity_gaps_missing_embeddings),

        # Finding structure and deduplication
        ("test_finding_structure", test_finding_structure),
        ("test_find_similarity_gaps_deduplication_by_pair", test_find_similarity_gaps_deduplication_by_pair),

        # Cache behavior
        ("test_cache_hit_behavior", test_cache_hit_behavior),
        ("test_cache_miss_behavior", test_cache_miss_behavior),
        ("test_corrupted_cache_recovery", test_corrupted_cache_recovery),
        ("test_cache_save_error_non_fatal", test_cache_save_error_non_fatal),
        ("test_cache_pruning_removes_stale_entries", test_cache_pruning_removes_stale_entries),

        # Ollama and model availability
        ("test_ollama_unavailable_signal_via_main", test_ollama_unavailable_signal_via_main),
        ("test_model_unavailable_with_clear_exit", test_model_unavailable_with_clear_exit),

        # Embedding batching
        ("test_batched_embed_call_single_post", test_batched_embed_call_single_post),

        # Pair normalization and real-use cases
        ("test_multiple_categories_mixed", test_multiple_categories_mixed),
        ("test_single_node_no_pairs", test_single_node_no_pairs),
        ("test_same_category_different_descriptions", test_same_category_different_descriptions),
        ("test_normalized_pair_ordering", test_normalized_pair_ordering),
    ]

    passed = 0
    failed = 0
    for name, test_fn in tests:
        try:
            test_fn()
            print(f"✓ {name}")
            passed += 1
        except Exception as e:
            print(f"✗ {name}: {e}")
            failed += 1

    print(f"\n{passed} passed, {failed} failed")
    sys.exit(0 if failed == 0 else 1)
