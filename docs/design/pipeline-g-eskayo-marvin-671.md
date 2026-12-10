## North-star fit

**Reuses:** the `/voice` contract already shipped in `dashboard/mobile-backend/voice_api.js` (#670, merged) — the Siri doorway is purely a *caller* of that endpoint, not new backend logic. The README's existing `## Voice endpoint (ADR 0075)` section in `dashboard/mobile-backend/README.md:284-356` is the place to extend, matching its existing subsection style. `voice_endpoints.js`'s small-JSON-config pattern (`~/.claude/voice-endpoints.json`, `DEFAULT_ENDPOINTS_PATH`) is the model for how a per-install configurable value (the Mini's Tailscale address) should be surfaced, so a default-build user's Shortcut isn't hardwired to Gil's own network. `dashboard/test/voice_router.test.js`'s vitest style is the model for any new automated tests. **No existing pattern covers authoring an Apple Shortcut** — nothing in this repo builds, signs, or validates a `.shortcut` file; this part is genuinely new, and Apple provides no supported way to construct one headlessly (the `shortcuts` CLI only runs/signs/lists *existing* shortcuts — it cannot author the action graph).

**Simplest sufficient approach:** don't reverse-engineer the undocumented `WFWorkflow` plist format from scratch (high risk of an artifact nobody can verify works, since this agent has no device or GUI to test it against). Instead: write the exact action-by-action build spec precisely enough that building it in the Shortcuts GUI is mechanical and reproducible, build it once on a real device, export/sign it, and commit the exported `.shortcut` file as the checked-in source of truth, with a validator script that checks its plist content against the contract's invariants. This is the GUI-build option in the Decision below.

**Resources:** near-zero ongoing compute — one HTTP round trip per turn to the already-running Mini voice endpoint; the only new "build" cost is one-time, by hand, on a real iPhone/Mac. **Phone-OS direction:** direct hit — this is the literal "Hey Siri, MARVIN" doorway the OS vision names. **User capability:** more capable, not more passive — it hands HomePod/Watch/CarPlay voice access to MARVIN's full Thread instead of leaving Gil boxed into Siri's own answers; it doesn't remove any judgment he currently exercises.

## Status check against the ticket's stated dependency

The ticket says "Depends on #651 ... so the HomePods are known to work." **#651 is still open** (root-experiment phase, hardware, unbuilt). But the owner's own comments on #651 already resolve this for *this* ticket specifically:
- **2026-11-11:** "Keep the HomePod voice round trip for the 12-07 demo (Shortcut → Tailscale → AirPlay reply)."
- **2026-11-20:** root one HomePod, keep the other stock, "so the Siri doorway (#671) still works."

So #671's round trip is explicitly the *stock, non-rooted* path (Personal Requests → Shortcut → Tailscale → AirPlay reply), which doesn't require the root experiment to finish. The Apple TV model is confirmed (Apple TV HD, A1625), and both HomePods are confirmed 1st-gen and reachable. I'm treating the dependency as satisfied for this scope and proceeding — flagging it rather than guessing silently, since #651 itself is not formally closed.

## Decisions
<!-- marvin:decisions -->
### shortcut-authoring: How do we produce the actual `.shortcut` file?
- [ ] A: Build it once in the Shortcuts GUI (on the iPhone or Mac mini) from a precise written spec I author, export/sign it, and commit the exported file as the checked-in source of truth. Future edits require redoing this by hand, but it's guaranteed to actually import and run.
- [ ] B: Hand-author the `WFWorkflow` plist directly in a generator script, versioned from a JSON spec, re-buildable without a device. Cheaper to maintain long-term, but the format is undocumented/reverse-engineered and nobody can confirm it imports correctly without a real device anyway — real risk of shipping a broken artifact.
- [ ] C: Both — build via GUI first (A) to get a proven, demo-ready artifact now, then reverse-engineer it into a generator (B) once we have one known-good plist to diff against.

### install-link: Who generates and hosts the iCloud share link?
- [ ] A: Gil generates it by hand from his own device (Shortcuts app → Share → Copy iCloud Link) once the shortcut is built, and pastes it into the README/portfolio. This is a one-time manual step no agent can do headlessly (requires his iCloud account).
- [ ] B: Same as A, but also published on the public portfolio page, not just the README.

## Tests I'll write first

The ticket has no "How we'll try to break it" section, so this follows the default misuse checklist, mapped onto what's actually automatable (the generator/validator and its helper logic) versus what can only be verified on a real device (listed separately below, since no code change can make Siri or a HomePod exist in a test runner).

**Automated (vitest, alongside `dashboard/test/`):**
1. Malformed/missing spec field → generator fails loudly, never emits a broken or half-built plist.
2. "Not reachable" branch speaks the exact contract copy ("MARVIN's Mac mini isn't answering") and is wired only to a true network failure (DNS/connect/timeout) — never to a successful HTTP response, even an error one (400/403/413/500), since `voice_api.js` already returns a `speech` field for those; conflating the two is the bug the ticket explicitly warns against ("must never let Siri's own answer slip in").
3. Every JSON error response (400/403/413/500) is spoken from its `speech` field, not swallowed or replaced by the generic "isn't answering" message. Covers the 403 "unknown device" / "not allowlisted" case (wrong permissions) and the 413 "too long" case (huge input).
4. Huge/malformed dictation text: the spec never pre-truncates or pre-validates past what the server already enforces (`MAX_TEXT_CHARS`, `MAX_BODY_BYTES`) — it just forwards and speaks whatever `speech` comes back.
5. Stop-condition matcher: `"that's all"` (case-insensitive, trailing punctuation) stops the loop; true dictation silence/timeout (empty string) stops the loop; a single garbled/empty-feeling turn that the dictation action still returns *some* text for (background noise transcribed as a stray word) does **not** falsely stop the loop — it's forwarded to the server like any other turn (a person's mistake shouldn't end the conversation early).
6. No hardcoded personal data: scan the checked-in `.shortcut`/spec for Gil's real Tailscale hostname, IP, or any literal from `~/.claude/*` — the default-build artifact must reference a user-supplied input/variable instead, so a stranger's own Mini's Tailscale address is what the installer fills in.
7. Statelessness across invocations: no action marked to persist across separate Shortcut runs — repeated "Hey Siri, MARVIN" invocations each start clean, since iOS doesn't guarantee process reuse between them (repeats/concurrency case).
8. `source` field sent is always one of the registered endpoint keys (`homepod`, `iphone`, `watch`) per install target — never an arbitrary/unvalidated string, since the server's `resolveEndpoint` 403s on an unregistered one.

**Manual, device-dependent (cannot be automated; required before closing the ticket, and this is also the ticket's own requested evidence):**
- Import the built `.shortcut` on a real iPhone; confirm "Hey Siri, MARVIN" triggers it directly (not Siri's own answer).
- Run it via Personal Requests from an actual HomePod; confirm the reply plays over AirPlay and the exchange shows in the Thread on the phone.
- Kill/unreach the mobile-backend momentarily and confirm the HomePod says "MARVIN's Mac mini isn't answering" and nothing else.
- Say "that's all" mid-conversation and confirm the loop ends; stay silent and confirm the same.
- Record the screen/video evidence the ticket's "Evidence" section asks for.

## Task List

1. Write the precise Shortcut build spec (exact ordered actions, fields, variable names) mapping the ticket's 4 steps onto the `/voice` contract (`source`, `text`, response `speech`/error handling) — doc only, no code yet.
2. Build the Shortcut in the GUI per Decision `shortcut-authoring`, name it "MARVIN" (so "Hey Siri, MARVIN" invokes it directly per ADR 0075's doorway design), export/sign it, commit the `.shortcut` file.
3. Write the stop-condition and response-to-speech helper logic as a small, directly testable module (even though Shortcuts itself can't import JS, this module is the authoritative spec the GUI build must match, and it's what the validator checks against).
4. Write the validator script that inspects the committed `.shortcut`'s plist content against invariants 2, 3, 6, 7, 8 above.
5. Write the vitest suite (tests 1–8) against the helper module and validator.
6. Add the "Siri doorway" subsection to `dashboard/mobile-backend/README.md` under the existing `## Voice endpoint (ADR 0075)` section: import steps, naming it "MARVIN", setting the Tailscale address input, enabling Personal Requests on the iPhone for HomePod use (exact current Apple menu wording to be confirmed against live iOS/HomePod settings at build time, not asserted from memory).
7. Document the manual install-link step (Decision `install-link`) in the README once Gil generates it.
8. Run the manual/device verification checklist above and capture the video evidence the ticket's "Evidence" section requires.