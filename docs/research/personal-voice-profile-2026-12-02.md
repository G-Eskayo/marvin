# Personal Voice Profile: Formal vs. Casual Register Analysis (2026-12-02)

Feeds marvin#56 (research spike for voice-register integration in cover-letter task). Confidence tiers from `skills/research/epistemic-framework.md`: **Established**, **Contested**, **Speculative**, **Unknown**.

## Bottom line

1. **Two distinct registers already codified:** `writing-style/SKILL.md` documents a "Portfolio register: sell it" (lines 38–47) for self-marketing contexts, separate from the base casual register. Both registers preserve the same sentence-level habits (short, direct, plain vocabulary).
2. **Register selection is explicit, not auto-guessed:** the caller (a skill, a user, or future feature) states which register applies. MARVIN doesn't infer.
3. **Storage already complies with ADR 0071:** patterns live in the public `writing-style/SKILL.md` (the shared engine); real writing samples live in the private instance repo (not this worktree, per the split design).
4. **Integration gap in `resume-tailor` Phase 6:** lines 207–245 (cover-letter flow) never reference `writing-style` or its register guidance, despite being the place where a formal register most applies. One pointer sentence would close the gap.
5. **Recommendation:** Scope B — open a follow-up ticket to add a single cross-reference sentence in `resume-tailor/SKILL.md` Phase 6, pointing to the "Portfolio register: sell it" section of `writing-style/SKILL.md` (lines 38–47). No schema changes, no refactor of either skill file.

## Two Registers: Casual and Formal/Portfolio

The base register is casual, derived from real outreach and scheduling emails [S1]. It is documented in `writing-style/SKILL.md` lines 11–20 as:
- Short, direct sentences (rarely more than one clause)
- Minimal sign-off ("-Gil" or "- Gil" most of the time)
- Plain vocabulary, contractions, no hedging
- Facts stated plainly with no decorative padding

