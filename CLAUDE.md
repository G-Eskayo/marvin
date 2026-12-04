# MARVIN (~/.agents) — Repo Instructions

## Agent skills

### Issue tracker

GitHub Issues on `G-Eskayo/marvin`, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Five canonical triage roles, all real labels on this repo with default naming (no overrides).
See `docs/agents/triage-labels.md`.

### Decisions for the owner

A PR or ticket that needs the owner to choose something carries a Decisions section, never a question in prose.
See `docs/agents/decisions-format.md`.

### Domain docs

Single-context: `CONTEXT.md` + `docs/adr/` at the repo root. See `docs/agents/domain.md`.

### Showing Gil things

Anything a reply asks Gil to look at (screenshots, mock-ups, PR images, pages, plans) goes through `marvin-show`, which opens it in that project's MARVIN window. Never a file card or a temp path. See `docs/agents/showing-things.md`.

## Codebase questions: grep first, graphify for structure

Measured on 30 real questions with known answers (`bench/retrieval_eval.py`, marvin#705, `bench/RESULTS.md`): grep put the answer in the top 5 for 67% of questions, `graphify query` 38%; on multi-hop questions grep 3 of 4, graphify 0 of 4.

Rules:
- For codebase questions, search with grep (`rg`) first.
- Use graphify for structure questions: who calls or imports X, what a module touches (`graphify path "<A>" "<B>"`, `graphify explain "<concept>"`). `graphify-out/GRAPH_REPORT.md` is for broad architecture review only.
- The graph rebuilds itself after commits, merges and rebases (`lib/graphify_freshness.py`, marvin#691); the Health card "Code graph is current" shows when it hasn't.

## Command discovery: marvin-commands

Every runnable script in `lib/`, `skills/*/scripts/`, and `bin/` declares what it does in a leading `# marvin:` comment block:

```python
# marvin: pack: core | name: my-command | summary: Does X
```

When you need to understand a marvin command:

```bash
marvin-commands --json | jq '.["command-name"]'
```

This gives you summary, pack, path, and whether it requires sudo or modifies state. Then read the actual source file. See `docs/agents/command-catalog.md` for the full format and validation rules.
