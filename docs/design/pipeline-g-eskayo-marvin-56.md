## North-star fit

**Reuses before adding anything new:**
- `~/.agents/skills/writing-style/SKILL.md` — this *is* an existing, partial personal-voice-profile: a casual-register profile derived from Gil's real sent emails (2026-09-27), already wired into `portfolio-page`'s `SKILL.md` as a consumer. It already has a one-paragraph stab at register-switching ("If a piece of writing needs a more formal/polished register…") — exactly the thing this ticket asks to design properly.
- `~/.agents/skills/resume-tailor/SKILL.md` Phase 6 (cover-letter drafting) — the ticket names this as the integration target. Confirmed by grep: `resume-tailor` never references `writing-style` anywhere in its skill files. That's a real, verifiable gap, not a guess.
- `docs/adr/0071-public-engine-private-instance.md` — already governs exactly the storage split this ticket calls "storage, not yet designed": personal writing samples with identifying info live in the private instance repo (`instance/docs/writing-samples/`), while the public engine skill (`writing-style`) only ever holds pattern extraction, never quotes. A formal-register writing sample is already sitting there, reviewed and dated.
- `docs/research/*.md` + `~/.claude/projects/.../memory` — the format this repo already uses for a closed research-spike deliverable (precedent: #51's vectorstore spike produced a sourced `docs/research/*.md` doc + a memory entry + an explicit recommendation, no speculative code beyond what the question genuinely required).

**Why this is the simplest sufficient approach:** the open questions (ingestion, register-selection, storage, integration) are about textual/design choices, not runtime behavior — unlike #51's vectorstore spike (which needed measured latency numbers from a real harness), this question is answerable by close-reading and citing the two real writing samples MARVIN already has: the casual email corpus distilled into `writing-style` and a formal, human-reviewed writing sample. Building a style-classifier script to "prove" two samples are in different registers would be machinery serving the system's own complexity (Watts check fails) when direct citation of both documents already gives cited, non-speculative evidence.

**Resources:** spends no new build budget — no new dependencies, no new service, no benchmark harness. Output is one markdown research doc + one memory entry, built from files already read into context this session.

**Phone-OS direction:** a durable voice profile is a building block future surfaces (Mobile Chat/Voice, marvin-voice's dictation cleanup) would eventually want — but per the ticket's own framing ("the deliverable is an answer/scoping doc, not an implementation"), actually wiring those is out of this spike's scope; the doc will say so explicitly in its recommendation.

**User capability:** this preserves Gil's own writing as the reference material a drafting skill checks itself against (same pattern `writing-style` already uses) — it doesn't replace his judgment or voice, it keeps future AI-drafted first-person text closer to how he'd actually say it.

## Tests I will write first

The ticket has no "How we'll try to break it" section (research-spike tickets in this repo never do — checked #51, #58 as precedent), and the deliverable is a documentation artifact, not application code — no unit tests apply, and none would be meaningful theater. Per ADR 0063's spirit, I'll instead list the adversarial checks the *research doc's own claims and recommendations* must survive before I'd call the acceptance criteria met:

1. **Bad/empty/malformed input:** doc must address what happens when a future writing sample is too short, unattributed, or ambiguous in register — not just the clean two-sample case I have today.
2. **Each dependency failing:** if `resume-tailor` is told to check a voice profile that hasn't been read yet (skill not loaded), the doc's integration recommendation must degrade safely (current `writing-style` "how to use this" convention: read it before drafting, not a hard runtime dependency) — not silently produce generic prose with no signal that the check was skipped.
3. **Repeats/concurrency:** two sessions adding writing samples to the same profile at once — doc must recommend the same append/union pattern already adopted repo-wide for exactly this failure mode (ADR 0076's union-merge convention), not invent a new one.
4. **Wrong permissions/machine:** the storage recommendation must not let a private, identifying writing sample leak into the public engine repo — verified against ADR 0071's existing allow-list/push-guard mechanism (`bin/pre-push-guard`), which already exists to catch exactly this.
5. **Stale state:** `writing-style` already calls itself "a living profile, not a finished spec" — the doc must say how/when re-analysis is triggered as new samples arrive, not treat today's 2-sample snapshot as permanent.
6. **A person's mistakes:** Gil mislabels a sample's register (pastes a casual email and calls it "formal") — the doc's register-selection design must be checkable against the concrete markers already identified (sign-off style, sentence length, em-dash use), not purely vibes-based, so a mislabel is at least detectable.
7. **Citation integrity (the doc's own "tests try to break it"):** every claim in the research doc must cite a real file:line that exists at commit time (`writing-style/SKILL.md`, `resume-tailor/SKILL.md`, formal writing samples in `instance/docs/writing-samples/`, ADR 0071) — no speculative or invented examples, matching the acceptance criterion "cited evidence, not speculation" literally.

I will verify each of these against the actual doc content before considering the ticket done, the same way a code change is checked against its tests.

## Decisions
<!-- marvin:decisions -->
### scope: How far should this ticket go beyond the research doc?
- [ ] A: Research only — produce the research doc + memory entry with recommendations; any build (code/wiring changes) becomes a separate follow-up ticket.
- [ ] B: Research, plus close the one confirmed gap now — wire `resume-tailor`'s Phase 6 to explicitly read `writing-style` before drafting (a one-line addition to an existing, already-public skill; no new storage/ingestion mechanism).
- [ ] C: Research, plus a fuller build now — formalize register-selection as an explicit parameter in `writing-style`, split casual/formal sections structurally, and wire both `resume-tailor` and any other first-person-output skill.

### register-selection: How should a caller pick casual vs. formal register going forward?
- [ ] A: Explicit — each consumer skill states which register it wants when it reads the profile (extends the existing ad hoc guidance in `writing-style`'s "How to use this" section into a real convention).
- [ ] B: Inferred — `writing-style` infers register from the output's destination/context (e.g. cover letter → formal, outreach email → casual) without the caller stating it.

### ingestion: How should new writing samples get added to the profile over time?
- [ ] A: Manual only — Gil points to or pastes a new sample and asks for the profile to be updated (matches today's actual precedent: a formal writing sample was added this way).
- [ ] B: Semi-automated — surface candidate sent items from the in-progress email-triage/sorting work as voice-profile review candidates on some cadence.

## Task List

1. Read every file already identified as evidence in full (done this session): `writing-style/SKILL.md`, `resume-tailor/SKILL.md` + `docs/design.md`, formal writing samples in `instance/docs/writing-samples/`, `docs/adr/0071-public-engine-private-instance.md`.
2. Write `docs/research/personal-voice-profile-2026-12-02.md`: state the research question, cite the two existing registers with file:line evidence, answer all four open design questions (ingestion, register-selection, storage, integration) with recommendations, and run each recommendation through the verification checks above.
3. In the same doc, write the "Explicit recommendation on whether/how to proceed to a real build" section, keyed to whichever `scope` decision Gil answers (A/B/C above); if B or C, name the exact file/line to change.
4. Confirm the doc satisfies the ticket's three acceptance-criteria checkboxes literally (evidence cited, findings written up, recommendation explicit) before finishing.
5. Write a memory entry (`type: project`) under `/Users/gileskayo/.claude/projects/-Users-gileskayo/memory/` summarizing the findings and linking `[[marvin-voice-structure-pass-implementation]]`-style to `writing-style`/`resume-tailor`, and add its one-line pointer to `MEMORY.md`.
6. If `scope` resolves to B: make the one-line `resume-tailor` Phase 6 edit (read `writing-style` before drafting the cover letter), in this same PR, as a mechanical, low-risk doc-reference addition — no new tests needed since it adds no executable logic, only a skill-reading instruction.
7. If `scope` resolves to C: stop here and file the fuller build as its own `ready-for-agent` ticket instead of absorbing it into this research-spike PR (keeps the spike's deliverable small and reviewable, per the ticket's own "deliverable is an answer/scoping doc" framing).
8. Open the PR with `Closes #56`, the Decisions block above (unanswered, for Gil to resolve), and `marvin-show` the research doc for his review.