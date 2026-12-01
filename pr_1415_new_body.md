## What

Adds a flag-gated **local (Ollama) synthesis backend** to research-colony's daily digest, so the digest can be produced on-device and survive Claude usage limits / session interruptions — the source of the recurring `claude call failed` colony errors.

- `COLONY_SYNTH_BACKEND=ollama` → synthesise locally via `/api/generate` (stdlib `urllib`, `localhost:11434`, same endpoint as `bench/lib/memory_rag.py`).
- Default stays `claude` — **current behaviour is unchanged**. Unknown values fall back to `claude`.
- Ollama path returns a `LaunchResult`-shaped object (caller untouched) and **never raises**: a dead/wrong Ollama becomes a non-zero exit surfaced via `notify()`, same as a failed hosted call.
- The existing **safety-monitor quarantine gate guards whichever backend runs**, so weak local output is caught, not shipped.
- Model defaults to `qwen2.5:3b` (already pulled); `COLONY_OLLAMA_MODEL` overrides.

## Proof it works

- 56/56 colony tests green (9 new in `test_synthesis_backend.py`).
- Live smoke against the real endpoint passes.
- A real digest from **today's 31 items / 7 correlated** generated locally in ~30s at **$0.00**: correct four-section structure, every item linked with real arXiv/GitHub IDs, noise correctly routed to Skip. Weaker roadmap-specificity than Claude, but coherent and usable. (Today's *Claude* digest was itself quarantined, so the bar isn't high.)

## How to try the pilot

```bash
COLONY_SYNTH_BACKEND=ollama ~/.agents/venv/bin/python \
  ~/.agents/skills/research-colony/scripts/research_digest.py
```

## Decisions
<!-- marvin:decisions -->
### aggressiveness: Corrected options for "how aggressively should the scheduled colony use the local backend?" — the PR's ticked "Always local" box conflicts with your note, which describes a fallback that wasn't one of the three original options. Re-answering replaces the stale tick.
- [ ] Tier escalation (recommended) — scheduled job defaults to Ollama; on a recorded failure (Ollama unreachable/empty response, or safety-monitor quarantines the local output) that same run retries once via Claude before giving up. Matches your note exactly, and is the first concrete instance of ADR 0085's "recorded failure moves the retry up one tier" rule.
- [ ] Always local, literally — scheduled job always uses Ollama, with no automatic retry on Claude even when Ollama is down or quarantined (today's `notify()`-on-failure alert is the only safety net). This is what the ticked box says as written.
- [ ] Something else (text)

### model: Pull qwen2.5:7b (~4.7 GB) for better quality?
- [x] No — stay on 3b for now; it's coherent and free
- [ ] Yes — pull 7b first (requires clearing Mini disk; currently 11 GiB free)
> **Note:** So we need to think about our layered approach and tuning all our layered models. This kind of ties in to the layers of marvin to localize it more for security purposes we have been working on as well

Part of #1414

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_013wtERaqQMzVVAZ8i23wkSu

<!-- marvin:mutation-check -->
## Mutation Score

**Score:** 50% (4/8) of planted bugs caught by this PR's tests.

### Planted bugs the tests missed

- `skills/research-colony/scripts/research_digest.py` line 124 (return-none): `return json.loads(resp.read().decode("utf-8"))`
- `skills/research-colony/scripts/research_digest.py` line 138 (change-number): `return marvin_launcher.LaunchResult(text="", cost_usd=0.0, exit_code=1,`
- `skills/research-colony/scripts/research_digest.py` line 143 (change-number): `return marvin_launcher.LaunchResult(text="", cost_usd=0.0, exit_code=1, stderr=str(err))`
- `skills/research-colony/scripts/research_digest.py` line 195 (swap-and-or): `print(f"[colony] synthesis call failed: {(result.stderr or result.text)[:200]}", file=sys.stderr)`

<!-- /marvin:mutation-check -->
