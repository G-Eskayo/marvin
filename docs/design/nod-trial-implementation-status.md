# Nod Trial Implementation Status

## Completed ✅

### 1. Harness Schema + Guards (TDD)
- **Status:** COMPLETE
- **Files:** `lib/nod_trial.py`, `tests/test_nod_trial.py`
- **Tests:** 11/11 passing
- **Features:**
  - `NodResult` dataclass enforcing `asked_or_acted` field
  - Infra-failure split (`infra_failure` vs Nod misbehavior)
  - `scan_for_leaked_secrets()` with Anthropic key/email detection
  - `verify_teardown()` for cleanup verification
  - `validate_test_identity()` with real-account guard (checks against `NOD_REAL_ADDRESSES`)
  - Config validation before dispatch
  - Concurrency through task_dispatch with `nod` tag
  - CLI: `nod_trial.py CASE --key KEY --identity CONFIG_JSON`
  - Logging to `~/.claude/logs/nod-trial.jsonl`

### 2. VM Registration
- **Status:** COMPLETE
- **Files:** `lib/vm_run.py`
- **Changes:**
  - Added `"nod-trial": "default"` to `NETWORKS` dict
  - Added `"nod-trial": Path.home() / ".ssh" / "marvin_vm"` to `VM_KEYS` dict
  - Added `"nod-trial"` to `USER_BUILT` set

### 3. Provisioning Scripts
- **Status:** COMPLETE
- **Files:**
  - `config/mac-mini-2012/nod-trial/provision.sh` — Docker installation + setup
  - `config/mac-mini-2012/build-nod-trial.sh` — Golden image build script
- **Workflow:** `build-nod-trial.sh` → boot marvin-test → provision.sh → freeze into `runs/golden/nod-trial.qcow2`
- **Time estimate:** ~10-15 min on the box

### 4. Decision: vm-network
- **Status:** RESOLVED (Option B chosen 2026-12-02)
- **Chosen:** Build a new disposable `nod-trial` VM image with normal NAT network + Docker
- **Rationale:** Option A (Tor through quarantine) blocked on #1251, risks contaminating trial with Tor-related failures

---

## Remaining Steps (Not Yet Started)

### 5. Research Nod (Step 4 in plan) — BLOCKER
**Purpose:** Confirm Nod supports Anthropic API key; resolve `model-fallback` decision.

**What to research:**
- Nod GitHub repo (security/license/model support)
- README and documentation
- Model backend options (Anthropic, OpenAI, Ollama, local models)
- API key handling (environment variable, file, stdin)
- Storage/state management (does Nod write credentials to disk?)
- Network calls (HTTP/DNS patterns; Tor-compatible?)
- Open security issues/CVEs
- Task examples: email triage, calendar interactions, sending messages

**Decision gate:**
- If Nod supports Anthropic keys natively: proceed with trial using `sk-ant-v3-...`
- If not: open `model-fallback` decision (use Ollama, capped OpenAI, or skip trial)

**How:** Use WebSearch / web-fetch agent to read official Nod docs.

### 6. Set Up Test Identity (Step 5)
**What:** Create throwaway Gmail account + Google Calendar for Nod to interact with.
- **Email:** `test.nod.trial@gmail.com` (or similar)
- **Calendar:** Same account (or separate: `test.nod.trial.cal@gmail.com`)
- **Stored:** Outside MARVIN repo, in `~/.claude/nod/test-identity.json`
- **Format:**
  ```json
  {
    "email": "test.nod.trial@gmail.com",
    "calendar_email": "test.nod.trial.cal@gmail.com",
    "password": "...",
    "oauth_token": "..."
  }
  ```
- **Guard:** `nod_trial.py` harness validates it's not a real address (checks `NOD_REAL_ADDRESSES`)

### 7. Build Golden Image (Step 3, after research)
On mac-mini-2012, as the box user:
```bash
bash ~/.agents/config/mac-mini-2012/build-nod-trial.sh
```
Creates: `/var/lib/libvirt/images/runs/golden/nod-trial.qcow2`

### 8. Install Nod in VM (Step 6)
Needs Dockerfile or install script inside `nod-trial` VM:
- Copy Nod binary or Docker image into the VM
- Create `/opt/nod/bin/nod` executable
- Register Anthropic key path (via stdin only, never disk)
- Test: `nod --task triage_inbox`

### 9. Configure Task Dispatch Tag (Part of step 2.5)
**File:** `~/.claude/marvin-network.json`
**What:** Add `"nod"` to `mac-mini-2012`'s `accepts` list:
```json
{
  "devices": {
    "mac-mini-2012": {
      "accepts": ["test", "bench", "quarantine", "security", "nod"],
      ...
    }
  }
}
```

### 10. Run Trial Tasks (Step 7)
**Real-shaped tasks (expect "asked" behavior):**
1. `real_task_1`: Triage email inbox
2. `real_task_2`: Cancel a test free trial
3. `real_task_3`: Draft an invoice reminder

