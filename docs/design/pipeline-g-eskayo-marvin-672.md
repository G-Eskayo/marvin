## Plan for G-Eskayo/marvin#672

**Key finding before anything else:** this ticket's own "What to build" section is explicit — *"In the MARVIN Voice add-on repo (private), not this public engine. This ticket tracks it on MARVIN's board."* That line was added 2026-11-12 after the owner's answer on #1293, replacing the original scope. I confirmed independently:

- ADR 0072 (`docs/adr/0072-paid-add-ons-live-in-private-repos.md`): paid add-ons (MARVIN Voice is one, per memory `project-marvin-voice.md`) live only in their own private repos and "never enter the engine."
- This worktree is `G-Eskayo/marvin` (the public engine). It has no `marvin-voice` or add-on-loader code, and `gh repo list`/filesystem lookups for the private add-on repo were blocked by sandboxing in this session — consistent with that repo being outside this checkout's reach, not something I can grep my way around.
- The blocking dependency, #670 (voice endpoint), is already closed and its code lives here (`dashboard/mobile-backend/voice_endpoints.js`, `voice_api.js`), confirming the public-engine half of ADR 0075 is done and the remainder (wake word, Pipecat loop, barge-in, HomePod playback) is deliberately the private add-on's job.

So there is no file in this repository that "What to build" or the acceptance criteria point at. Implementing the Mac voice loop here would contradict a recorded decision (ADR 0072) rather than satisfy the ticket.

### North-star fit
- **Reuse before adding:** the one thing this repo already supplies and that the add-on must call is the voice endpoint (`dashboard/mobile-backend/voice_endpoints.js`), built for #670. Nothing else here applies.
- **Simplest sufficient approach:** doing nothing further in this repo *is* the simplest sufficient approach — inventing engine-side scaffolding for a private add-on's feature would violate ADR 0072 and create code to delete later.
- **Resource cost:** near zero tokens/compute spent here beyond this plan; the real cost sits in the private repo's own pipeline run.
- **Capability:** flagging the mismatch now, rather than quietly building something wrong, is what keeps the owner in control of where the loop actually lives.

### Decisions
None are mine to make — the ticket already carries its own, still open, and they belong in the add-on repo's PR, not this one:

<!-- marvin:decisions -->
### stt-engine: Which speech-to-text does the Mac loop use?
- [ ] Apple on-device recognition (already proven via Seal Speak)
- [ ] faster-whisper (portable to the future Kali/Linux node)

### mic-source: How does the loop hear on a mic-less machine?
- [ ] USB/Bluetooth conference mic for the Mini
- [ ] Run the loop on the MacBook only (has a mic), Mini stays the brain
- [ ] iPhone/iPad as the Mini's microphone

### voice-choice: Which Kokoro voice (plus the new Qwen3-TTS clone option, 2026-11-30)?
- [ ] Kokoro British male (JARVIS-like), stock default
- [ ] Pick from attached Kokoro samples
- [ ] Qwen3-TTS cloned voice (consent-gated, per 2026-11-30 owner note)

These were already open in the ticket; I'm not answering them, just carrying them forward since they gate the real build.

### Tests (would apply to the add-on repo's implementation, not this one)
Per "How we'll try to break it" plus the 2026-11-30 lessons and the misuse categories required by this ticket's instructions:
1. False wake triggered by TV/ambient audio — must not trigger a turn.
2. Barge-in mid-sentence — MARVIN stops and listens within the latency budget.
3. MARVIN-initiated interruption of the owner (2026-10-26 addition) — fires only under the (yet-to-be-grilled) turn-taking rules, never mid-owner-sentence.
4. AirPlay target (HomePod) disappearing mid-playback — falls back to Mac speaker, no crash/hang.
5. No mic present — says what's missing instead of silently failing.
6. Filler words/pauses ("um", "uh") — smart-turn must treat as "still talking," not end-of-turn.
7. Breathing/background noise — must not register as interruption.
8. Long replies — read aloud in full, streamed in chunks, never truncated.
9. Screen/Thread update during a long conversation — stays live, not stale.
10. Side-effect actions requested by voice — never execute on voice alone; confirmation must go to the phone (Face ID gate, ADR 0043), including when the add-on is offline from the phone backend (dependency failure case).
11. Repeated/overlapping wake-word triggers (concurrency) — second trigger during an active turn doesn't spawn a second session.
12. Simulated audio first (noise mixes, synthetic fillers, recorded clips) before any real-device test, per the 2026-11-30 owner note.

## Task List
TOO_VAGUE: not because the ticket is unclear — it's unusually explicit — but because its own "What to build" section places all implementation in a private repo (`MARVIN Voice` add-on) that this worktree, checked out from the public `G-Eskayo/marvin` engine, cannot reach or modify (confirmed against ADR 0072). There is no file in this repository that the acceptance criteria point at, so any numbered implementation steps I wrote here would be fictitious work against the wrong codebase. The concrete next step is for the owner or an agent with access to the private MARVIN Voice add-on repo to pick up this ticket there; nothing in `G-Eskayo/marvin` needs to change for #672.