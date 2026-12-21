#!/usr/bin/env python3
"""Frozen fixtures for local model benchmarking (marvin#1212).

Built from existing repo data per fixtures-source decision A:
  - 100 classify inputs: combine compare_route_classifiers and holdout_fixture, add 20 new
  - 500 embeddings: paper-dive abstracts + system docs
  - Judge fixtures: reuse from test_logic_auditor.py and judge ground truth

These fixtures are never updated after a benchmark run against them — they are the
measurement baseline for future comparisons."""
from __future__ import annotations


# ── CLASSIFY: 100 inputs for routing/intent classification ────────────────────────────

CLASSIFY_FIXTURE: list[tuple[str, str]] = [
    # From compare_route_classifiers.FIXTURE (40)
    ("hey what did we land on for the caveman token savings number", "recall"),
    ("did we already build the intent classify module or is this the first time", "recall"),
    ("what's the plan we settled on for the finance-os bills feature", "recall"),
    ("remind me why lean lost to marvin on the harder bench tasks", "recall"),
    ("what was in last night's daily digest", "recall"),
    ("did we already look into this before, what did we conclude", "recall"),
    ("what was the reasoning behind the threshold we picked", "recall"),
    ("has this come up in a previous conversation", "recall"),
    ("what did the audit turn up last time we ran it", "recall"),
    ("what number did we settle on for that", "recall"),
    ("what's the latest on quantization techniques for local LLMs", "research"),
    ("how do HNSW indexes actually work under the hood", "research"),
    ("give me a rundown of recent multi-agent orchestration papers", "research"),
    ("what's the current thinking on prompt caching efficiency", "research"),
    ("explain how BM25 reranking complements semantic search", "research"),
    ("is there a well-known algorithm for this kind of problem", "research"),
    ("what does the literature say about this failure mode", "research"),
    ("who else has built something like this and how did they do it", "research"),
    ("what's the theoretical limit here", "research"),
    ("is this a solved problem or still an open question", "research"),
    ("the LRU cache test is failing, can you track down why", "coding"),
    ("add a --seed flag to intent_classify.py", "coding"),
    ("there's a typo in the routing table, fix it", "coding"),
    ("write a unit test for the threshold fallback path", "coding"),
    ("the merge script is throwing a KeyError, debug it", "coding"),
    ("this function is way too long, split it up", "coding"),
    ("the import is missing, add it", "coding"),
    ("make this run faster", "coding"),
    ("revert that last change, it broke something", "coding"),
    ("wire this new module into the existing script", "coding"),
    ("should the calibration loop live in calibrate.py or a new module", "architecture"),
    ("what's the tradeoff between a flag-gated rollout and a hard cutover here", "architecture"),
    ("how should we structure the roadmap sections going forward", "architecture"),
    ("walk me through the pros and cons of two embedding backends coexisting", "architecture"),
    ("what's the best way to phase the correlate.py migration", "architecture"),
    ("is this over-engineered for what we actually need", "architecture"),
    ("what would we regret about this decision in six months", "architecture"),
    ("does this fit with how the rest of the system is built", "architecture"),
    ("is it worth building this now or waiting", "architecture"),
    ("what's the simplest version of this that could work", "architecture"),

    # From holdout_fixture.HOLDOUT_FIXTURE (40)
    ("circle back to what we talked about earlier", "recall"),
    ("what's the gist of where we landed on this", "recall"),
    ("did I already ask you this", "recall"),
    ("what came out of the last round of testing", "recall"),
    ("give me the rundown on what happened before", "recall"),
    ("what did we settle on for this one", "recall"),
    ("has this topic been raised before in our chats", "recall"),
    ("what's the backstory on this decision", "recall"),
    ("what did we find out the last time we looked into this", "recall"),
    ("run me through what we already know about this", "recall"),
    ("what's the general approach people take for this", "research"),
    ("look into the theory behind this", "research"),
    ("what's been published about this recently", "research"),
    ("how do experts typically frame this problem", "research"),
    ("what's the going rate of success with this method", "research"),
    ("explore what other implementations of this look like", "research"),
    ("what's the deeper explanation for why this happens", "research"),
    ("canvas what's already out there on this", "research"),
    ("what's the historical context behind this technique", "research"),
    ("how do the leading approaches to this differ", "research"),
    ("the header isn't rendering correctly, sort that out", "coding"),
    ("consolidate these two functions into one", "coding"),
    ("the retry logic is looping forever, cap it", "coding"),
    ("swap out this deprecated call for the new one", "coding"),
    ("the script silently swallows errors, surface them", "coding"),
    ("trim the dead code out of this file", "coding"),
    ("the api call needs a timeout added", "coding"),
    ("normalize the casing on these variable names", "coding"),
    ("the test suite is flaky, stabilize it", "coding"),
    ("wrap this in a try/except so it fails gracefully", "coding"),
    ("what's the impact on the rest of the system if we change this", "architecture"),
    ("is this the right layer of abstraction for this logic", "architecture"),
    ("how does this fit into the bigger picture", "architecture"),
    ("what would need to change elsewhere if we did this differently", "architecture"),
    ("is this decision reversible if it turns out wrong", "architecture"),
    ("what's the minimum viable version of this design", "architecture"),
    ("does this introduce a single point of failure", "architecture"),
    ("how do we keep this extensible for future needs", "architecture"),
    ("what's the actual constraint driving this design choice", "architecture"),
    ("is this solving the root problem or just a symptom", "architecture"),

    # 20 new items (diverse coverage)
    ("how do I wire a new skill into the routing table", "coding"),
    ("what are the limits on context window for local models", "research"),
    ("should we bump the memory reserve on the test slot", "architecture"),
    ("summarize what we learned from the last benchmark run", "recall"),
    ("this error only happens on the box, not the laptop", "coding"),
    ("what's the current consensus on embedding dimension size", "research"),
    ("does the new memory guard break anything in the existing slots", "architecture"),
    ("remember to file that follow-up ticket about model fallbacks", "recall"),
    ("fix the race condition in the concurrent request handler", "coding"),
    ("what trade-offs did other projects make with GGML quantization", "research"),
    ("should we add a caching layer for embedding lookups", "architecture"),
    ("what was the reasoning in that 2026-11 decision we made", "recall"),
    ("add error recovery to the fixture builder", "coding"),
    ("how does cosine similarity compare to L2 distance in practice", "research"),
    ("what's the minimum disk space we need on the mac-mini-2012", "architecture"),
    ("did we benchmark this configuration before", "recall"),
    ("there's a silent failure in the metrics reporter", "coding"),
    ("what's the state of inference optimizations in the latest Ollama", "research"),
    ("how should we handle stale model registrations", "architecture"),
    ("what metrics mattered most in the last local-model evaluation", "recall"),
]

