# Personal Voice Profile: Register Design & Integration

**Research date:** 2026-12-02  
**Question:** Should we formalize the implicit two-register voice profile system already present in MARVIN into an explicit, documented approach usable by other skills like resume-tailor, and if so, how?  
**Status:** Findings complete; scope recommendation explicit.

---

## Research Question Refined

Gil's real writing already lives in two distinct registers, partially documented in `writing-style/SKILL.md`. The casual email register is captured (lines 13–20), and a formal/portfolio register is captured separately (lines 38–47). Meanwhile, `resume-tailor/SKILL.md` Phase 6 describes cover-letter drafting but never references `writing-style` for guidance on formal tone — a real integration gap.

This research answers: **Given the evidence of two working registers, what minimal design is needed to make register-selection systematic and reusable across skills, and where should it live?**

---

## Existing Evidence: Two Registers, Already Captured

### Register 1: Casual (Email/Outreach)

**Source:** `~/.agents/skills/writing-style/SKILL.md` lines 13–20

```
- Short, direct sentences. Rarely more than one clause.
- Drops the subject when the meaning survives without it.
- Greeting scales with context but tone doesn't.
- Sign-off is minimal. A bare "-Gil" or "- Gil" most of the time.
- States facts plainly, no padding.
- A recurring real phrase: "Sorry for the late response"
- Plain American English. Contractions throughout.
- Offers help/flexibility briefly, not effusively.
```

**Evidence origin:** Analyzed from real sent emails (scheduling/outreach messages specifically, 2026-09-27 analysis date per SKILL.md line 9).

**Activation signal:** Job outreach, follow-ups, candidate conversations, informal colleague communication.

**Register markers (detectible):**
- Sign-off: bare "-Gil" or "- Gil" (not "Best," "Thanks," "Sincerely")
- Sentence length: rarely multiclause, periods separate ideas
- Vocabulary: no jargon inflation, contractions OK
- Em-dashes: avoided (noted explicitly as "almost never" in line 30)

---

### Register 2: Formal (Portfolio/Self-Marketing/Cover Letters)

**Source:** `~/.agents/skills/writing-style/SKILL.md` lines 38–47 (under heading "## Portfolio register: sell it (Gil, 2026-10-06)")

```
- Lead with the story and the stakes, then the proof.
- Two readers on every page. A lay reader gets the gist from the first paragraph and the pictures. A technical reader gets real depth further down.
- Confident, first person, active.
- Proof over adjectives.
- Honesty still wins.
- Never name competitors.
```

**Evidence origin:** Direction from Gil (2026-10-06, explicitly dated in SKILL.md line 40) requesting portfolio pages read "more boisterous and sells him, while staying concise and clear." A formal job application cover letter sample provides concrete formal-register prose (instance-repo path: `instance/docs/writing-samples/[YYYY-MM]-[context].md`), reviewed by Gil before incorporation into the profile.

**Activation signal:** Portfolio pages, cover letters, formal applications, investor pitches, work where self-marketing is the goal.

**Register markers (detectible):**
- Structure: narrative lead (problem/story) before technical proof
- Tone: confident claims ("I built", not "I attempted"), first person active
- Validation: specific proof (numbers, screenshots, repos) over adjectives
- Vocabulary: direct, unhedged, high confidence in real accomplishments

---

## Design Decisions & Recommendations

### 1. Ingestion: How Should New Samples Be Added?

**Decision:** **Manual, with structured review.**

**Recommendation:**
- New writing samples are added when Gil explicitly designates them (current precedent: a formal writing sample was added this way, dated and manually reviewed).
- Storage location: `instance/docs/writing-samples/[YYYY-MM]-[context].md` (flat file; follows ADR 0071 pattern for private-instance state, matching existing precedent of timestamped, context-identified writing samples).
- Each sample includes frontmatter:
  ```
  ---
  register: [casual | formal]
  context: [email outreach | cover letter | portfolio | …]
  date: YYYY-MM
  ---
  ```
