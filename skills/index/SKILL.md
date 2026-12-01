---
name: index
description: Context retrieval using the manifest index. Pull only the files relevant to the current task — no full context load. Use at the start of any task to identify which boxes to open. Consult ~/.claude/manifest.json to match task keywords to tags, then read only those files.
tags: [intent:retrieve, intent:index, intent:load, type:skill]
calls: [self-improve]
---

# Index — Pull the Right Boxes

Pull exactly the boxes the task needs. Nothing else.

## Primary: hybrid retrieval engine

`retrieve.py` is the real engine — semantic (ChromaDB + Ollama) + BM25 keyword, merged via RRF, with intent-aware thresholds. Use it first.

**MUST run via the venv interpreter** — bare `python3` lacks the deps and silently degrades to tag matching:

```bash
~/.agents/venv/bin/python ~/.agents/skills/self-improve/scripts/retrieve.py "<task description>" --intent <intent> --model <your-tier>
```

The `calls: [self-improve]` edge is for the two scripts above, which live in self-improve's folder; there is no need to load self-improve's SKILL.md to use this skill.

`--intent` tunes precision/recall: `debug`/`fix`/`diagnose` (precise), `create`/`ideate`/`brainstorm` (recall), `plan`/`research`/`tdd` (mid). Omit if unsure.

`--model` (optional) filters results by which Claude model can run them. Pass your current tier (`haiku`, `sonnet`, or `opus`) — you'll find it in your system context. Add `--json` for structured output.

Then load the returned paths. Check each loaded skill's `calls:` and load those too if the task needs them.

## Fallback: manual manifest matching

The script produces one of three outcomes:

**Printed ranked results** — lines like `  [0.456] (semantic) ~/.agents/skills/foo/SKILL.md` (possibly with `INFO: Ollama unavailable — using tag fallback` earlier)
→ Load those paths. Nothing to do by hand.

**Printed `No relevant files found.`** — the engine tried tag matching as a fallback and found nothing
→ Proceed without loading additional skills rather than repeating the same manifest scan. The engine already tried all matching routes.

**Failed to run** — missing venv, script not found, missing ChromaDB/Ollama, or a traceback
→ Do it by hand. Use these steps:

1. **Read the request** — extract 2–4 keywords describing the task
2. **Read `~/.claude/manifest.json`** — scan the `index[]` array (every skill, plus knowledge files carrying `tags:` frontmatter only). For memory files without tags, manually scan `MEMORY.md`'s one-line hooks
3. **Collect entries** whose `tags` intersect the task keywords
4. **Skip any entries** whose `model-scope` excludes your current tier (check your system context for which model you're running)
5. **Load those files** — read each matched `path`
6. **Check `calls`** — if a loaded skill declares `calls: [x, y]`, load those too if the task needs them
7. **Proceed** with only what's relevant

## Tag Namespaces & Fields

| Field | Meaning | Examples |
|-------|---------|----------|
| `domain:` (tag) | Subject area | `domain:mcp`, `domain:debugging`, `domain:testing` |
| `intent:` (tag) | What you're doing | `intent:build`, `intent:debug`, `intent:plan` |
| `type:` (tag) | Kind of file | `type:skill`, `type:knowledge`, `type:memory-user` |
| `model-scope` (field) | Model tier restrictions | `sonnet+` (sonnet or better), `haiku,sonnet` (comma list), omitted/`all` (unrestricted) |

## Manifest Structure

```
always          — loaded every session (CLAUDE.md, lexicon.md)
on_session_start — checked at session start (handoffs, suggestions)
index[]         — flat array of all tagged entries:
  name          — identifier
  path          — file to read (~ = home)
  tags          — namespaced tag array
  calls         — (optional) other skills this one may invoke
```

## Keeping the Manifest Current

Manifest is **auto-generated** from frontmatter. Do not edit it by hand.

When creating a new skill (or a knowledge file you want found by tag):
1. Add `tags: [namespace:value, ...]` to its frontmatter
2. Add `calls: [skill-name, ...]` if it depends on other skills
3. The PostToolUse hook runs `rebuild-manifest.py` automatically

To rebuild manually (use the venv interpreter — same dep requirement as retrieve.py):
```
~/.agents/venv/bin/python ~/.agents/skills/self-improve/scripts/rebuild-manifest.py
```
