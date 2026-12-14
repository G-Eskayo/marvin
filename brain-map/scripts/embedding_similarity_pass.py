#!/usr/bin/env python3
"""
embedding_similarity_pass.py — detect semantic gaps in the brain-map.

Finds pairs of nodes in different categories with high semantic similarity
(via nomic-embed-text) but no direct synapse between them. These are
opportunities for explicit connections or hidden coupling.

Algorithm:
  1. Flatten tree into (id, cat, desc) tuples
  2. Filter to embeddable: desc present and >= MIN_DESC_CHARS
  3. Check Ollama availability; signal clearly if unavailable
  4. Load/cache embeddings via POST http://localhost:11434/api/embed
  5. For every cross-category pair (cat_a != cat_b) with similarity >= SIMILARITY_THRESHOLD
  6. If no direct synapse edge exists, emit Finding
  7. Queue findings to improvement-queue inbox

Embedding cache: ~/.agents/var/brain-map/embedding-cache.json
  - Keyed by sha256(description) → vector
  - Corrupted/missing cache treated as empty, never fatal
  - Atomically written (temp + replace pattern from inbox.py)

Output: findings queued to ~/.claude/inbox/improvement-queue/
  - No separate report file (findings are items in the inbox)
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import date
from itertools import combinations
from pathlib import Path
from typing import TypedDict

HERE = Path(__file__).parent.parent
TREE_DATA_PATH = HERE / "tree-data.json"

# Embedding configuration
EMBED_MODEL = "nomic-embed-text"
OLLAMA_URL = "http://localhost:11434/api/embed"
CACHE_DIR = Path.home() / ".agents" / "var" / "brain-map"
CACHE_PATH = CACHE_DIR / "embedding-cache.json"

# Similarity tuning: nomic-embed-text cosine similarity from pinning test.
# Initial value: 0.70, calibrated for the identical-vs-unrelated-desc cases.
# Empirically: same model family as lib/intent_classify.py's matching use.
# Explicitly tunable once real scan output is seen; documented rationale kept here.
SIMILARITY_THRESHOLD = 0.70

# Minimum description length for embedding (chars)
MIN_DESC_CHARS = 20

# Add lib/ to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
import model_registry  # noqa: E402


class Finding(TypedDict):
    kind: str
    node_a: str
    node_b: str
    score: float
    reason: str


def has_direct_edge(node_a: str, node_b: str, synapses: list[dict]) -> bool:
    """Check if any synapse connects node_a and node_b (either direction)."""
    for synapse in synapses:
        a, b = synapse.get("a", ""), synapse.get("b", "")
        if (a == node_a and b == node_b) or (a == node_b and b == node_a):
            return True
    return False


def flatten_tree(node: dict, embeddable: list[dict] | None = None, skipped: list[dict] | None = None) -> tuple[list[dict], list[dict]]:
    """Recursively walk tree and collect nodes with descriptions.

    Returns (embeddable, skipped):
      - embeddable: list of dicts with id, cat, desc (desc len >= MIN_DESC_CHARS)
      - skipped: list of dicts with id, cat, reason (too short or missing)
    """
    if embeddable is None:
        embeddable = []
    if skipped is None:
        skipped = []

    # Check this node
    node_id = node.get("id", "")
    node_cat = node.get("cat", "unknown")
    node_desc = node.get("desc", "")

    if node_id:  # Only process named nodes
        if not node_desc:
            skipped.append({"id": node_id, "cat": node_cat, "reason": "empty description"})
        elif len(node_desc) < MIN_DESC_CHARS:
            skipped.append({"id": node_id, "cat": node_cat, "reason": f"description too short ({len(node_desc)} < {MIN_DESC_CHARS})"})
        else:
            embeddable.append({"id": node_id, "cat": node_cat, "desc": node_desc})

    # Recurse into children
    for child in node.get("children", []):
        flatten_tree(child, embeddable, skipped)

    return embeddable, skipped


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two vectors."""
    if not vec_a or not vec_b:
        return 0.0

    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(x * x for x in vec_a))
    norm_b = math.sqrt(sum(x * x for x in vec_b))

    if norm_a == 0 or norm_b == 0:
        return 0.0

    return dot / (norm_a * norm_b)


def load_embedding_cache() -> dict:
    """Load embedding cache from disk.

    Returns {} if file missing or corrupted, never raises.
    """
    if not CACHE_PATH.exists():
        return {}

    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}


