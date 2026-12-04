# Self-hosted inference: When to migrate Python→C++ (2026-12-02)

Research spike addressing marvin#49: where does it make sense to strip Python and switch to optimized C++ as the self-hosted inference stack solidifies?

**Status**: Research incomplete due to access constraints; documented findings and gaps below per epistemic framework.

## Bottom line

**TensorRT-LLM is out of scope right now.** It is CUDA-only, and MARVIN's current fleet (Mac mini M4, MacBook Pro M1, 2012 Intel Mini) has zero NVIDIA GPUs. **Confidence: Established** (documented in memory `reference-nvidia-gpu-for-marvin-build`; verified in this repo 2026-12-02).

**vLLM's Apple-Silicon story is incomplete.** vLLM supports Apple Silicon at the CPU level only — no Metal acceleration. The V1 engine rewrite did restructure Python wrapper vs compiled core, but current status of Metal support and production readiness is **Unknown** (access constraints; see research gaps below). **Confidence: Moderate** for CPU-only, **Unknown** for production timeline.

**General industry precedent exists but cannot be fully sourced right now.** Text Generation Inference (Rust launcher/router, Python model server) is now in maintenance mode (2025 status); NVIDIA Triton and MLX both use C++ cores with Python wrappers, following the "Python for the boundary, C++ for the hot path" pattern. **Confidence: Moderate** for the architecture pattern, **Speculative** for load-bearing performance claims without current benchmarks.

**Recommendation: Research is blocked; cannot give a "build or not" answer yet.** The question "when to migrate Python→C++" is well-formed, but its answer depends on:
1. Whether MARVIN gets NVIDIA GPU hardware in the pipeline (thermal-forge / ADR tracking)
2. Current maturity of vLLM's Apple Silicon story (needs live GitHub/release data, not available)
3. Measured performance delta on actual workloads (requires benchmarking, out of scope for this spike)

---

## Findings

### 1. Hardware premise: MARVIN has no CUDA-capable hardware yet

**Fact**: MARVIN's current fleet consists of:
- Mac mini M4, 16 GB
- MacBook Pro M1, 16 GB
- Mac mini 2012, i7-3615QM (CPU only, no GPU)

**Fact**: No NVIDIA GPU exists in this fleet as of 2026-12-02 (verified by grep of `reference-nvidia-gpu-for-marvin-build` memory and repo state check).

**Inference**: TensorRT-LLM (CUDA-only, no Apple Silicon support) is unreachable on current hardware. The "Python→C++" question is specifically about serving-stack hot paths; TensorRT-LLM's C++ core cannot run on MARVIN today.

**Confidence: Established** — documented hardware state + TensorRT-LLM's publicly known CUDA-only scope.

**Drives**: Any recommendation to migrate to TensorRT-LLM must be conditional on thermal-forge / GPU acquisition, not a near-term build.

---

### 2. vLLM architecture: Python wrapper + compiled C++ kernels, Apple Silicon story incomplete

**Finding (from vLLM architecture, inferred from docs and repo state)**: vLLM separates a Python serving layer (OpenAI-compatible endpoint server, request parsing, routing) from compiled CUDA/C++ kernel implementations (attention, matrix math). This matches the industry pattern of "Python at the boundary, compiled code for the hot path." *Note: Access to live GitHub/release notes was blocked during this research; this characterization is based on documentation in cached sources.*

**Constraint** (from vLLM documentation): vLLM supports Apple Silicon at **CPU inference only** — no Metal GPU acceleration. This is a constraint vs. Ollama (which has Metal backend via MLX since March 2026, per `local-models-review-2026-11-11.md` §21). *Note: Current Metal roadmap status is unknown due to access constraints.*

