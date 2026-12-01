## Why we're re-asking "aggressiveness"

The PR's ticked box says **"Always local"** (no fallback). Your note says **"always local AND then fallback on using budget if we have to"** — that's a different behavior. Per ticket #1422's break-it list, I won't guess which you meant. So I'm re-asking with a corrected option set.

## Model decision: already built

Your decision ("stay on 3b") needs no code changes. `COLONY_OLLAMA_MODEL` already defaults to `qwen2.5:3b` in `research_digest.py` on this branch (line 20). It stays that way.

## Quality gap between local and paid digests

**What's lower:** Roadmap-specificity (how well an item matches current MARVIN projects). The PR's proof shows today's real digest: "weaker roadmap-specificity than Claude, but coherent and usable."

**What's equivalent:** Structure and linking. The local digest maintained all four sections, every item linked with real arXiv/GitHub IDs, noise correctly routed to Skip.

**Can tools/hooks make it up?** Unlikely to close this gap with a tighter prompt alone — the limitation is a smaller model's context-awareness, not the prompt. A second local pass (fetch more context about roadmap priorities, run a classifier pass) could help, but that's a later optimization, not needed to ship the tier-escalation fallback.

## The layered-models / security note

This PR is the first concrete `colony-synthesis` job fitting ADR 0085's tier table (Accepted 2026-11-11, `docs/adr/0085-local-front-desk-and-capability-tiers.md`). That ADR defines exactly what you're describing:
- **Tier escalation:** a recorded failure moves the retry up one tier, never below the floor.
- **Job × tier table:** each job names its floor and default tier.

For colony-synthesis:
- **Floor:** local (Ollama can serve the whole digest)
- **Default:** your choice (asking now)
- **Escalation rule:** on failure, retry once via Claude before giving up

The `docs/research/local-models-review-2026-11-11.md` evidence backs this. No new initiative to spin up — this PR just makes it real for one job.

---

**I've edited the PR body to replace the stale aggressiveness block** (see above). Answering the corrected question re-enables merge.

Screenshots: N/A, backend-only change.
