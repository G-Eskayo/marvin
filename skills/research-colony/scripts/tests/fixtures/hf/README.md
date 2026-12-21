Real Hugging Face API answers, fetched 2026-12-14 (search trimmed to 7 results; `xetHash` dropped), so the tests read
the shape the code meets in production, not a shape the code was written to expect:

- `search-qwen3-30b-a3b.json`: `GET /api/models?search=Qwen3-30B-A3B&limit=100&expand[]=author&expand[]=lastModified&expand[]=tags`
- `tree-unsloth-qwen3-30b-a3b-gguf.json`: `GET /api/models/unsloth/Qwen3-30B-A3B-GGUF/tree/main?recursive=true`
- `tree-mlx-community-qwen3-30b-a3b-4bit.json`: `GET /api/models/mlx-community/Qwen3-30B-A3B-4bit/tree/main?recursive=true`