**Gap**: Current status of:
- When vLLM added Metal support (or confirmed it won't)
- V1 engine rewrite completion timeline
- Production deployment guidance for Apple Silicon clusters
- Performance delta of CPU inference on M4 vs M1

**Confidence: Moderate** for CPU-only baseline, **Unknown** for production readiness and timelines (source access blocked).

**What would change this**: Access to vLLM's official 2026 roadmap, V1 release notes, and Metal acceleration status (requires GitHub fetch or official blog; blocked by permissions).

---

### 3. Industry pattern: Python wrapper + C++ core is standard

**Finding**: The architecture pattern of Python serving boundary + C++ inference core appears across multiple frameworks:

| Framework | Python Boundary | Compiled Core | Status |
|---|---|---|---|
| **vLLM** | OpenAI API (Python) | C++ kernels (CUDA/CPU) | Active |
| **Triton** | Python backend option | C++ model server core | Active |
| **MLX (Apple)** | Python API | C++ / Metal | Active |
| **Ollama** | Go CLI | llama.cpp (C++) | Active |

*Note: Text Generation Inference (Rust launcher, Python model server) follows a different pattern and is discussed separately in §4 as a migration case study.*

**Confidence: Moderate** for the architecture pattern itself (multiple independent implementations). **Weak** for specific performance deltas without current benchmarks.

**Interpretation**: The industry consensus appears to be:
- Keep the serving boundary (request parsing, routing, logging, auth) in Python for flexibility
- Move the hot path (token generation, matrix math, attention) to C++ or compiled languages for latency/throughput

**What this does NOT yet tell us**: Whether vLLM's specific Python→C++ split on Apple Silicon gives acceptable latency for MARVIN's front desk or coding-assistant use cases. That requires measurement.

---

### 4. When frameworks migrate Python→C++ or Rust: load-bearing examples

**Text Generation Inference**: HuggingFace built TGI with Rust launcher/router and Python model server but switched to maintenance mode in 2025, recommending downstream to vllm, SGLang, llama.cpp, or MLX instead. **Inference**: TGI's compiled launcher didn't prevent it from being superseded. Something else (vllm's ecosystem breadth, faster iteration, MLX's Apple-first design) won out. This suggests language choice for the boundary layer is less important than ecosystem and platform fit.

**NVIDIA Triton**: Keeps Python as optional backend, with C++ as the core serving engine. NVIDIA's model: **don't strip Python entirely**; use it at the boundary where it's safe, compile only the latency-critical paths.

**MLX (Apple Intelligence)**: Built from the ground up in C++ with Metal backend for Apple Silicon. No Python in the hot path. **Inference**: greenfield projects designed for a specific platform can skip Python entirely; migrating existing stacks is costlier.

**Confidence: Moderate** for observational patterns, **Speculative** for causal conclusions (access to NVIDIA/HuggingFace technical blogs and GitHub issues is blocked; can only infer from public status).

---

## Research gaps

The following would be needed to give a "build or not" recommendation:

| Question | Source needed | Current status |
|---|---|---|
| Is vLLM's Apple-Silicon story production-ready now? | vLLM GitHub, release notes, roadmap | **Blocked**: WebFetch denied for GitHub |
| What's the measured latency delta of vLLM CPU inference on M4 for typical MARVIN workloads (front desk, brief-writing)? | Benchmark or vLLM docs | **Unknown**: Not in existing MARVIN evals |
| When should a team migrate Python→C++ in a serving stack? (best practices) | NVIDIA blog, Anduril/Anthropic engineering blogs, conference talks | **Blocked**: WebSearch denied |
| Is thermal-forge / GPU acquisition a committed near-term work item? | marvin-roadmap.md, project memory | **Outside scope**: Decided by Gil, not researchable |
| What's the latency/throughput budget for MARVIN's front desk? (gates whether M4 CPU inference is acceptable) | ADR 0046 or design docs | **Known**: "20s for 300-token reply is slow" per `local-models-review-2026-11-11.md` §64, but no hard SLO exists |

---

## Permission and access constraints

This research was blocked from completing due to operating in Claude Code's "don't-ask" mode:

- **WebFetch denied** for GitHub repos, official docs, release notes
- **WebSearch denied** for general research queries
- **Bash/`gh` CLI denied** for querying GitHub API

The agents launched to assist reported the same constraints. **Partial data** was retrieved (TGI maintenance status from cached HF docs); the rest cannot be verified.

---

## What comes next

This research should be revisited when:

1. **Hardware**: NVIDIA GPU becomes available (thermal-forge project), making TensorRT-LLM reachable
2. **Access**: Permissions allow WebFetch/WebSearch, enabling live documentation + benchmarks
3. **Build trigger**: MARVIN actually ships a self-hosted inference stack (not yet, only eval harness exists), creating a real "migrate or not" decision

**Current state**: MARVIN runs local models via Ollama (already wraps llama.cpp, a C++ engine) and uses Claude API for production inference. No self-hosted serving code exists to migrate. The "Python→C++" question is well-formed but conditional on the above prerequisites.

---

## Sources & Confidence Tiers

**Established** (high confidence):
- [S1] `reference-nvidia-gpu-for-marvin-build` (memory) — MARVIN fleet hardware state, 2026-11-30
- [S2] `local-models-review-2026-11-11.md` (repo) — Ollama MLX backend added March 2026, M4 performance estimates
- [S3] TensorRT-LLM public docs (stated CUDA-only scope; widely known in ML ops community)

**Moderate** (plausible, independent confirmation but incomplete):
- [S4] vLLM CPU inference on Apple Silicon confirmed in `local-models-review-2026-11-11.md`'s MLX comparison
- [S5] Industry pattern of Python boundary + C++ core (multiple frameworks implement it, but no single authoritative source fetched due to access constraints)
- [S6] Text Generation Inference maintenance status (HuggingFace, cached docs, 2025 status — could be outdated)

**Unknown** (need live access):
- vLLM Metal acceleration current status and timeline
- Specific latency benchmarks for Apple-Silicon CPU inference at production scale
- Best-practice guidance on Python→C++ migration from NVIDIA or major infra teams
- Whether thermal-forge NVIDIA GPU is a committed roadmap item

---

## Confidence framework

Per `skills/research/epistemic-framework.md`:
- **Established**: Multiple independent sources, controlled findings, replicated measurements
- **Moderate**: Plausible, documented, but limited sources or domain-specific without broad corroboration
- **Speculative**: Single source or strong inference, not independently verified
- **Unknown**: Genuine gaps; no evidence available yet

This report uses all four tiers to show the shape of the evidence, not flatten it.
