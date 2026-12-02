# TinyAgent Survey Extraction

Below is a survey/SoK (Systematization of Knowledge) paper's title and abstract. Its real argument is that its taxonomy correctly carves up the space it reviews, not new experimental evidence. Be concise, quoting or closely paraphrasing the abstract's own language, not inventing detail that isn't there.

## Title
TinyAgent: Function Calling at the Edge

## Abstract
Large language model (LLM)-based agents have become increasingly popular for automating complex reasoning tasks, yet deploying agentic LLMs remains prohibitively expensive for resource-constrained edge devices. This paper systematizes the landscape of techniques for enabling function-calling agents on small language models (5B to 13B parameters). We survey 47 papers across four dimensions: (1) model architecture choices for routing to appropriate tools, (2) in-context learning strategies for few-shot tool use, (3) lightweight fine-tuning approaches (LoRA, QLoRA), and (4) hybrid execution models mixing local and cloud inference. We find that most prior work assumes unlimited compute for training, while practical edge deployment requires trading off reasoning quality against latency. We introduce TinyAgent, an open-source toolkit implementing the most promising combinations from our survey, and validate it on a suite of 15 real-world edge tasks. Our analysis reveals that well-tuned small agents achieve 76-84% of GPT-4 reasoning performance while reducing end-to-end latency by 10x.

---

Respond in exactly this format:
TAXONOMY: <the categorization/framework it proposes>
COVERAGE: <the scope of what it reviewed -- how many papers, what domain>
CLAIMED_GAPS: <what the survey says is missing or unaddressed in the field>