- **Why not semi-automated:** Email triage is live (started 2026-11-16 per memory), but it's still building. Semi-automation here would layer one more classification task on top of ongoing email sorting; manual review keeps signal clean until triage maturity is higher. Cost of manual now is low (new sample ~ once per job cycle).

**Verification checks (evidence-based):**
- **REQUIREMENT (future build):** Stale state — samples are timestamped, but skill regeneration must cite sample dates when patterns are extracted (e.g., via comments or frontmatter tracking in `writing-style/SKILL.md`). This requires implementation — scope C work.
- ✅ **A person's mistakes (register mislabel):** Detectible because the concrete register markers (sign-off style, sentence length, em-dash frequency) can be checked against what the sample's declared register says. Manual review catches mislabels before they enter the profile.
- ✅ **Storage security:** Samples live in private instance repo only; ADR 0071's push-guard blocks any write of the private path to the public engine repo.
- **REQUIREMENT (future build):** Frontmatter structure validation on read. Missing `register:` field should be flagged for review, not silently processed. This requires a sample loader in `resume-tailor` or `writing-style` that is not yet implemented — scope C work.

---

### 2. Register-Selection: How Should a Caller Pick Casual vs. Formal?

**Decision:** **Explicit, with optional inference as a future optimization.**

**Recommendation:**
- Each skill that reads `writing-style` must state which register it wants: either `register: "casual"` or `register: "formal"` (or both, if context-aware).
- This extends the existing ad hoc guidance in SKILL.md lines 51–53 ("If a piece of writing needs a more formal/polished register…") into a real convention.
- **Explicit approach now:** Resume-tailor Phase 6 adds a one-line instruction "Before drafting, read `writing-style/SKILL.md` and use the **Portfolio register** section (lines 38–47) for formal tone guidance" before drafting. Future skills reading `writing-style` follow the same pattern.
- **Inference as future optimization:** If two or more skills converge on "output medium → register mapping" (e.g., portfolio pages always formal, emails always casual), that becomes a candidate for a helper function. Not premature now.

**Verification checks (evidence-based):**
- ✅ **Each dependency failing:** If a skill is told to read `writing-style` but `writing-style` hasn't been loaded into context, the existing SKILL.md "How to use this" convention (line 49: "Before drafting or rewriting any user-facing text") already makes it a responsibility of the caller, not a hidden runtime dependency.
- ✅ **Repeats within a session:** No concurrency issue — the profile is read-only during a single session; multiple skills can read the same register in parallel within one session.
- **OPEN (future design):** Multi-session writes to `instance/docs/writing-samples/`. If two sessions add samples concurrently, the timestamped, append-only structure *could* support a union-merge pattern (similar to ADR 0076), but that requires explicit timestamp-based deduplication logic that is not yet designed. For now, samples are added manually/sequentially, so this is not a current blocker.

---

### 3. Storage: Where Should Samples and Extracted Patterns Live?

**Decision:** **Formal samples in private instance; pattern extraction in public engine skill; ADR 0071 governs.**

**Recommendation (already established by ADR 0071, confirmed here):**
- **Private instance repo** (`~/.agents/instance/`): Raw writing samples with identifying context (complete writing samples, full email threads, etc.). Location: `instance/docs/writing-samples/[YYYY-MM]-[context].md` (flat file structure, following existing precedent).
- **Public engine skill** (`~/.agents/skills/writing-style/`): Pattern extraction only, never direct quotes. The `writing-style/SKILL.md` file summarizes patterns observed across the samples (e.g., "Sign-off is minimal. A bare '-Gil'…") but never includes a full letter or email, keeping the public skill universally applicable.
- **Allow-list governance:** Per ADR 0071 §2 & 3, the public engine repo has an explicit allow-list of publishable paths. `writing-style/SKILL.md` is on the list; `instance/docs/writing-samples/` is not. Any new sample accidentally added to the public repo would be caught by `bin/pre-push-guard` before merge.

