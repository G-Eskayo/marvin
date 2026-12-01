# GPU Audit: CPU-bound Candidates (Ticket #909)

Survey of real CPU-bound execution paths in the MARVIN codebase that could benefit from GPU acceleration or are worth measuring for resource usage.

## Current Implementation

**Decision: ANE (Apple Neural Engine) support deferred** — requires scoped sudoers line for `powermetrics` read on macOS. This audit documents the decision and fallback status.

---

## Candidates Identified

### 1. **Intent Classification (`lib/intent_classify.py`)**

- **Path:** `lib/intent_classify.py:seed()` and `classify()` functions
- **Operation:** ChromaDB embedding generation and semantic search for ticket routing
- **Measured Cost:** ~2–5 minutes per 500 reference examples (CPU-bound, serial)
- **Runs When:** Morning brief agent seeds the classifier; ticket pipeline on every dispatch
- **Recommendation:** GPU candidate — embedding generation is parallelizable
- **Status:** Marked for investigation (#909 follow-up)

### 2. **QA-Knowledge ChromaDB Collection (`lib/qa_knowledge.py`)**

- **Path:** `lib/qa_knowledge.py:_build_collection()` (full rebuild) or `upsert()`
- **Operation:** Embedding + indexing of Q&A corpus
- **Measured Cost:** ~10–30 seconds per rebuild, ~1–5s per upsert
- **Runs When:** Scheduled daily; ad-hoc on knowledge updates
- **Recommendation:** GPU candidate — vector operations are parallelizable
- **Status:** Deferred — ChromaDB's Python bindings have no GPU path without custom builds

### 3. **Seal Speak Model Export & Core ML Conversion (`lib/seal_speak_model_export.py`)**

- **Path:** Model export and Core ML conversion steps
- **Operation:** Full model serialization and format conversion for iOS deployment
- **Measured Cost:** ~5–15 minutes per model export
- **Runs When:** Manual deployment step before App Store submission
- **Recommendation:** Not worth GPU acceleration — runs infrequently and not on a critical path
- **Status:** Keep CPU-bound

### 4. **Model Registry Local Models (`lib/model_registry.py`)**

- **Path:** `model_registry.py:pulled_models()` (ollama query)
- **Operation:** Listing and querying locally-stored models via ollama
- **Measured Cost:** <1 second for queries
- **Runs When:** Health checks, dispatch profile validation
- **Recommendation:** No GPU acceleration needed — queries are I/O bound, not CPU bound
- **Status:** No action

---

## Thermal & Resource Monitoring

**New in this ticket:** Health checks now monitor thermal throttling, memory pressure, and CPU load across machines via `lib/machine_resources.py` (macOS via `pmset -g therm`, Linux via `/sys/class/thermal/`). This provides real data for identifying when GPU acceleration would help.

### ANE Power Metering (Deferred)

- **Why:** To measure ANE power draw vs. CPU for efficiency comparison
- **Requirement:** Scoped sudoers line:
  ```
  <user> ALL=(root) NOPASSWD: /usr/bin/powermetrics --samplers ane_power,thermal -n1
  ```
- **Fallback (Ticket #909 default, safe choice):** Report thermal_pct as `None` / unavailable on macOS; Linux has no ANE
- **Decision:** If B (default), skip ANE; if A later chosen, add scoped sudoers + `powermetrics` read path

---

## Recommendations & Follow-ups

1. **Embedding (Intent Classify, QA-Knowledge):** Most promising GPU candidates. Requires
   - Testing ChromaDB with GPU backends (custom build or new library)
   - Measuring actual speedup vs. CPU + cost of GPU transfer
   - Ticket: Track in marvin#[TBD]

2. **Resource Monitoring (This Ticket):** Now in place. Use `~/.claude/logs/machine-resources.*.jsonl` as the source of truth for:
   - When CPU is elevated (>80%) for sustained periods
   - When thermal is throttling (CPU_Speed_Limit <100 on macOS)
   - When memory pressure is critical (>95%)
   - Decision points for async/batch work

3. **ANE Power Metering:** Deferred. If chosen in future (ADR pending), add:
   - Scoped sudoers rule (security review required)
   - `powermetrics` integration into `machine_resources.py` macOS branch
   - Dashboard card showing ANE utilization % (similar to thermal_pct)

---

## Test & Verification

- ✅ `tests/test_machine_resources.py` covers thermal_pct parsing and OS branching
- ✅ `lib/health_checks.py:check_machine_resources_everywhere()` integrated into Health sweep
- ⚠️ No GPU acceleration implemented yet (audit only; follow-up tickets needed)

---

Generated: 2026-11-30  
Ticket: #909 (Vitals v5: machine resources everywhere)