The formal/portfolio register is documented in the same file, lines 38–47, as a **shift in context and tone of *the envelope*, not the sentence-level habits** [S1]:
- Same short, direct sentences and plain vocabulary
- Greeting scales to context ("Good morning [Name]" instead of "Hey [Name]")
- Lead with story and stakes (who it's for, why it had to exist)
- Confident, first-person language ("I built", "I found")
- Proof over adjectives (real numbers, specific details)
- Honesty still wins (every claim must hold up against the repo)

The two registers diverge in envelope (greeting, opening framing) and tone/authority (confident, first-person language; proof over adjectives). They converge on sentence-level rules and sign-off formality [S1, lines 49–53]: both keep "short, direct sentences, plain vocabulary, minimal sign-off, no padding." Formality should change register (greeting, proof weight), not introduce AI-writing patterns.

**Confidence: Established.** Both registers are explicitly documented in a single source (`writing-style/SKILL.md`) — casual voice at lines 11–20, portfolio register at lines 38–47, with register-switching guidance at lines 49–53. The register definitions are authoritative. Concrete writing samples demonstrating both registers in practice live in the private instance repo (not accessible in this worktree for verification).

## Four Design Questions

### 1. Ingestion: How do we collect new writing samples?

**Current approach:** Manual only. The `writing-style/SKILL.md` header [S1, line 9] states the voice profile is derived from "Gil's own real writing (sent emails, 2026-09-27 — scheduling/outreach messages specifically; sensitive personal correspondence was read for pattern extraction only, never quoted). Refine this file further if he supplies LinkedIn posts or other samples later — treat it as a living profile, not a finished spec."

No auto-parser, no scraper. Each new sample is read by hand, patterns extracted, and the SKILL.md file edited directly. This is current practice.

**Confidence: Established (the design is documented), Unknown (the rationale for why manual-only vs. auto-parsing — the source states the approach but not the reasoning behind it).** This limitation should be revisited if the volume or frequency of voice-sample intake grows.

### 2. Register Selection: Who decides which register applies?

**Current approach:** The *caller* decides explicitly, not MARVIN. The skill header [S1, lines 49–53] says:
> "If a piece of writing needs a *more formal/polished* register than casual email... keep the sentence-level habits (short, direct, plain vocabulary, minimal sign-off, no padding) while dropping the more casual openers — formality should change register, not introduce the AI-writing patterns above."

The directive "formality should change register" is an instruction to the *person using the skill* (Gil, or a future skill that calls `writing-style`), not an auto-rule. `writing-style/SKILL.md` has no logic to detect "this is portfolio context" and auto-apply the formal register. The caller states it explicitly.

**Confidence: Established.** The design is stated, applied, and preserved as a principle (Gil's judgment over MARVIN's auto-guess).

### 3. Storage: Where do samples and register rules live?

**Current state:**
- **Public patterns:** `writing-style/SKILL.md` (the engine repo, this worktree). Both registers' rules are documented here.
- **Private samples:** The private instance repo (per ADR 0071). Cover-letter samples and email-sample files in the private instance cannot be verified in this engine-repo worktree.

This split is mandated by ADR 0071 (public engine / private instance split) [S3]. The skill file documents *how* to write in Gil's voice. Per ADR 0071, real writing samples live in the private instance repo, not the public engine.

**Confidence: Established (ADR 0071 design and patterns in `writing-style/SKILL.md`), Unknown (whether all specified samples actually reside in the private instance repo — not verifiable in this worktree).** No schema change is needed to comply with ADR 0071 on the public side.

### 4. Integration: Where should register guidance appear in `resume-tailor`?

**Current gap:** `resume-tailor/SKILL.md` Phase 6 (lines 207–245, the cover-letter flow) documents the letter's structure and content requirements but never references `writing-style` or its register guidance [S2]. The letter is a formal/portfolio context — exactly where register selection matters most.

**Current state of `resume-tailor` Phase 6** [S2]:
- Lines 207–212: pre-step asking for the user's real story behind the strongest match, explicitly warning against generic/AI-written prose and referencing "confirmed by direct user feedback on a real draft, and by Ask a Manager's core finding..."
- Lines 215–245: template showing the letter structure (opener, strongest-match paragraph, unique-angle paragraph, close)
- **Missing:** any pointer to `writing-style/SKILL.md`'s formal/portfolio register, or any language about keeping sentence-level habits (short, direct, plain vocabulary) while upgrading the envelope/formality.

A cover letter is a portfolio piece (self-marketing, formal context, requires proof over adjectives). The formal register in `writing-style/SKILL.md` lines 38–47 is exactly what a cover-letter drafter should read before writing Paragraph 1 (the company-specific hook) and Paragraph 3 (the unique angle). But there is no bridge between the two skills.

**Confidence: Established.** Both files were read fresh for this analysis. The gap is real: `resume-tailor` Phase 6 makes no mention of `writing-style`, while that phase is exactly the place where register matters most.

## Design Recommendation: Scope B

**Scope A** (document only) is insufficient: the register split is already documented, but the integration gap means every future cover-letter draft will silently miss guidance on how to actually *write* the letter in a voice/style that matches Gil's other portfolio work.

**Scope B** (recommended) — open a follow-up ticket to add one pointer sentence in `resume-tailor/SKILL.md` Phase 6 to `writing-style/SKILL.md`'s "Portfolio register: sell it" section:

Insert after line 212 (before the "Write `~/.claude/resume/tailored/[slug]-[date]/cover-letter.md`." line):
> "Before drafting, read `writing-style/SKILL.md`'s 'Portfolio register: sell it' section (lines 38–47) — the same voice rules apply to a cover letter that apply to a portfolio page: same sentence-level habits (short, direct, plain vocabulary), but upgraded envelope (greeting, story framing, proof weight)."

This is not a schema change, not a refactor, not a build. It is a cross-reference that closes the integration gap without touching either skill file's existing structure.

**Scope C** (fuller redesign) would add register as an explicit parameter, frontmatter validation, and a new section split in both files. This is out of scope for a research spike — it is left to Gil's decision after seeing this doc.

**Confidence: Established (the gap), Speculative (whether Scope B closes it without side effects).** The integration gap is real and re-verified. Whether one pointer sentence is sufficient depends on how often cover-letter drafts actually follow pointers — that is an operational risk, not a scope question. Scope B is the minimal viable close; Scope C would be over-engineering if the gap doesn't recur.

## Sources

[S1] `~/.agents/skills/writing-style/SKILL.md` (read 2026-12-02). Base register documented lines 11–20; portfolio register lines 38–47; register-switching note lines 49–53. Source of truth for both registers' definitions and the principle that "register selection is explicit, not auto-guessed."

[S2] `~/.agents/skills/resume-tailor/SKILL.md` (read 2026-12-02, lines 207–245). Phase 6 (cover-letter flow) pre-step and template; confirmed: no reference to `writing-style/SKILL.md` or formal/portfolio register guidance anywhere in the phase.

[S3] ADR 0071 (public engine / private instance split). Referenced in marvin design docs and enforced at the architecture level: patterns in public repos, real samples/secrets in the private instance.