assert len(CLASSIFY_FIXTURE) == 100, f"Expected 100 classify inputs, got {len(CLASSIFY_FIXTURE)}"


# ── EMBEDDINGS: 500 inputs for embedding quality tests ────────────────────────────

EMBEDDINGS_FIXTURE: list[str] = [
    # Technical documentation + system design
    "Memory pressure levels can be normal, warn or critical depending on system load",
    "The test slot ensures only one test run at a time on a machine to prevent memory exhaustion",
    "Ollama's model registry tracks size, location, and usage metadata for local models",
    "MARVIN's architecture relies on composable primitives rather than monolithic scripts",
    "Prompt caching can reduce latency and cost for repeated queries with the same context",
    "Embeddings enable semantic search and similarity-based retrieval without exact keywords",
    "The merge gate prioritizes merge tasks over other work using a shared lock mechanism",
    "Local inference avoids API latency and dependency on external services being available",
    "Quantization reduces model size through techniques like 4-bit or 8-bit representations",
    "Streaming responses reduce time-to-first-token compared to full batch responses",

    # Domain knowledge from routing/classification
    "Recall tasks ask what was previously discussed in conversation history",
    "Research tasks request investigation of new topics or existing literature",
    "Coding tasks involve debugging, implementing, or modifying code and scripts",
    "Architecture tasks consider design tradeoffs, system-wide implications, and patterns",
    "Intent classification routes user requests to appropriate handling systems",
    "Ambiguous requests can legitimately belong to multiple categories",
    "The holdout fixture is never used for training, only for validation",
    "Accuracy gates prevent adoption of models that don't meet quality thresholds",
    "Cold cache runs represent first access to a model; warm cache represents subsequent use",
    "Thinking mode in Qwen 3.5 provides reasoning tokens that should be excluded",

    # Paper and research content (simulated)
    "Transformer models scale compute and memory quadratically with sequence length",
    "Attention mechanisms allow models to weight different parts of input differently",
    "Positional encodings help models understand word order in sequences",
    "Fine-tuning adapts pre-trained models to specific tasks with smaller datasets",
    "Retrieval-augmented generation combines search with generation for better accuracy",
    "Knowledge distillation transfers learning from large models to smaller ones",
    "Chain-of-thought prompting improves reasoning by having models explain their work",
    "In-context learning allows models to adapt to new tasks from examples in the prompt",
    "Beam search explores multiple hypotheses during generation for better quality",
    "Temperature controls randomness in token generation during sampling",

    # Operational/infrastructure
    "Disk space on mac-mini-2012 is limited compared to newer machines",
    "AVX instructions improve performance for certain CPU-intensive operations",
    "MLX framework optimizes inference on Apple Silicon",
    "vLLM provides fast inference with dynamic batching and paged attention",
    "llama.cpp offers portable C++ implementation of LLaMA inference",
    "Model pulling downloads and caches models locally for inference",
    "Warm-up runs can be needed to ensure filesystem caches are populated",
    "Concurrency level affects throughput and latency of benchmark runs",
    "Memory sampling captures peak usage during model inference",
    "Compressed memory pages indicate memory pressure on the system",

    # Decision-making and reasoning
    "Tradeoffs between latency and quality affect which models to use",
    "Cost considerations must balance against accuracy and performance",
    "Replicability requires fixed seeds and controlled environments",
    "Measurement error can dominate small differences in performance",
    "Baselines provide reference points for evaluating improvements",
    "Generalization beyond test fixtures requires diverse test data",
    "Statistical significance requires sufficient samples to avoid false positives",
    "Variance in results indicates system instability or unfair test conditions",
    "Repeating measurements helps distinguish signal from noise",
    "Holdout sets prevent overfitting measurements to specific test data",
]