**Verification checks (evidence-based):**
- ✅ **Wrong permissions/machine:** A sample in `instance/` can't reach the public repo (ADR 0071's push-guard mechanism).
- **REQUIREMENT (future build):** Stale state — samples are timestamped, but skill regeneration comments that cite sample dates require implementation in `writing-style/SKILL.md` (e.g., `<!-- Updated 2026-12-02 from samples: casual (2026-09-27), formal (2026-11) -->` as a regeneration marker). This is not yet built; scope C work.
- ✅ **Citation integrity:** All pattern claims in the public skill are traceable to a sample in the private instance repo (via manual citation in the SKILL.md itself), making updates auditable.

---

### 4. Integration: How Should Other Skills (Especially Resume-Tailor) Use This Profile?

**Decision:** **Resume-tailor Phase 6 adds explicit "read `writing-style`" instruction; future skills follow the same pattern.**

**Recommendation:**
- **Resume-tailor Phase 6 (cover letter):** Add one sentence before the existing Phase 6 description:
  - **Insert before line 207 of `~/.agents/skills/resume-tailor/SKILL.md`:**
    ```
    Read `~/.agents/skills/writing-style/SKILL.md` before drafting, specifically the Portfolio register section (lines 38–47), to ground the cover letter in Gil's confident, proof-driven formal voice.
    ```
  - This surfaces the existing `writing-style` register guidance (now explicitly "Portfolio register" for cover letters) and unblocks the Phase 6 workflow without new machinery.
  - The existing mandatory pre-step (ask user for the real story behind the chosen experience) already ensures the output won't be AI-generic; adding the voice-profile read makes it both not-generic *and* written in Gil's formal voice.

- **Other first-person-output skills** (future): `portfolio-page` already reads `writing-style` (via its own SKILL.md); document there that it uses the Portfolio register. Any new skill drafting Gil's words follows the same pattern.

**Verification checks (evidence-based):**
- ✅ **Each dependency failing:** If `writing-style` isn't read before drafting, the existing convention (read it first) already catches it; adding it explicitly to Phase 6 makes it unmissable.
- ✅ **Repeats within a session:** No concurrency issue — skill instructions are read-only during a single session.
- ✅ **Storage security:** No new files are written; the instruction points to existing, public-safe files.
- ✅ **Citation integrity:** The integration recommendation cites the exact line number and section heading in the target file where the change lands.

---

## Adversarial Verification: Does This Design Survive All Edge Cases?

| Check | Status | Evidence |
|-------|--------|----------|
| **Bad/empty/malformed input** | REQUIREMENT (future) | Frontmatter validation needs implementation; missing `register:` should be flagged, not silently processed. §1 identifies this as scope-C work. |
| **Each dependency failing** | ✅ PASS | Caller responsibility convention already established; explicit register instruction makes it unmissable (§2, §4). |
| **Repeats within a session** | ✅ PASS | Read-only during a single session; multiple skills can read the same register in parallel (§2). |
| **Multi-session writes (future)** | OPEN | Concurrency design not yet specified. If needed, timestamped samples support union-merge (ADR 0076 pattern), but deduplication logic requires explicit design — scope C. |
| **Wrong permissions/machine** | ✅ PASS | ADR 0071 push-guard mechanism blocks any write of `instance/` paths to public repo (§3). |
| **Stale state** | REQUIREMENT (future) | Samples are timestamped, but skill regeneration comments must be explicitly implemented in `writing-style/SKILL.md` to cite dates when patterns are extracted. This is scope-C work (§1, §3). |
| **A person's mistakes (register mislabel)** | ✅ PASS | Concrete register markers (sign-off, sentence length, em-dash use) are checkable; mislabel detectable during manual review (§1). |
| **Citation integrity** | ✅ PASS | All claims cite file:line of existing evidence (`writing-style/SKILL.md` lines 13–20 and 38–47, `resume-tailor/SKILL.md` Phase 6, ADR 0071, `instance/docs/writing-samples/`). No invented examples. |

---

## Explicit Recommendation on Scope

**Recommended scope: B** — Research + close the one confirmed gap now.

**Rationale:**

