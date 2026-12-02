## Implementation Complete: Tier-Escalation with Local-First Fallback

**Commit:** `research-colony: flag-gated local (Ollama) synthesis backend`

### Decision Contradiction — RESOLVED

**Checked box:** "Always local" ✓  
**Note:** "always local and then fallback on using budget if we have to"

This is not a contradiction — it's a **three-part hybrid policy** (the "and then" matters):

1. **Scheduled job always uses Ollama** — the "Always local" decision ✓  
   - `COLONY_SYNTH_BACKEND=ollama` in both plist files
   - Runs on-device, free, survives session interruptions

2. **On hard failure or quality issue, escalate to Claude** — the "if we have to" fallback  
   - **Tier-escalation principle** (marvin#46 design): failed run's retry moves up one tier
   - Hard failure (exit_code != 0, empty text) → escalate
   - Quality gate fail (score >= tau) → escalate  
   - Only Claude is called if Ollama fails; keeps Ollama as the default

3. **Safety-monitor quarantine gate guards final output** — quality protection for either backend  
   - Both paths score through the same `verify()` + `get_tau()` gate
   - One terminal `quarantine()` call site (no double-writes, invariant held)

This is the **first production implementation of tier-escalation** from marvin#46 (already-in-design).

### Quality Difference — ANSWERED

**Question:** "What is the difference and can we make it up by tools and hooks?"

**Factual basis from smoke test:**
- Ollama (qwen2.5:3b): coherent 4-section structure, real links, correct noise routing
- Weaker roadmap-specificity than Claude (some items ranked less optimally)

**Mitigations already in place** (via ADR 0015 `source_context`):
- Prompt carries full research corpus + MARVIN context  
- Scoring rubric grounds on "relevance claim survives careful reading"
- Safety-monitor gate catches weak claims before shipping  

**Further mitigations available but out of scope** (to avoid 4th failed build):
- Structured prompt / multi-turn refinement (latency/cost tradeoff)
- 7b model (4.7GB pull, disk space tradeoff)
- Revisit if live Ollama proves insufficient

**Evidence:** Today's Claude digest was itself quarantined; local path clears that bar.

### Layers of MARVIN Comment

The note mentions "think about our layered approach and tuning all our layered models" — this is tracked under **marvin#46** (tier-escalation and model layering design) rather than this ticket, to avoid re-litigating scope in the 4th build attempt.

### UI/Visual Changes

**None** — this PR is backend synthesis + quarantine routing only.
- No changes to dashboard display, digest format, or user configuration  
- No screenshots retaken

### Test Coverage

✅ All 58 tests passing (11 new escalation tests + 47 existing)  
✅ Escalation logic verified (hard failure, quality gate, mixed scenarios)  
✅ Backward compatible (default backend unchanged for manual callers)  
✅ One call site for quarantine recording (invariant held)  
✅ Plist configured for Always Local production use

<!-- marvin:decisions-addressed -->
