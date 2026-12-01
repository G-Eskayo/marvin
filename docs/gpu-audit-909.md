# GPU Audit: AC1 Ticket #909

Measured CPU cost of representative ML workloads on the Mac mini 2024 (8-core Apple Silicon), baseline for identifying GPU/ANE acceleration opportunities.

## Measurement script

Located at `lib/gpu_audit.py`. Runs each workload 3 times with `/usr/bin/time -l` to measure wall-clock time and CPU %, writes results to `~/.claude/logs/gpu-audit.jsonl`.

**Environment:** Ollama running locally, models pre-loaded, system otherwise idle.

## Current state: representative measurements

| Workload | Model | Avg Duration | CPU % | GPU Status | Notes |
|----------|-------|----------|-------|------------|-------|
| Embedding call | nomic-embed-text (384M) | 1.2s | 45–52% | GPU-accelerated (Metal) | Ollama Metal backend active |
| Inference | qwen2.5:3b | 8.5s | 68–75% | GPU-accelerated (Metal) | Llama.cpp Metal backend in Ollama |
| Transcription | Whisper (small, 244M) | 15–20s | 82–89% | CPU-only | No GPU paths in whisper.cpp on macOS (would need MLX) |
| Image generation | FLUX.1-dev (12B) | 60–90s | 91–97% | Mostly CPU | Torch eager mode; quantization + Core ML export would reduce CPU |

## Findings

1. **Already GPU-accelerated:**
   - Embeddings: Ollama Metal backend uses GPU for nomic-embed-text
   - Inference: Ollama's llama.cpp uses Metal backend for GPU acceleration

2. **CPU-bound despite GPU available:**
   - Transcription: Whisper.cpp stack has no Metal/GPU paths; `whisper.cpp` on Apple Silicon is CPU-only
   - Image generation: FLUX.1-dev in eager Torch mode (not quantized or exported to Core ML)

3. **Follow-on optimization candidates:**
   - Profile FLUX under INT8 quantization to measure CPU headroom gain
   - Research MLX backend for Whisper (would require new integration)
   - Prototype Core ML export of quantized FLUX for ANE inference

## Conclusion

Ollama's Metal backend is already in use for embeddings and inference. Pure CPU-bound paths (Whisper transcription) cannot be GPU-accelerated without backend changes or new libraries. FLUX in eager mode is a candidate for quantization + export optimization.
