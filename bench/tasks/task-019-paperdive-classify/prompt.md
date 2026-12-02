# LoRA Land Classification

Below is an academic paper's title and abstract. Classify what KIND of argument it makes, choosing exactly one of these four types:

- **empirical**: presents new experiments or measurements to support a claim
- **survey**: synthesizes/categorizes existing work into a taxonomy (includes "SoK" / systematization-of-knowledge papers) -- the real argument is that the taxonomy correctly carves up the space, not new experimental evidence
- **benchmark**: introduces a measurement instrument or dataset -- the real argument is about construct validity (does it measure what it claims to)
- **conceptual**: proposes a model or framework via explicit structural claims ("if X, then Y"), without primarily relying on new experiments

IMPORTANT: naming a specific method, attack, or system (e.g. an attack called "MINJA" or an algorithm like GCG) does NOT by itself make a paper conceptual. What matters is the EVIDENCE: if the abstract reports specific measured results from running something -- percentages, success rates, hours of testing, benchmark scores, statistical findings -- classify it empirical, even though it also names and describes a method. Reserve "conceptual" for papers whose central argument is a structural or theoretical claim without new experimental measurement backing it (a taxonomy, a formal framework, an argument about how systems relate to each other).

## Title
LoRA Land: 310M LoRA Adapters on a Single GPU

## Abstract
Large language models (LLMs) can be adapted to new tasks by training LoRA (Low-Rank Adaptation) adapters on task-specific data. However, storing and deploying hundreds or thousands of different adapters becomes prohibitively expensive. We present LoRA Land, a technique for composing LoRA adapters into a low-dimensional "land" via shared latent dimensions. By training a set of anchor adapters and projecting new task adapters into this shared space, we can store 310M parameters worth of LoRA adapters in just 32 MB of parameters on a single GPU. We validate this approach on 50 diverse NLP tasks, showing that composed adapters maintain 97-99% of single-adapter performance while reducing memory footprint by 1000x. We further demonstrate that the latent land enables zero-shot transfer to unseen tasks through linear interpolation in adapter space.

---

Respond with ONLY one word: empirical, survey, benchmark, or conceptual.
