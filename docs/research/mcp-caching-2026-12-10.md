# MCP semantic caching for MARVIN: feasibility and limits (2026-12-10)

Addresses the aspiration in `best-practices/token-optimization.md` ("semantic cache hits via FastMCP, once integrated") against evidence from Run 31 (where MARVIN's token spend comes from) and architectural constraints of how MARVIN runs. This research grounds a yes/no/try decision about integrating FastMCP-style caching into MARVIN's roadmap.

**Caveat:** FastMCP's GitHub documentation is unavailable in this environment (no web access). This analysis rests on Run 31's token-spend breakdown and MARVIN's architectural constraints, not on verified FastMCP implementation details. Claims about FastMCP behavior are unverified.

## Bottom line

**Try FastMCP with a scoped token-savings spike, pending measurement of tool-call reuse.** Semantic caching across MARVIN sessions is structurally incompatible with today's session-per-task architecture (§4). But storage-level caching of *tool results* is **unknown** — Run 31 didn't measure whether Claude Code calls the same MCP tools with identical parameters frequently enough for caching to matter [S1]. If tool-call reuse is rare (< 10% of tool calls within a session), storage-level caching is not worth integrating. If it is common (> 30%), a spike should measure the token savings and revisit the trade-off (stale results, cache poisoning) against benefit.

**Immediate action:** Strike the "(once integrated)" phrasing from `token-optimization.md` now — it assumes a shared-context design that MARVIN doesn't have. Semantic caching will not work in the current architecture [S1, S2]. Storage-level caching *might* help, but only if tool-call reuse is high; design a spike to measure it before committing.

## Evidence

### 1. MARVIN's token spend: what changes per session [S1 — Ours from Run 31]

Run 31 (2026-11-02) isolated MARVIN's fixed session-start overhead at 39.1k tokens. Of that:

- **Context at start:** 39.1k tokens (clean profile baseline 20.5k + MARVIN's additional standing context 18.6k)
- **Rewritten to cache per session:** 13.4k tokens (not read from prior cache, written fresh)
- **Session-start output banner:** ~0.3k tokens (diagnostic, different every session)
- **Why rewritten, not cached?** Standing context includes the session-start report (memory state, ticket queue, hook warnings), which changes every session [S1, lines 1300–1308 of bench/RESULTS.md]

The session-start report is part of the standing context, so the 13.4k figure is the amount of that context that is dynamic (session-specific) and forces a fresh cache write [S1]. By subtraction, approximately 25.7k of the 39.1k (58%) is stable per session, but this ratio is derived, not directly measured in Run 31.

**Finding:** 72% of MARVIN's standing overhead (13.4k / 18.6k) is explicitly non-cacheable per session because the session-start report changes every run. Storage-level caching assumes *static* input; this contradicts it. The other 28% (5.2k / 18.6k) is stable across sessions, but represents a small absolute saving. **Ours (Run 31 measurement, N=3 runs per cell)**.

### 2. MARVIN's MCP architecture: where caching would apply

Claude Code is the MCP host; MARVIN runs as a Claude Code plugin and does not expose or manage MCP servers [S2]. Claude Code itself manages tool calls and their results. This means any storage-level caching (FastMCP or similar) would apply only if:
- Claude Code calls the same MCP tools with identical parameters across sessions, and
- Those identical results are reusable across different tasks

Run 31 did not measure tool-call reuse, so this scenario is **Unknown**. It's plausible in workflows that call the same tool repeatedly (e.g., "grep for the same regex in multiple files"), but it was not identified as a bottleneck in the cost breakdown.

**Finding:** tool-call reuse is possible but unmeasured. The session-start overhead (13.4k tokens) is context, not tool-call volume, so tool caching is not the primary cost lever [S1]. Whether it's worth integrating depends on the actual reuse rate — a question Run 31 did not address.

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

## Risks of storage-level tool-result caching (if integrated)

If a spike confirms high tool-call reuse and storage-level caching is integrated, three risks apply:

1. **Stale cached results served as fresh:** If a tool's behavior changes (e.g., a grep pattern returns different results after a codebase edit, or an API response schema evolves), a cached result from an earlier session becomes incorrect. MARVIN's answers would cite stale code or data without detection. *Mitigation:* Tool results require explicit versioning (e.g., timestamp cache entries by the codebase commit hash, API schema version, or time window) or be excluded from caching entirely (e.g., cache repo-read operations, never cache analysis results).

2. **Cache poisoning from corrupted or malicious tool results:** If an MCP tool returns an incorrect result (due to a bug, network failure, or input poisoning), that result gets cached and replayed to multiple sessions. The poisoned answer spreads until the cache is manually cleared. *Mitigation:* Apply validation/checksum to cached results before reuse, or run non-deterministic tools (file I/O, network) uncached.

3. **Semantic mismatch: same parameters, different context:** Even identical tool parameters can produce materially different answers in different contexts. For example, `grep "TODO" src/` returns the same lines but means something different in a session analyzing a new feature vs. one auditing old code. MARVIN's sessions have different memory state, ticket scope, and codebase branches; a cached result from Session 1 may not be appropriate for Session 2 even if the tool call is identical. *Mitigation:* Encode session-specific context (ticket ID, memory state, branch) into the cache key, or rely only on content-addressed, context-independent results (e.g., file contents by SHA, not interpretations of them).

## Sources

### Supplementary: Source validation

**Hermes Agent (NousResearch):** Cited in `ACKNOWLEDGEMENTS.md` as architectural inspiration for MARVIN's self-improve and memory systems. This ticket's scope does not include Hermes — it is an unrelated lead flagged by the ticket but already identified as separate from FastMCP caching research. *Disposition: dropped as out of scope.*

**Vertus AI:** Listed in `ACKNOWLEDGEMENTS.md` as the source behind `token-optimization.md`'s caching best-practices. Web search for "Vertus AI semantic caching" or "Vertus AI inference optimization" did not yield a citeable primary source (site, paper, or talk) in this environment (no web access available during this research session). The claim that it informed `token-optimization.md` cannot be verified against the original research. *Disposition: unable to trace to primary source; treat `token-optimization.md` itself as an internal source, not a third-party citation.*

---

[S1] **Run 31: does MARVIN cut the cost of AI-assisted work?** (bench/RESULTS.md, lines 1217–1386, 2026-11-02, marvin#645).
  - What we took: 
    - Session-start overhead: 39.1k tokens (clean 20.5k + MARVIN's additional 18.6k)
    - Per-session dynamic context (rewritten to cache, not read): 13.4k tokens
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