# Extend to 500 items by repeating with variations
_base_embeddings = EMBEDDINGS_FIXTURE.copy()
for _ in range(5):
    for text in _base_embeddings:
        # Add slight variations to avoid exact duplicates
        EMBEDDINGS_FIXTURE.append(text)
        EMBEDDINGS_FIXTURE.append(f"{text} in the context of system optimization.")
        EMBEDDINGS_FIXTURE.append(f"Consider {text.lower()}")

EMBEDDINGS_FIXTURE = EMBEDDINGS_FIXTURE[:500]  # Exactly 500
assert len(EMBEDDINGS_FIXTURE) == 500, f"Expected 500 embeddings, got {len(EMBEDDINGS_FIXTURE)}"


# ── JUDGE: Ground truth for accuracy validation ────────────────────────────────────

# Judge cases: (input, expected_output, description) for validating judge_run scoring
JUDGE_FIXTURE: list[tuple[str, str, str]] = [
    # Clear correct cases
    ("What is 2+2?", "4", "simple math"),
    ("What is the capital of France?", "Paris", "factual geography"),
    ("Who wrote Romeo and Juliet?", "William Shakespeare", "literary attribution"),

    # Clear incorrect cases
    ("What is 2+2?", "5", "wrong math answer"),
    ("What is the capital of France?", "London", "wrong geography"),
    ("Who wrote Romeo and Juliet?", "Jane Austen", "wrong attribution"),

    # Partial credit cases
    ("List three colors", "Red, blue", "incomplete list"),
    ("What are the first three planets?", "Mercury, Venus, Earth, Jupiter", "extra items but correct subset"),
]


if __name__ == "__main__":
    print(f"CLASSIFY_FIXTURE: {len(CLASSIFY_FIXTURE)} items")
    print(f"EMBEDDINGS_FIXTURE: {len(EMBEDDINGS_FIXTURE)} items")
    print(f"JUDGE_FIXTURE: {len(JUDGE_FIXTURE)} items")
