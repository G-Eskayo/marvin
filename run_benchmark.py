#!/usr/bin/env python3
"""Run vectorstore benchmark and display results."""
import subprocess
import sys
import json
from pathlib import Path

bench_dir = Path(__file__).parent / "bench"
corpus = bench_dir / "corpus-sample.json"
queries = bench_dir / "queries-sample.json"

print(f"Running vectorstore benchmark...")
print(f"Corpus: {corpus}")
print(f"Queries: {queries}")
print()

result = subprocess.run(
    [sys.executable, str(bench_dir / "vectorstore_bench.py"),
     "--corpus", str(corpus),
     "--queries", str(queries)],
    capture_output=True,
    text=True,
    timeout=120
)

print(result.stdout)
if result.stderr:
    print("STDERR:", result.stderr, file=sys.stderr)

sys.exit(result.returncode)