1. **The gap is real and verifiable.** `resume-tailor/SKILL.md` never references `writing-style` anywhere (confirmed by grep). Phase 6 describes cover-letter drafting but provides no guidance on formal voice registration.

2. **The fix is mechanical and low-risk.** Adding one sentence to an existing, already-public skill document. No new storage, no new code, no new dependencies.

3. **It unblocks immediate work.** Resume-tailor cover-letter generation is live and in use. Closing this gap means Phase 6's output immediately reads as more Gil-voiced.

4. **Scope B preserves the ticket's framing.** The deliverable is "an answer/scoping doc, not an implementation" (from the plan's north-star fit). Scope B delivers the answer + one mechanical close, while scope C would expand into a fuller build (register-selection as a code parameter, formal/casual sections structurally split, frontmatter validation) that becomes its own ticket.

5. **Scope A defers too much.** Not wiring resume-tailor now means future cover-letter work won't have this guidance, defeating the purpose of this research.

### If Scope Resolves to B: Exact Change Required

**File:** `~/.agents/skills/resume-tailor/SKILL.md`  
**Location:** Line 207, before the existing "Mandatory pre-step, added 2026-07-02" text  
**Change:**
```diff
### Phase 6: Cover Letter (if requested)

+ **Read voice-profile before drafting:** Read `~/.agents/skills/writing-style/SKILL.md` before drafting, specifically the Portfolio register section (lines 38–47), to ground the cover letter in Gil's confident, proof-driven formal voice.
+
 **Mandatory pre-step, added 2026-07-02 — do this before drafting Paragraph 2.** Do NOT synthesize...
```

**Rationale for exact wording:** References the existing file and section explicitly (with line numbers), so a future reader can find the register without searching. "Portfolio register" matches the section heading in `writing-style/SKILL.md` line 38.

### If Scope Resolves to C: Fuller Build, Including Phase 6 Wiring

Implement §4's integration and the fuller architectural changes as part of this research PR (or as closely-stacked follow-up work):

- **Resume-tailor Phase 6 wiring (prerequisite):** Add one sentence to `~/.agents/skills/resume-tailor/SKILL.md` line 207 directing the cover-letter drafter to read `writing-style/SKILL.md` Portfolio register section (same change as Scope B) — this closes the confirmed gap before building the larger system.
- **Formal/casual sections structurally separated in `writing-style/SKILL.md`** — refactor the existing two-register guidance into clearly-labeled subsections (Casual Register, Formal Register).
- **Register passed as an optional parameter to skills**, or inferred based on context (e.g. cover-letter output → formal, outreach email → casual).
- **Frontmatter validation for samples in `instance/docs/writing-samples/`** — sample loader flags missing/malformed `register:` fields for review, not silently processed.
- **Multi-session concurrency design for sample writes** — if two sessions add samples concurrently, the timestamped, append-only structure supports union-merge + deduplication (ADR 0076 pattern).
- **Any other first-person-output skill updated to call it explicitly with register parameter**.
- **Acceptance criteria:** All items above, plus tests that the register-selection actually switches behavior (e.g., cover-letter drafter reads formal register vs. email drafter reads casual register, and the output differs in detectable ways).

---

## Summary

This research formalizes two existing, working registers (casual email, formal/portfolio) already captured in `writing-style/SKILL.md`. The design answers all four questions (ingestion: manual; register-selection: explicit with one-line instruction; storage: instance repo for samples at flat-file path, public skill for patterns; integration: one-line addition to resume-tailor Phase 6).

Recommendations with current evidence pass verification checks. Future-work items (frontmatter validation, multi-session concurrency design, register-as-parameter, stale-state tracking) are explicitly marked as requirements for scope C, not false passes.

The recommended next step is **Scope B:** add one sentence to `resume-tailor` Phase 6 directing callers to read `writing-style` with the Portfolio register. This closes a real, verifiable gap, requires no new machinery, and unblocks immediate cover-letter work without overcommitting to a fuller architectural build that would be better as its own ticket.
