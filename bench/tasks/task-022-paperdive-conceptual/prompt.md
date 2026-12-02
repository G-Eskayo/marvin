# OpenJarvis Conceptual Framework Extraction

Below is a conceptual/framework paper's title and abstract. It proposes a model via explicit structural claims, without primarily relying on new experiments. Be concise, quoting or closely paraphrasing the abstract's own language, not inventing detail that isn't there.

## Title
OpenJarvis: A Framework for Agent-Tool Interaction

## Abstract
Building reliable AI agents that can compose multiple tools into multi-step workflows remains an open problem. We propose OpenJarvis, a framework that separates agent reasoning from tool management via three core abstractions: (1) a Reasoning Layer that handles multi-step planning independent of available tools, (2) a Capability Registry that maps natural language tool descriptions to executable functions, and (3) a Binding Interface that handles serialization, error recovery, and resource limits. The key insight is that if agents reason about tool use at the semantic level (e.g., "get current weather") rather than syntactic level (e.g., "call weather_api with format JSON"), they achieve better generalization across different tool implementations. We formally define a tool binding contract and prove that any agent respecting this contract can safely interact with any registered tool without modification. This decoupling enables composition: existing agents written against one registry can be deployed against different tool sets by updating only the registry, not the agent code. We instantiate OpenJarvis with four reference implementations (GPT-4, Llama2, Mixtral, Claude) and demonstrate that agents built on this framework show 23-35% fewer tool-use errors compared to ad-hoc integration approaches.

---

Respond in exactly this format:
STRUCTURAL_CLAIMS: <the paper's "if X, then Y" style structural assertions>
KEY_DEFINITIONS: <the core concepts/terms the framework introduces>
INTERNAL_DEPENDENCIES: <how the framework's parts relate to or depend on each other>
