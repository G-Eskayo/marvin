# Provisioning Local Model Benchmark (marvin#1212)

This guide documents the provisioning required to run the local model benchmarking infrastructure on three different machines.

## Preconditions

- Python 3.10+ with venv at `~/.agents/venv`
- Git repository at `~/.agents/marvin` (public repo)

## Arm A: Ollama (Both M-series Macs)

Ollama is the baseline, running on all systems. Models: `qwen2.5:3b`, `qwen2.5:7b`, `qwen2.5:14b`, `nomic-embed-text`.

### Installation

```bash
# Install Ollama from https://ollama.ai
# Or if using Homebrew:
brew install ollama

# Start the server (runs on port 11434 by default)
ollama serve

# In another terminal, pull the required models:
ollama pull qwen2.5:3b
ollama pull qwen2.5:7b
ollama pull qwen2.5:14b
ollama pull nomic-embed-text
```

### Verification

```bash
# Check Ollama version (needs >= 0.40.15 for MLX runner)
ollama version

# Verify models are available:
curl http://localhost:11434/api/tags | jq '.models[].name'
```

### MLX Runner (M-series Macs)

Ollama uses the MLX runner by default on Apple Silicon. Verify:

```bash
# Should list available models with the MLX engine
ollama list
```

## Arm B: vLLM-metal (M-series Macs Only)

vLLM provides faster inference with dynamic batching. Runs on port 8000.

### Installation

```bash
# Install vLLM with MLX backend (requires M1/M2/M3)
pip install vllm

# vLLM serves a model under its Hugging Face name (not an Ollama tag), and the benchmark's
# Arm B asks for exactly these names (bench/lib/arm_scheduler.py VLLM_MODELS):
#   Qwen/Qwen2.5-3B-Instruct, then Qwen/Qwen2.5-7B-Instruct (one model per server: restart for the second)
python -m vllm.entrypoints.openai.api_server \
  --model Qwen/Qwen2.5-3B-Instruct \
  --port 8000 \
  --tensor-parallel-size 1
```

### Verification

```bash
# Check server is running:
curl http://localhost:8000/api/tags

# Test /v1/chat/completions endpoint:
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model": "Qwen/Qwen2.5-3B-Instruct", "messages": [{"role": "user", "content": "hi"}]}'
```

## Arm C: llama-server (mac-mini-2012, CPU-only)

The 2012 Mac mini lacks GPU support, so we use `llama.cpp`'s `llama-server` with
AVX CPU optimization. Runs on port 8080.

### Installation

```bash
# Install llama.cpp with AVX support
git clone https://github.com/ggerganov/llama.cpp
cd llama.cpp

# Build with AVX (CPU optimization for 2012 hardware):
make -j4 LLAMA_AVX=1

# Download model (get the GGUF format, quantized for size)
# Note: qwen2.5:3b is ~1.9 GB; on a 2012 Mac mini with limited disk,
# consider using a smaller model or quantized variant.
wget https://huggingface.co/models/qwen/qwen2.5:3b-gguf/resolve/main/qwen2.5-3b-q4_k_m.gguf

# Start the server:
# --alias fixes the name the benchmark's Arm C asks for (bench/lib/arm_scheduler.py LLAMA_SERVER_MODELS)
./server \
  -m qwen2.5-3b-q4_k_m.gguf \
  --alias qwen2.5-3b-q4_k_m \
  --port 8080 \
  --threads $(nproc)
```

### Installation Alternative (Ollama on Mac mini)

Alternatively, use Ollama (CPU-only) on the mac-mini-2012. It will be slower
but requires less setup:

```bash
# Same as Arm A, but Ollama will auto-detect CPU-only and disable GPU
ollama serve

# Pull models (will use CPU)
ollama pull qwen2.5:3b
```

### Verification

```bash
# Check server is running:
curl http://localhost:8080/health

# Test /v1/completions endpoint:
curl -X POST http://localhost:8080/v1/completions \
  -H "Content-Type: application/json" \
  -d '{"model": "qwen2.5-3b-q4_k_m", "prompt": "Hi"}'
```

## Preflight Checks

Before running the benchmark, verify all engines:

```bash
# From the benchmark directory:
python3 -c "
import sys
sys.path.insert(0, 'lib')
from v1_client import V1Client

engines = {
    'Ollama': 'http://localhost:11434',
    'vLLM': 'http://localhost:8000',
    'llama-server': 'http://localhost:8080',
}

for name, url in engines.items():
    client = V1Client(url)
    if client.health_check():
        print(f'✅ {name} is running')
    else:
        print(f'❌ {name} is NOT running')
"
```

## Notes

- **Ollama >= 0.40.15**: Required for proper MLX runner integration on M-series
- **vLLM memory**: Requires at least 8 GB free RAM for qwen2.5:7b
- **mac-mini-2012 disk**: May need to install models on external drive if internal disk is full
- **Port conflicts**: Ensure no other services are using ports 11434 (Ollama), 8000 (vLLM), 8080 (llama-server)

## Troubleshooting

### Ollama not found on M-series Mac

```bash
# Check if installed:
which ollama

# If not in PATH, add to ~/.zprofile:
export PATH="/Applications/Ollama.app/Contents/MacOS:$PATH"
```

### vLLM crashes with OOM

Reduce model size or add `--gpu-memory-utilization 0.5` to cap memory usage.

### llama-server slow on mac-mini-2012

This is expected for CPU-only inference. Use a smaller quantized model (Q2_K or Q3_K)
to improve latency at the cost of quality.

### Port already in use

Find and stop the conflicting process:

```bash
lsof -i :11434  # For Ollama
lsof -i :8000   # For vLLM
lsof -i :8080   # For llama-server
kill -9 <PID>
```
