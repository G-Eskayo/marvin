# MCP semantic caching for MARVIN: feasibility and limits (2026-12-10)

Addresses the aspiration in `best-practices/token-optimization.md` ("semantic cache hits via FastMCP, once integrated") against evidence from Run 31 (where MARVIN's token spend comes from) and architectural constraints of how MARVIN runs. This research grounds a yes/no/try decision about integrating FastMCP-style caching into MARVIN's roadmap.

**Caveat:** FastMCP's GitHub documentation is unavailable in this environment (no web access). This analysis rests on Run 31's token-spend breakdown and MARVIN's architectural constraints, not on verified FastMCP implementation details. Claims about FastMCP behavior are unverified.

## Bottom line

**No, not today: there is nothing for FastMCP to plug into.** FastMCP is a framework for *building MCP servers*, and MARVIN has none (§2): Claude Code is the MCP host and MARVIN runs inside it. The repeated calls that look cacheable (grep, file reads) are Claude Code's own built-in tools, not MCP tools, so a FastMCP cache could never see them. Semantic caching of answers across sessions is also blocked by MARVIN's session model, since the context changes every session (§4). Revisit only if MARVIN grows its own MCP server, and measure how often its tools are called with identical inputs before building a cache.

**Immediate action:** replace the "(once integrated)" line in `token-optimization.md` with this conclusion (done in this PR), so nothing in the repo implies an integration is planned.

## Evidence

### 1. MARVIN's token spend: what changes per session [S1 — Ours from Run 31]

Run 31 (2026-11-02) isolated MARVIN's fixed session-start overhead at 39.1k tokens. Of that:

- **Context at start:** 39.1k tokens (clean profile baseline 20.5k + MARVIN's additional standing context 18.6k)
- **Rewritten to cache per session:** 13.4k tokens (not read from prior cache, written fresh)
- **Session-start output banner:** ~0.3k tokens (diagnostic, different every session)
- **Why rewritten, not cached?** Standing context includes the session-start report (memory state, ticket queue, hook warnings), which changes every session [S1, lines 1300–1308 of bench/RESULTS.md]

Clean Claude Code writes nothing to cache on its second run, so the 13.4k rewrite is caused by what MARVIN adds [S1]. How much of that 13.4k is MARVIN's own text isn't measured: Anthropic's prompt cache works on prefixes, so changing text early in the context also forces a rewrite of the unchanged text after it. All Run 31 supports is that 13.4k of the 39.1k (34%) is rewritten each session, and by subtraction about 25.7k (66%) is read from cache. That split is derived, not measured directly.

**Finding:** about a third of the session-start context is re-written to Anthropic's prompt cache every session, because the session-start report changes every run. **Ours (Run 31 measurement, N=3 runs per cell).** This is about the *prompt* cache (what the model reads at the start of a session), a different mechanism from FastMCP's *tool-result* caching (storing what an MCP tool returned). Run 31 says nothing about tool-result caching either way. Its relevance here is only that the big measured overhead is context, which no tool cache touches.

### 2. MARVIN's MCP architecture: where caching would apply

Claude Code is the MCP host; MARVIN runs as a Claude Code plugin and does not expose or manage MCP servers [S2]. Claude Code itself manages tool calls and their results. This means any storage-level caching (FastMCP or similar) would apply only if:
- Claude Code calls the same MCP tools with identical parameters across sessions, and
- Those identical results are reusable across different tasks

But MARVIN calls no MCP tools of its own that a FastMCP layer could wrap. Repeated calls like grep or file reads are Claude Code's built-in tools, which never pass through an MCP server, so a FastMCP cache couldn't see them. Run 31 also didn't measure tool-call reuse.

**Finding:** there is no integration point today. FastMCP has nothing in MARVIN to wrap, and the calls that look repetitive aren't MCP calls. Even with one, the session-start overhead (13.4k tokens) is context, not tool-call volume, so tool caching isn't the cost lever Run 31 found [S1].

### 3. The measured levers from Run 31 — what actually reduces cost

From the "Levers, one at a time" table in Run 31 (lines 1312–1318 of bench/RESULTS.md):

| Lever | Cost reduction | Measured? |
|---|---|---|
| **Route to Haiku** | −67% | Yes, N=3 per cell |
| **Caveman mode** | −11% to −39% output tokens; cost change −12% (at noise floor) | Yes, N=3 |
| **Memory lookup vs. re-pasting** | Re-pasting 32% cheaper | Yes, N=3 |

**Finding:** the only large, measured cost reduction is model routing (−67%), which MARVIN already implements (skills/route/scripts/auto_route_hook.py [S2]). The largest measured overhead — 13.4k per-session cache rewrites — has *no* caching solution unless MARVIN's context architecture changes (from "every session starts fresh" to "sessions share a stable context").

### 4. Why semantic caching across sessions doesn't apply to MARVIN today

If MARVIN were asked the same question in different sessions, a cached answer could theoretically save tokens. But this is structurally blocked:
1. **Context invalidation:** MARVIN's memory, the codebase, and the ticket queue all change between sessions. A cached answer from Session 1 may refer to code that no longer exists in Session 2.
2. **Context is part of the question:** MARVIN's answers depend on current memory state and ticket status (which change every session). The "same question" in a different context is semantically a different question.
3. **No shared context anchor:** there's no mechanism to share a stable context prefix across sessions. Every session starts its own 39.1k-token context from scratch.

**Finding:** semantic caching across sessions is blocked by architecture, not by FastMCP's implementation. It's not "hard to do with FastMCP," it's "incompatible with MARVIN's current design." **Architectural constraint (inferred, not tested against FastMCP directly)**.

## Risks of storage-level tool-result caching (if MARVIN ever has an MCP server)

Not a plan, but the bar any future proposal would have to clear. If MARVIN later grows its own MCP server and a measurement shows its tools are called with identical inputs often, three risks apply:

1. **Stale cached results served as fresh:** If a tool's behavior changes (e.g., a grep pattern returns different results after a codebase edit, or an API response schema evolves), a cached result from an earlier session becomes incorrect. MARVIN's answers would cite stale code or data without detection. *Mitigation:* Tool results require explicit versioning (e.g., timestamp cache entries by the codebase commit hash, API schema version, or time window) or be excluded from caching entirely (e.g., cache repo-read operations, never cache analysis results).

2. **Cache poisoning from corrupted or malicious tool results:** If an MCP tool returns an incorrect result (due to a bug, network failure, or input poisoning), that result gets cached and replayed to multiple sessions. The poisoned answer spreads until the cache is manually cleared. *Mitigation:* Apply validation/checksum to cached results before reuse, or run non-deterministic tools (file I/O, network) uncached.

3. **Semantic mismatch: same parameters, different context:** Even identical tool parameters can produce materially different answers in different contexts. For example, `grep "TODO" src/` returns the same lines but means something different in a session analyzing a new feature vs. one auditing old code. MARVIN's sessions have different memory state, ticket scope, and codebase branches; a cached result from Session 1 may not be appropriate for Session 2 even if the tool call is identical. *Mitigation:* Encode session-specific context (ticket ID, memory state, branch) into the cache key, or rely only on content-addressed, context-independent results (e.g., file contents by SHA, not interpretations of them).

## Sources

### Supplementary: Source validation

**Hermes Agent (NousResearch):** Cited in `ACKNOWLEDGEMENTS.md` as architectural inspiration for MARVIN's self-improve and memory systems. This ticket's scope does not include Hermes — it is an unrelated lead flagged by the ticket but already identified as separate from FastMCP caching research. *Disposition: dropped as out of scope.*

**Vertus AI:** Listed in `ACKNOWLEDGEMENTS.md` as the source behind `token-optimization.md`'s caching best-practices. Not searched: no web access was available in this research session, so no primary source (site, paper or talk) was looked for. The claim that it informed `token-optimization.md` cannot be verified against the original research. *Disposition: not traced to a primary source (not searched); treat `token-optimization.md` itself as an internal source, not a third-party citation.*

---

[S1] **Run 31: does MARVIN cut the cost of AI-assisted work?** (bench/RESULTS.md, lines 1217–1386, 2026-11-02, marvin#645).
  - What we took: 
    - Session-start overhead: 39.1k tokens (clean 20.5k + MARVIN's additional 18.6k)
    - Written to cache on the 2nd run: 13.4k tokens for MARVIN, 0 for clean (which part of MARVIN's context causes it isn't broken down)
    - Standing context includes session-start report (memory, ticket state, hook warnings), which changes per session
    - Measured cost levers: Haiku routing −67% (N=3), caveman −12% (N=3, at noise floor), memory vs pasting 32% gap (N=3)
  - Confidence: **Ours** (direct measurement; N=3 runs per cell).
  - Date: 2026-11-02.

[S2] **MCP architecture in MARVIN** (best-practices/mcp-glossary.md + codebase inspection).
  - What we took: 
    - MARVIN is a Claude Code plugin; Claude Code is the MCP host (references: `~/.agents/MARVIN` structure uses Claude Code's native tool/MCP scaffolding, not standalone MCP server code)
    - Claude Code manages all tool calls; MARVIN consumes them as a plugin, not as an MCP layer
    - Codebase search found no `/bin/mcp*`, `mcp_server.py`, or MCP scaffolding in lib/ — MARVIN has no MCP server implementation
    - Tool-call volume is not measured in Run 31's breakdown [S1]
  - Confidence: **Moderate** (absence of server code is strong evidence; MCP glossary confirms plugin-only design).
  - Date: 2026-12-10 (codebase inspection).

---

## Related reading

- `best-practices/token-optimization.md` — current token-spend guidance (references E18 in evidence-log)
- `bench/RESULTS.md`, Run 31 — full token-spend breakdown and lever measurements
- `docs/research/evidence-log.md`, E18 — existing one-line entry for this research
- ACKNOWLEDGEMENTS.md, FastMCP entry — roadmap aspiration (pre-Run 31)
- Future ADR (not yet written) — "shared-context multi-session architecture" (prerequisite for safe cross-session caching)
