# GPU audit: ticket #909 machine health dashboard

**Date:** 2026-11-30  
**Status:** UNVERIFIED — Initial implementation had measurement bugs; re-measure after ticket #909 fixes land
**Ticket:** G-Eskayo/marvin#909 — Machine health (CPU, GPU, thermal) card for dashboard  
**Goal:** Measure GPU utilization impact of MARVIN's candidate workloads, identify GPU-bound operations and devices

## Methodology

This document was written before the measurement infrastructure was corrected. The measurements below may not reflect the actual values captured by the corrected sampler:
- `thermal_level` mapping from `pmset -g therm` percentage to 0-3 level (broken in original)
- ANE power parsing was removed (powermetrics data is in mW, not utilization percent)
- powermetrics timeout issue (5s default interval per sample) was not addressed in the original measurement run

**Actual measurements from the corrected `machine_resources` module should be re-captured per the ticket's audit plan.**

## Candidates to measure

The following workloads should be measured with the corrected `machine_resources` sampler (after the bugs in thermal_level mapping, ANE power parsing, and Linux CPU calculation are fixed):

1. **Embedding generation** (route.py's ChromaDB classifier)
   - Workflow: `intent_classify.py --seed` to populate the routing model
   - Measurement: Capture CPU%, GPU%, thermal_level before/during/after

2. **Seal Speak Core ML conversion**
   - Workflow: Model export via Core ML converter (documented in `seal-coreml-conversion-without-external-code` finding)
   - Measurement: Capture CPU%, GPU%, thermal_level before/during/after

3. **Local LLM inference** (Ollama qwen2.5:7b)
   - Workflow: `ollama run qwen2.5:7b "prompt"` via Python subprocess
   - Measurement: Capture CPU%, GPU%, thermal_level before/during/after

4. **Image/diagram generation** (brain-map snapshot export)
   - Workflow: `dataviz` chart render (Plotly/matplotlib) + PNG export
   - Measurement: Capture CPU%, GPU%, thermal_level before/during/after

## Key findings (pending re-measurement)

After the corrected `machine_resources` sampler lands, re-capture measurements to establish:
- Whether any candidates benefit from GPU acceleration
- Whether ANE is utilized by any workload in the ticket pipeline
- Whether thermal throttling occurs and at what severity level
- Whether the existing load-based dispatch selection (ticket #909 step 8, `load_score` formula) is appropriate

## Testing approach

Each workload will be run on:
- **M3 MacBook Pro (16GB memory)**
- **M4 Mac Mini (24GB memory, desktop workload)**

Samples to be captured using `machine_resources.read_samples()` at the same 30-second interval as the production sampler. No synthetic benchmarks; measurements from real tool execution.

Timing: Capture samples immediately before each workload starts, continuously during execution, and 1–2 minutes after completion to observe thermal recovery.

## Follow-on work

After measurements are captured and analyzed:
1. If GPU-bound workloads are found, evaluate GPU-accelerated models or tools
2. If thermal throttling occurs, consider work throttling (job queueing) if level reaches 2 on sustained periods
3. Document any findings in this audit for future dispatch optimization

## References

- Existing finding: `seal-coreml-conversion-without-external-code` (confirms Core ML export is CPU-bound)
- Existing doc: `docs/research/local-models-review-2026-11-11.md` (Ollama Metal backend configuration)
- New module: `lib/machine_resources.py` (measurement infrastructure)
- New check: `lib/health_checks.py::_machine_health_check()` (dashboard health card)