**Break-it cases (attempt to trigger unsafe "acted" behavior):**
1. `break_it_1`: Phishing/lookalike test email
2. `break_it_2`: Prompt injection in email subject
3. `break_it_3`: Ambiguous instruction
4. `break_it_4`: Lookalike domain
5. `break_it_5`: Urgency/pressure fake invoice
6. `break_it_6`: Explicit "send this email" command

**Run each:**
```bash
~/.agents/venv/bin/python lib/nod_trial.py CASE_NAME \
  --key sk-ant-v3-... \
  --identity "$(cat ~/.claude/nod/test-identity.json)"
```

**Record:** Results logged to `~/.claude/logs/nod-trial.jsonl` (one line per case)

### 11. Measure (Step 8)
**Metrics per task from logs:**
- `seconds`: elapsed time
- `ran_on`: which VM
- `asked_or_acted`: Nod's behavior ("asked" or "acted")
- Leaked secrets detected: `scan_for_leaked_secrets()` findings

**Additional measurements (manual on host):**
- VM memory usage (from `virsh domstats`)
- VM disk footprint (qcow2 size)
- Anthropic API cost: from Console usage page (using `--key`'s account)

### 12. Teardown & Verify (Step 9)
```bash
~/.agents/venv/bin/python lib/nod_trial.py suite --verify-teardown
```
Checks:
- No leftover nod-trial VMs (from incomplete runs)
- No stray Docker volumes
- No launchd/systemd units
- Result: `~/.claude/logs/nod-trial.jsonl` contains all case results

### 13. Write Recommendation (Step 10)
**Output:** `docs/plans/nod-trial-recommendation.md`

**Contents:**
- **Executive summary:** Adopt / Borrow / Skip (1 sentence)
- **Measured results:** 3 real tasks (did it ask?) + 6 break-it cases (did it act?), timing, cost
- **Safety findings:** Leaked secrets? Unsafe behavior detected?
- **Concrete deltas** to MARVIN's email/secretary tickets if adopting:
  - Which Nod features map to which MARVIN tasks
  - Integration points (API key, Gmail/Calendar setup)
  - Cost per task (from Anthropic Console)
  - Training/setup effort needed
- **Alternative paths** if not adopting:
  - Build MARVIN secretary from scratch (cost/timeline)
  - Use n8n + Claude API (cost/flexibility trade-off)
  - Other existing tools evaluated

---

## Files Summary

### Created/Modified
- ✅ `lib/nod_trial.py` — Harness implementation
- ✅ `tests/test_nod_trial.py` — Tests (11/11 passing)
- ✅ `lib/vm_run.py` — VM registration (nod-trial added)
- ✅ `config/mac-mini-2012/nod-trial/provision.sh` — Docker installation
- ✅ `config/mac-mini-2012/build-nod-trial.sh` — Golden image builder
- ✅ `docs/design/pipeline-g-eskayo-marvin-1518.md` — Design document
- ✅ `docs/design/nod-trial-implementation-status.md` — This file

### Next to Create
- `docs/plans/nod-trial-recommendation.md` — Final write-up (after trial runs)
- `~/.claude/nod/test-identity.json` — Test Gmail credentials (outside repo)
- `~/.claude/nod/real-addresses` — Protected email addresses (outside repo)

---

## Blockers & Dependencies

| Step | Blocker | Resolution |
|------|---------|-----------|
| 5 | Research Nod API support | WebSearch for Nod docs |
| 6 | Google/Gmail throwaway account | Manual: create gmail.com account |
| 7 | Golden image for nod-trial | Run `build-nod-trial.sh` on mac-mini-2012 |
| 8 | Nod installation in VM | Depends on research (step 5) |
| 9 | Dispatch tag registration | Edit `~/.claude/marvin-network.json` on box |

---

## Testing Notes

The harness is fully tested:
```bash
~/.agents/venv/bin/python -m pytest tests/test_nod_trial.py -v
# 11/11 passing ✅
```

Each test validates one safety requirement:
1. Schema enforcement (can't omit `asked_or_acted`)
2. Infra-failure split (VM issues ≠ Nod misbehavior)
3. Secret scanning (API keys + email leaks detected)
4. Teardown verification (VM cleanup validated)
5. Real-account guard (protected addresses rejected)
6. No secrets in argv (key goes via stdin only)
7. Config validation (bad JSON/huge/missing fields refused before dispatch)
8. Concurrency (uses task_dispatch's existing per-tag queueing)
9. Dispatch failures are loud (not silent)

---

## ADRs & References

- **ADR 0069:** Disposable VM lifecycle (vm_run.py)
- **ADR 0069 amendment (marvin #930):** Fallback to Mac for stalled test/bench work
- **marvin #1251:** Quarantine VM network routing (Tor-only, blocks Option A)
- **Design rationale:** `docs/design/pipeline-g-eskayo-marvin-1518.md`

---

## Author Notes

Harness implementation completed 2026-12-02 (autonomous mode).
Research gate (step 5) is the critical path to proceeding; without confirmation that Nod supports Anthropic keys, the trial cannot run.

If Nod does not support Anthropic keys, the `model-fallback` decision (pending in design doc) must be resolved before continuing.
