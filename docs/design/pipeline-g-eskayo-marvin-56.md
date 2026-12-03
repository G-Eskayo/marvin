## North-star fit

**Reuses, no new infrastructure:**
- `skills/writing-style/SKILL.md` (existing file, unchanged) — its "Portfolio register: sell it" section (lines 38–47) and the register-switching note in "How to use this" (lines 49–53) already answer most of this spike's design questions; nothing new needs to be built for register content itself.
- `skills/resume-tailor/SKILL.md` Phase 6 (lines 207–245, existing cover-letter flow) — read fresh this pass. Confirmed the integration gap claimed in memory is real: Phase 6 never references `writing-style` anywhere.
- The existing dated research-doc pattern (`docs/research/*.md`, e.g. `local-models-review-2026-11-11.md`): bottom-line, confidence tiers from `skills/research/epistemic-framework.md` (Established/Contested/Speculative/Unknown), numbered sources — reused verbatim, no new doc format invented.
- `docs/agents/decisions-format.md` and its existing validator (`lib/decisions_check.py`, `dashboard/webhook-server/decisions_cli.js`) — reused for the owner's scope choice, not reinvented.
- ADR 0071 (public engine / private instance split) — already governs where this topic's real content lives: patterns in the public `writing-style/SKILL.md`, raw samples in the private instance repo (not this worktree). No change needed there; it already complies.

**Why this is the simplest sufficient plan:** the issue is labeled `research-spike` ("Investigate/scope only — no implementation expected") and its body says the deliverable is "an answer/scoping doc, not an implementation." Every design question it raises (ingestion, register-selection, storage, integration) is already answered by how the two skill files are *currently written* — the only genuine gap found is one missing sentence in `resume-tailor/SKILL.md`. A prior comment on this ticket says an "automated implementation" attempt failed code review ("must-fix issues"); the most likely explanation, given how trivial the real gap is, is that the previous attempt built code/schema beyond what a research spike should touch. This plan corrects that: **no file edits in this ticket** — it closes with the doc, cited evidence, and a Decisions section, matching CONTEXT.md's own "plan PR with nothing to merge → Send answers" pattern. Whichever scope Gil picks gets executed by the existing owner-decisions follow-up mechanism (`lib/owner_decisions.py`), not inline here.

**Resources:** spends one read-and-write pass (doc + decision); saves the cost of re-deriving this research a third time (it was already redone once after the first attempt's memory/doc were lost when that attempt's worktree never merged) and saves every future cover-letter draft from silently skipping voice-register guidance.

**Phone-OS direction:** not applicable — this is a personal-voice/content-quality improvement to one skill, not an OS-shaped capability.

**More capable or more passive:** more capable. The finding keeps register selection **explicit** (the caller states the register; MARVIN doesn't auto-guess it), preserving Gil's own judgment over his voice rather than automating it away.

## Verification checks (no code in this ticket → adversarial checks on the deliverable itself)

This ticket is documentation-only; there is no code path to unit-test, and the issue has no "How we'll try to break it" section. The checks below are the adversarial equivalent, applied to the research doc and the Decisions block:

1. **Fabricated/stale evidence** — every claim must cite a real file+line re-read *this pass* (not trusted from memory). Memory's own prior citation (`docs/research/personal-voice-profile-2026-12-02.md` "within the ticket worktree") is already proven stale — that file doesn't exist in this fresh worktree. Doc must not repeat that citation as if verified.
2. **Unreachable dependency** — the private instance repo (where real samples live, per ADR 0071) isn't checked out in this engine-repo worktree. Doc must name which sample paths (e.g. a private cover-letter sample) it could **not** directly verify, rather than asserting them as confirmed fact.
3. **Conflicting samples** — casual vs. formal register diverge on purpose (sign-off, sentence length). Doc calls this out explicitly as two registers, not averaged into one.
4. **Empty corpus** — if a register has no real samples on file, doc marks that finding "Unknown," never invents one.
5. **Malformed/huge future input** — a new writing sample that's oversized or mixed-language: doc notes that manual-only ingestion (already the current design) sidesteps needing an auto-parser for this, as a stated limitation, not a silent assumption.
6. **Dependency disabled** — `resume-tailor`'s `[GATE]` (`check_enabled.py`) could be off. Any recommended pointer text must live inside Phase 6 (after the gate already passed), so it has zero effect when the skill is disabled.
7. **Repeats** — this exact spike was already attempted once (comment: failed verification, back to queue). Task list below updates/replaces the existing memory entry rather than creating a duplicate.
8. **Wrong repo / leak risk** — the recommendation must only ever name the *public* `writing-style/SKILL.md` section; it must never place a private instance path or personal sample text into this public-repo PR (ADR 0071 guard).
9. **A person's mistake — malformed Decisions block** — validated against the existing parser (`lib/decisions_check.py`) before the PR is opened, so `bin/gh` doesn't refuse it with `DECISIONS_NOT_ASKABLE`/`DECISIONS_UNPARSED`.
10. **Outward-facing attack surface** — N/A, explicitly: this touches only internal skill-instruction files MARVIN reads itself; nothing is exposed to outside input.

## Decisions
<!-- marvin:decisions -->
### scope: Which scope should this research spike recommend?
- [ ] A: Document only — the two-register split is already adequate as written; no follow-up ticket
- [ ] B: Document + file one follow-up ticket to add a single pointer sentence in `resume-tailor/SKILL.md` Phase 6 to `writing-style/SKILL.md`'s "Portfolio register: sell it" section (recommended)
- [ ] C: Document + file one follow-up ticket for a fuller redesign (register-as-parameter, explicit formal/casual section split, frontmatter validation)

## Task List

1. Re-verify current contents of `skills/writing-style/SKILL.md` and `skills/resume-tailor/SKILL.md` at implementation time (files already read fresh this planning pass; re-confirm line numbers haven't shifted before citing them).
2. Write `docs/research/personal-voice-profile-2026-12-02.md`, following the existing research-doc pattern (bottom line → confidence tiers → numbered, file+line-cited sources), covering: the two registers found (casual/email vs. formal/portfolio) with citations; the four design questions (ingestion: manual-only; register-selection: explicit; storage: already ADR-0071-compliant, no change; integration: gap confirmed in `resume-tailor` Phase 6) each with citations; and an explicit recommendation (Scope B).
3. Draft the Decisions section above into the PR body; run it through the existing `lib/decisions_check.py` validator before opening the PR to catch any parse error.
4. Supersede the existing stale memory entry `project-personal-voice-profile.md` (fix its dangling reference to the non-existent prior research-doc path; point it at the new doc's real location) — a memory-repo housekeeping edit, outside this PR's diff.
5. Open the PR against `G-Eskayo/marvin` `main`: research doc + Decisions section only, no skill-file edits, titled to reflect "research spike, no build," with "Closes #56."
6. Do not pre-build the Scope B/C edit in this PR — whichever scope Gil picks is executed by the existing owner-decisions follow-up-ticket mechanism (`lib/owner_decisions.py`), consistent with this ticket's own "no implementation expected" framing and avoiding the overreach that likely caused the prior attempt's failed code review.