def save_embedding_cache(cache: dict) -> None:
    """Write embedding cache atomically (temp file + replace).

    Raises OSError if write fails (caller decides whether to log and continue).
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    fd, tmp = tempfile.mkstemp(dir=CACHE_DIR, prefix=".embedding-cache.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(cache, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, CACHE_PATH)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def compute_embeddings_batch(texts: list[str], embed_fn=None) -> dict[str, list[float]] | None:
    """Embed a batch of texts via POST http://localhost:11434/api/embed.

    Args:
        texts: List of text strings to embed
        embed_fn: Injected embedding function for testability (default: Ollama POST)

    Returns:
        Dict mapping sha256(text) → vector, or None on network error
    """
    if embed_fn is not None:
        return embed_fn(texts)

    if not texts:
        return {}

    payload = json.dumps({"model": EMBED_MODEL, "input": texts}, ensure_ascii=False)

    try:
        req = urllib.request.Request(
            OLLAMA_URL,
            data=payload.encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            response = json.loads(resp.read())
            embeddings = {}
            for text, embedding in zip(texts, response.get("embeddings", [])):
                key = hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()
                embeddings[key] = embedding
            return embeddings
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, json.JSONDecodeError):
        return None


def find_similarity_gaps(
    embeddable: list[dict],
    synapses: list[dict],
    embeddings: dict,
) -> list[Finding]:
    """Find cross-category node pairs with high similarity but no direct edge.

    Args:
        embeddable: List of {id, cat, desc} tuples
        synapses: List of edge dicts with {a, b, ...}
        embeddings: Dict mapping sha256(desc) → vector

    Returns:
        List of Finding dicts, sorted by (node_a, node_b)
    """
    findings: list[Finding] = []

    # Build category groups
    by_category: dict[str, list[dict]] = {}
    for node in embeddable:
        cat = node["cat"]
        if cat not in by_category:
            by_category[cat] = []
        by_category[cat].append(node)

    # For each cross-category pair
    categories = sorted(by_category.keys())
    for cat_a, cat_b in combinations(categories, 2):
        for node_a in by_category[cat_a]:
            for node_b in by_category[cat_b]:
                # Skip if direct edge exists
                if has_direct_edge(node_a["id"], node_b["id"], synapses):
                    continue

                # Get embeddings
                key_a = hashlib.sha256(node_a["desc"].encode("utf-8", "surrogateescape")).hexdigest()
                key_b = hashlib.sha256(node_b["desc"].encode("utf-8", "surrogateescape")).hexdigest()

                if key_a not in embeddings or key_b not in embeddings:
                    continue

                # Compute similarity
                vec_a = embeddings[key_a]
                vec_b = embeddings[key_b]
                similarity = cosine_similarity(vec_a, vec_b)

                if similarity >= SIMILARITY_THRESHOLD:
                    # Normalize pair (smaller id first)
                    node_x, node_y = sorted([node_a["id"], node_b["id"]])
                    findings.append(
                        Finding(
                            kind="embedding-similarity",
                            node_a=node_x,
                            node_b=node_y,
                            score=similarity,
                            reason=f"cross-category semantic similarity ({similarity:.2f})",
                        )
                    )

    # Deduplicate by (node_a, node_b) pair
    unique_by_pair: dict[tuple[str, str], Finding] = {}
    for finding in findings:
        pair = (finding["node_a"], finding["node_b"])
        if pair not in unique_by_pair or finding["score"] > unique_by_pair[pair]["score"]:
            unique_by_pair[pair] = finding

    return sorted(unique_by_pair.values(), key=lambda f: (f["node_a"], f["node_b"]))


def main() -> None:
    if not TREE_DATA_PATH.exists():
        print(
            f"ERROR: {TREE_DATA_PATH} not found. Run brain-map/generate.py first.",
            file=sys.stderr,
        )
        sys.exit(1)

    # Load tree and synapses
    data = json.loads(TREE_DATA_PATH.read_text(encoding="utf-8"))
    tree, synapses = data["tree"], data["synapses"]

    # Flatten tree
    embeddable, skipped = flatten_tree(tree)

    # Check Ollama availability
    available_models = model_registry.pulled_models()
    if available_models is None:
        print("ERROR: Ollama is not available. Start Ollama and ensure localhost:11434 is accessible.", file=sys.stderr)
        sys.exit(1)

    if not model_registry.model_present(available_models, EMBED_MODEL):
        print(
            f"ERROR: Model '{EMBED_MODEL}' is not available. Pull it with: ollama pull {EMBED_MODEL}",
            file=sys.stderr,
        )
        sys.exit(1)

    # Load cache
    cache = load_embedding_cache()

    # Collect texts needing embedding
    texts_to_embed = []
    for node in embeddable:
        key = hashlib.sha256(node["desc"].encode("utf-8", "surrogateescape")).hexdigest()
        if key not in cache:
            texts_to_embed.append(node["desc"])

    # Embed new texts
    if texts_to_embed:
        new_embeddings = compute_embeddings_batch(texts_to_embed)
        if new_embeddings is None:
            print("ERROR: Failed to contact embedding service.", file=sys.stderr)
            sys.exit(1)

        for text, embedding in new_embeddings.items():
            cache[text] = embedding

        # Prune cache to only current embeddable keys before saving (remove stale entries)
        embeddable_keys = {
            hashlib.sha256(node["desc"].encode("utf-8", "surrogateescape")).hexdigest()
            for node in embeddable
        }
        cache = {k: v for k, v in cache.items() if k in embeddable_keys}

        try:
            save_embedding_cache(cache)
        except OSError as e:
            print(f"WARNING: Failed to save embedding cache: {e}", file=sys.stderr)
            # Continue with in-memory vectors; cache is an optimization, not a requirement

    # Find gaps
    findings = find_similarity_gaps(embeddable, synapses, cache)

    # Queue findings to inbox (if any)
    if findings:
        # Import inbox here to avoid circular deps if not needed
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
        import inbox  # noqa: E402

        items = []
        for finding in findings:
            entry = f"{finding['node_a']} ~ {finding['node_b']}"
            message = f"[{finding['kind']}] {finding['reason']}"
            path = f"{finding['node_a']} ~ {finding['node_b']}"

            item = inbox.queue_item(
                entry=entry,
                kind=finding["kind"],
                message=message,
                path=path,
                project="marvin",
                added=date.today().isoformat(),
                source="embedding-similarity-pass",
            )
            items.append(item)

        inbox.add_many("improvement-queue", items)

    # Print summary
    print(f"Embedded {len(embeddable)}, skipped {len(skipped)}, cached {len(cache)}, findings {len(findings)}")


if __name__ == "__main__":
    main()
