# LoRA Learns Less and Forgets Less - Benchmark Extraction

Below is a benchmark/dataset paper's title and abstract. Its real argument is about construct validity -- does it actually measure what it claims to measure. Be concise, quoting or closely paraphrasing the abstract's own language, not inventing detail that isn't there.

## Title
LoRA Learns Less and Forgets Less

## Abstract
Low-rank adaptation (LoRA) is a popular parameter-efficient fine-tuning technique, yet its performance characteristics remain poorly understood. We introduce LoRA-Bench, a systematic benchmark suite for evaluating how much LoRA actually learns during training versus how much it forgets from pre-training. The benchmark consists of 180 carefully selected tasks spanning classification, generation, reasoning, and factual recall, with explicit ground truth for pre-trained versus adapted performance. We measure four key metrics: (1) task learning efficiency (learning curve slope), (2) pre-trained knowledge retention (catastrophic forgetting percentage), (3) generalization to held-out task variants, and (4) interference between simultaneously trained adapters. Using LoRA-Bench on 7 LLM sizes (1.3B to 70B), we find that LoRA adapters retain 94-98% of pre-trained knowledge while learning new tasks 2-3x slower than full fine-tuning. We further demonstrate that the benchmark correctly predicts adapter interference on real multi-task scenarios.

---

Respond in exactly this format:
MEASURES: <the real-world capability or property it claims to measure>
CONSTRUCT_VALIDITY_EVIDENCE: <evidence given that the measurement actually correlates with that capability>
SCOPE: <what the benchmark covers -- categories, size, source>
