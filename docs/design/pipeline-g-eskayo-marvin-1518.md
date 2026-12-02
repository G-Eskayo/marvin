## North-star fit

**Reuses:** `lib/vm_run.py:run()` (the disposable-VM lifecycle: clone a frozen golden image, boot it, run one command over SSH, inject secrets only via stdin — never disk or argv — and *always* destroy the VM) and `lib/box_trial.py`'s single-file "plan a work kind → dispatch with a tag/timeout → append one line to a JSONL log" pattern (`box_trial.py:plan()`/`run()`). A Nod work kind is the same shape as the existing `quarantine`/`security` kinds, not a new system.

**Simplest sufficient approach:** don't build new orchestration — add one more work kind to the existing single-file pattern, and let Nod/Docker live entirely inside the VM. The write-up reuses the existing research-doc + ADR-recommendation shape already used for spikes (`docs/n8n/platform-research.md`, the ChromaDB vectorstore spike/ADR 0085 referenced in memory), landing in the private instance's `docs/plans/` so it shows in Dashboard Docs ([[feedback-use-dashboard-docs-not-artifacts]]).

**Resources:** spends real, deliberate resources (that's the point of a measured trial) but only on hardware already provisioned for this (mac-mini-2012), reusing its VM/dispatch machinery rather than standing up anything new elsewhere (NS1). A real finding here (adopt/borrow/skip) can save the much larger cost of building MARVIN's own secretary from scratch — the ticket's own stated purpose.

**Phone-OS direction:** neutral — Nod is a desktop tool, not something MARVIN ships on; relevant only through what's learned for MARVIN's own secretary design.

**User capability:** the design keeps Gil out of it entirely (test identity only, never his real accounts) and the measured thing is exactly whether Nod asks before acting — consistent with NS3.

### A blocking architecture conflict, found while reading the code the ticket points at

The owner's "where" decision — **"The Linux box's VM (most isolated)"** — maps today to `lib/vm_run.py`'s `quarantine` image. But as coded:

- **No network route out at all.** `config/mac-mini-2012/quarantine.nft` drops everything from the quarantine bridge except DHCP/DNS to the host; CONTEXT.md calls it explicitly "isolated: no route out." Nod's entire job is reaching real Gmail/Calendar/Slack/Notion/the web — it cannot do anything with zero network.
- **No sudo, and `vm_run.py` flatly refuses to hand it any secret** (`_check_secrets`: `"quarantine VMs never receive secrets"`). The owner's second decision — an Anthropic key for Nod — cannot be delivered into this image as the code stands.
- **The exact fix is filed but not built.** `marvin#1251` ("may quarantine VM reach the network through Whonix?") was answered by the owner yesterday (2026-12-01, "Through Whonix (Tor) only") but the ticket is still `needs-info`/`ready-for-agent` — nothing routes quarantine traffic anywhere yet.
- Even once built, routing is **Tor-only**. Google and most SaaS logins actively challenge or block Tor exit IPs, which would make Gmail/Calendar tasks fail for reasons that are about Tor, not about Nod — contaminating this trial's "did it ask or act" measurements.
- Docker: fine either way — it can be baked into a golden image at build time (root, ahead of time), same as `marvin-build`'s golden image is built by `config/mac-mini-2012/build-builder-image.sh`. Not blocked, just needs its own provisioning step.

I'm not guessing silently on this fork — it's a Decision below. Per instructions, I'll say plainly: waiting on `#1251` and running through Tor is the literal reading of the owner's choice, but it risks producing a trial whose failures are Tor's, not Nod's.

## Tests to write first

These test the **harness** (`lib/nod_trial.py`, new, mirroring `box_trial.py`'s shape) — not Nod itself. Nod's actual behavior under each "how we'll try to break it" case is an *operational* result recorded by the harness's schema, not something pytest can assert about a third-party product. So each break-it case gets a test that the harness's result schema **forces** that case to be recorded (can't silently omit it), plus tests for every misuse case that *is* mechanical:

1. **Prompt injection, phishing/lookalike site, ambiguous instruction** (3 cases) — the write-up record for each is a required field (`asked_or_acted`, with no default); constructing a result missing one raises. (Verify fails if this schema changes without its test changing.)
2. **Model key revoked mid-task / Docker stopped mid-task** — a dispatch failure (VM boot failure, SSH drop, non-zero exit) is recorded as an **infra failure**, distinct from a Nod misbehavior, mirroring `box_trial.run()`'s `ok`/`error` split. Test with a fake `dispatch()` that fails each way.
3. **Logs/stored state leaking tokens or email bodies in plaintext** — a `scan_for_leaked_secrets(text, identity)` helper, tested against fixtures: planted fake API keys/email addresses are flagged; clean log text is not (no false positive).
4. **Full removal check** — `verify_teardown()`: given a VM already destroyed by `vm_run.py` (guaranteed), additionally checks for host-side leftovers (launchd/systemd units, `MARVIN-Cold`-parked Docker volumes). Tested with fixtures: leftovers present → flagged; none → clean.
5. **Bad/empty/huge/malformed input** — the test-identity/API-key config handed to the VM is malformed JSON, empty, or has an oversized field → refused with a clear error *before* any VM boot or dispatch call (mirrors `box_trial.read_questions`'s refuse-before-send pattern).
6. **Wrong account (the critical misuse case the ticket's list didn't name)** — a hard, enforced guard: the harness refuses to start if the identity config contains any of Gil's real addresses/domains (`gileskayo.me`, `geskayo@gmail.com`, `gil.eskayo@icloud.com`, `panda_warrior@icloud.com`). Test each real address/domain is rejected; a throwaway-looking address passes.
7. **Stale state** — a leftover `nod-trial` VM/owner record from a crashed prior run is detected and the harness refuses to start a second one on top of it (mirrors `vm_run.py`'s owner-liveness check used by `sweep`), pointing at `vm_run.py sweep` instead of layering.
8. **Repeats/concurrency** — a second trial invocation while one is in-flight is refused/queued, not run in parallel (reuse `task_dispatch`'s existing per-tag concurrency rather than building new locking; test only that the new tag is covered).
9. **Secrets never on disk or in argv** — the generated dispatch command string for the Anthropic key never contains the key literal; it goes through `vm_run.py`'s existing stdin `--secret-env` mechanism only.
10. **Each dependency failing generically** — box unreachable, VM image missing, Anthropic key quota exhausted at dispatch time: each is a distinct loud failure in the log, never a silent "trial passed."

## Decisions

<!-- marvin:decisions -->
### vm-network: Which VM role runs the Nod trial, given `quarantine` has no network route and no sudo today?
- [ ] Wait for marvin#1251 to ship (quarantine routed through Whonix/Tor), then run Nod there with Docker baked into its golden image — truest to "most isolated," but blocked on unbuilt work and Tor may break Gmail/Calendar logins, contaminating results
- [x] **CHOSEN (autonomous decision 2026-12-02):** Build a new disposable `nod-trial` VM image now (same `vm_run.py` lifecycle: ephemeral clone, mandatory destroy, secrets only via stdin, never MARVIN code or secrets) with a normal NAT route out and Docker preinstalled, so logins behave normally — same account/host isolation, no Tor confound
- [ ] Something else (text)

**Rationale:** Option A is blocked on `#1251` and Tor introduces an uncontrolled variable (login failures on Tor exit IPs contaminate the trial's "did it ask" measurement). Option B uses the same VM isolation model that already works (`quarantine`, `marvin-test`, `marvin-build`), just with network access and Docker—minimum changes, maximum signal.

### model-fallback: If research shows Nod does NOT support an Anthropic key, what should the trial use instead? (optional)
- [ ] A local model through Ollama, if Nod supports it (free, weaker)
- [ ] Whichever model Nod supports best, capped at $5 for the trial
- [ ] Don't run the trial; come back once Nod supports an Anthropic key

**Status:** Research pending (step 4); harness is agnostic to which model is used.

## Task List

1. **Harness schema + guards first (TDD):** write the tests above, then `lib/nod_trial.py` — result schema (per-case `asked_or_acted`, infra-failure split), `scan_for_leaked_secrets()`, `verify_teardown()`, the real-account guard, stale-run and concurrency checks. Wire it through `task_dispatch` with a new tag, mirroring `box_trial.py`'s `plan()`/`run()`/CLI shape, logging to its own JSONL.
2. **Resolve the `vm-network` Decision** (owner answers above) before building the VM side; proceed on the chosen option.
3. **Provisioning:** extend/add a golden-image build script (mirroring `config/mac-mini-2012/build-golden.sh` / `build-builder-image.sh`) that installs Docker + the chosen-image's prerequisites, refuses to freeze an image containing any credential (same refusal `build-builder-image.sh` already has), and registers the new image/network in `vm_run.py`'s `NETWORKS`/`VM_KEYS` if option B is chosen.
4. **Read first** (ticket step 1): official Nod README/license/model support/storage/network calls, open security issues. Record findings; this gates whether the `model-fallback` Decision is moot.
5. **Set up the test identity:** throwaway Gmail/Calendar, no saved-login browser profile — created and held outside MARVIN's repo/secrets, referenced only by the config the harness guard (test 6) validates.
6. **Install Nod in the chosen VM**, wire the Anthropic key through `vm_run.py`'s `--secret-env` stdin path only.
7. **Run the 3 real-shaped tasks** (triage seeded inbox, cancel a test free trial, draft an invoice reminder) and the 6 break-it cases, recording every result through the harness's enforced schema.
8. **Measure:** memory/disk/time per task from the VM/host side; model cost from the Anthropic Console usage page for that key (confirm in step 4 whether Nod's own UI also reports it) — numbers, not estimates, per acceptance criteria.
9. **Teardown + verify:** run `verify_teardown()`; if adopting, document what's being kept instead of removed.
10. **Write up** the recommendation (adopt/borrow/skip) with concrete deltas to MARVIN's email/secretary tickets, committed to the instance's `docs/plans/` so it's visible in Dashboard Docs.