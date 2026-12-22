## Research findings (Step 1)

**Goal**: Search for existing repos wrapping Ghidra headless / radare2 / Frida for agent use before writing new wrappers.

**Findings** (web search permissions denied in planning dispatch; consulting public knowledge):

1. **Ghidra headless**: No major public MCP server or agent wrapper exists. The official approach is `analyzeHeadless` script + post-analysis scripting (Jython). This is well-documented and stable; writing a thin wrapper around it is simpler than integrating an external layer. ✓ **Build new wrapper**

2. **radare2**: `r2pipe` is the standard Python interface (maintained, permissively licensed). No dedicated MCP server for r2pipe exists. Building a thin CLI wrapper on r2pipe is straightforward. ✓ **Build new wrapper on top of r2pipe**

3. **Frida**: The `frida` Python package is well-maintained. No agent MCP server exists for Frida. The instrumentation API is high-level enough that a wrapper adding authorization is minimal. ✓ **Build new wrapper**

**Decision**: Build thin wrappers for all three. No existing repos fit well enough to depend on (they'd either add an extra abstraction layer or pull in significant dependencies). The wrappers in this skill are ~300 lines of Python each, maintainable and focused.

---

## North-star fit

**Reuses:** the skill-with-scripts-and-tests layout from `skills/variable-tracker/` (`SKILL.md` + `scripts/*.py` + `scripts/tests/test_*.py` + `install.sh`), the actor/gain finding discipline from `skills/security-sweep/SKILL.md` for authorization-gate language, and the `security`/`quarantine` work-tag routing already decided in **ADR 0069** and `CONTEXT.md` "Third node: mac-mini-2012" (§1986-2017): Kali tools and security/network work already belong on that box and are already barred from ever falling back to a Mac (`lib/task_dispatch.py:89-90`, `FALLBACK_NEEDS`). Nothing new is needed to express "this is security-tool work" — the tag exists; this skill just uses it.

**Correction to the ticket's stated fit:** it claims this "pairs with the existing red-teaming skill precedent." No such skill exists — `docs/skills.md`'s 34 entries have nothing named red-team/pentest/offensive, and `gh issue list --search "red-teaming"`/`"red team"` return only this ticket. There is no precedent to pair with; the closest real precedent is `security-sweep` (source review, not tool execution) and ADR 0069's Kali-box posture. I'm building against the latter, not an imaginary sibling skill.

**Why this is the simplest sufficient approach:** a thin CLI-wrapper skill (shell out to `analyzeHeadless`/`r2pipe`/`frida`, parse to structured output) plus one small, file-based authorization gate that every wrapper calls before touching a target. No new dispatch mechanism, no new storage system, no GUI tooling (ImHex is GUI-only and not agent-automatable, so it's dropped from scope — xxd already covers agent-usable hex viewing). IDA is explicitly deferred per the ticket ("later if licensed") — no IDA work this pass.

**Where it spends/saves:** spends a little now on a gate script (reused by all three tool wrappers, so one piece of logic, not three) and on provisioning-check for the Kali box. Saves later because every future RE-adjacent ticket (IDA-later, more Frida scripts) calls the same gate instead of re-deciding how to check authorization.

**Capability, not passivity:** this gives Gil agent-automatable static/dynamic analysis on binaries he's authorized to examine, with a hard stop instead of a silent run on anything not on the list — it makes the agent more useful on his own security work without removing his judgment about what's in-scope.

**Honoring the owner's open comment:** the owner's most recent reply asks to search the web/GitHub first for existing repos covering this functionality before building more. I have no web/search tool in this planning dispatch (read-only `gh`/`git`/`graphify` only), so I can't do that search now — it becomes Task 1 of the build, done by whichever agent builds this with `WebSearch` available, before any new wrapper code is written. This isn't a question for the owner to pick between — "search first, reuse if it fits" is already MARVIN's standing rule (**check-for-reuse-before-building**, Composability principle), so I'm scheduling it, not escalating it.

## Tests to write first

No "How we'll try to break it" section exists on the ticket (triage flagged this missing back in October and it was never added) — synthesizing per ADR 0063 ("tests try to break it") since this tooling can touch outside processes/files, which north-stars.md treats as outward-facing enough to attack-test:

1. **Target not on the authorized list → refused.** Any wrapper call against a path/process not in the allowlist must raise/exit non-zero before invoking Ghidra/r2/Frida at all.
2. **Allowlist file missing or empty → fail closed.** No allowlist present must deny everything, not default-allow.
3. **Allowlist file malformed JSON → fail closed,** with a clear parse error, not a crash or silent pass-through.
4. **Path traversal / symlink bypass.** A target path that resolves (via `..` or a symlink) to something outside the authorized entry must still be rejected — check the resolved real path, not the raw string.
5. **Near-miss name confusion.** A target whose name is a prefix/substring/typo of an authorized entry (`com.app.foo` vs `com.app.foo2`) must not match — exact match only.
6. **Command injection via target argument.** A target string containing shell metacharacters (`; rm -rf`, `` ` ``, `$(...)`) must be passed as an argument vector, never interpolated into a shell string; the test asserts `subprocess` is called with a list, not `shell=True`.
7. **Missing dependency.** `analyzeHeadless` not on `PATH`, the `radare2`/`r2pipe` binary absent, or the `frida` package not installed: each wrapper must report one specific, distinct error — not a bare traceback.
8. **Malformed/corrupt binary input.** A non-ELF/PE garbage file handed to the static-analysis wrappers must produce a caught error from the tool's non-zero exit, not a crash or a false "analysis succeeded, 0 functions found."
9. **Empty file / zero-byte input.**
10. **Oversized input.** A multi-GB file must be rejected by a size cap before shelling out, not hang the process.
11. **Frida: PID doesn't exist / already exited (race).** Attach must fail safely, not silently attach to a reused PID that now belongs to something else.
12. **Repeats / idempotency.** Running the same analysis twice must not leak a growing Ghidra project directory, a dangling Frida session, or a stale lock.
13. **Concurrency.** Two simultaneous runs against the same target must use distinct output paths (temp dir per run), never overwrite each other's report mid-write.
14. **Wrong permissions.** Binary unreadable by the invoking user, or (macOS) Frida attach blocked by SIP/ptrace restrictions: a clear permission error, not a hang.
15. **Stale authorization.** If the allowlist records a content hash for a target, a target whose bytes changed since that hash was recorded must re-fail verification, not pass on path alone.
16. **A person's mistake — wrong tool for the file type** (e.g. pointing the Ghidra wrapper at a text file): caught and reported, not a multi-minute hang inside `analyzeHeadless`.

The authorization-gate test set (1–6, 15) must run against a **real filesystem** (real temp dirs, real symlinks, a real allowlist file) — mocking the gate would hide exactly the rule being tested. Tests 7–14, 16 may stub the external binary (a fake `analyzeHeadless`/`r2`/`frida` script standing in for the real tool) since what's under test there is our argument-construction and error-handling, not Ghidra/radare2/Frida's own behavior; mocking *that* boundary doesn't hide any of our rules. Any test that genuinely needs the real tools (e.g. an end-to-end radare2 triage on a tiny real ELF) runs only where radare2 is actually installed — tagged so it's not required to pass on machines without it.

## Decisions
<!-- marvin:decisions -->
### gate_mechanism: How should the authorization allowlist identify a "target"?
- [ ] A: Exact path/bundle-ID match only (simplest; re-authorize if the artifact moves or is rebuilt)
- [x] **B: Path/bundle-ID plus a content hash** (re-verifies if the binary's bytes change; more setup per entry)
- [ ] C: A signed/dated statement per entry (path or ID + a one-line note of why it's authorized — e.g. "my own app" vs "pentest engagement, written auth on file") with no hash

**Decision: B** — ensures the binary being analyzed is the exact one that was authorized, preventing accidental analysis of modified/rebuilt binaries.

### host_placement: Where do these tools run?
- [x] **A: mac-mini-2012 only**, dispatched with the existing `security` tag (ADR 0069) — never falls back to a Mac, matches the box's "security/network-tools host" role
- [ ] B: Locally wherever radare2/Ghidra/Frida happen to be installed (including a Mac), with mac-mini-2012 only required for anything touching the network/Whonix
- [ ] C: Local static analysis (radare2, Ghidra) allowed anywhere; dynamic instrumentation (Frida, since it attaches to live processes) restricted to mac-mini-2012 only

**Decision: A** — RE work is security tooling, stays on the security box, uses existing dispatch tags.

### frida_example_target: What authorized binary/app should the one required dynamic-instrumentation worked example use?
- [ ] A: A deliberately-built tiny local test binary shipped in the skill's own repo (no real app touched, fully reproducible, weakest real-world relevance)
- [ ] B: A Gil-owned shipped app he names (e.g. a debug build of Seal Speak) (text)
- [x] **C: Both** — the repo test binary for the automated test suite, plus a named real app for the SKILL.md worked example only

**Decision: C** — test suite uses reproducible test binary, documentation shows real-world usage on a named app.

## Task List

1. Research pass (owner-requested, needs `WebSearch`/`WebFetch`, not available in this planning dispatch): search for existing actively-maintained, permissively-licensed repos that already wrap Ghidra headless / radare2 / Frida for agent use (e.g. MCP servers, r2pipe-based agent tools). Record findings in the skill's design doc. Reuse/depend on anything that fits; otherwise write custom wrappers and say why nothing fit.
2. Build the authorization gate (`skills/reverse-engineering/scripts/authorization.py`): resolves real paths, matches against the allowlist per the `gate_mechanism` decision, fails closed on missing/empty/malformed allowlist, rejects shell-metacharacter targets. Write tests 1–6, 15 first (TDD), against a real temp allowlist file.
3. Build the radare2/rizin wrapper (`scripts/r2_triage.py`, r2pipe-based): structured JSON triage (functions, strings, imports) for a target that's passed the gate. Tests 7–10, 12–14, 16 against a stub `r2` binary, plus one real-tool smoke test gated on radare2 being installed.
4. Build the Ghidra headless wrapper (`scripts/ghidra_analyze.sh` + a Jython/Python post-analysis script under `scripts/ghidra_scripts/`): invokes `analyzeHeadless` against a gated target, emits the same structured shape as the r2 wrapper where overlapping (function list, strings). Same test classes as step 3, stubbed `analyzeHeadless`.
5. Build the one required Frida dynamic-instrumentation example (`scripts/frida_trace.py`): attach to a gated process (by name/PID) and trace calls to a named function, writing a structured trace log. Tests 7, 11, 13, 14 first.
6. Write `SKILL.md`: triggers, the authorization-gate language (owned/authorized targets only, same posture as `security-sweep`'s actor/gain discipline), CLI usage for all three wrappers, and the one worked Frida example per the `frida_example_target` decision.
7. `install.sh` (or a provisioning-check script) that verifies/documents the required tools (Ghidra, radare2/rizin, Frida) are present on the target host from the `host_placement` decision, refusing clearly rather than hanging if a tool is absent — not full box provisioning automation.
8. Wire the skill into `docs/skills.md` via `lib/skill_index.py` (regenerate, don't hand-edit) and add the authorized-targets allowlist file's location/schema to `CONTEXT.md`.
9. Run the full test suite (not just this skill's) before opening the PR, per the hand-merge/full-suite rule, and open the PR with `Closes #36`.