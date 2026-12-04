# Command catalog: discovering marvin entrypoints

Every marvin command (a runnable script in `lib/`, `skills/*/scripts/`, or `bin/`) is declared with a leading `# marvin:` comment block:

```python
#!/usr/bin/env python3
# marvin: pack: core | name: my-command | summary: Does something
# requires-sudo: false
# side-effects: true

import sys
# ... script body
```

Each command belongs to a **pack** (code-import boundary): `core`, `pipeline`, `fleet`, `website`, `research`, `career`. Lower packs (core) can't import higher packs (career). This keeps dependencies acyclic and enforces layering.

## Discovering command declarations

```
marvin-commands                    list all commands, their pack and path
marvin-commands --json             machine-readable catalog (JSON)
marvin-commands check              validate all declarations (CI check)
```

The catalog:
- Walks every Python file in `lib/`, `skills/*/scripts/` (excluding `tests/`), and all files in `bin/`
- Requires a `# marvin:` block on every executable entrypoint (anything that can be run)
- Validates that all packs are known and that no imports cross pack boundaries
- Checks for missing or stale declarations (help output drift for argparse scripts)

## Declaration format

The simplest form:

```python
# marvin: pack: core
```

This derives the command name from the filename (`my_script.py` → `my_script`) and uses defaults for the rest.

Explicit form:

```python
# marvin: pack: pipeline | name: my-cmd | summary: Does X and Y
# requires-sudo
# side-effects: false
# arguments: ["--verbose", "--output"]
```

Keys:
- `pack`: Required. One of: `core`, `pipeline`, `fleet`, `website`, `research`, `career`
- `name`: Optional. Command name; defaults to file stem
- `summary`: Optional. One-line description (used in catalog listing)
- `requires-sudo`: Optional flag (bare name = true)
- `side-effects`: Optional. `true` (default) or `false`; set to false only for queries/reads
- `arguments`: Optional. Array of argument names for argparse scripts

## Declaration formats

**Line-by-line:**
```python
# marvin: pack: core
# name: my-cmd
# summary: Does X
```

**Pipe-separated (single line):**
```python
# marvin: pack: core | name: my-cmd | summary: Does X
```

**Combined:**
```python
# marvin: pack: core | name: my-cmd
# summary: Does X
# requires-sudo
```

## For agents reading source code

When you need to understand what a command does or how it works:

```bash
marvin-commands --json | jq '.["command-name"]'
```

This gives you:
- `summary`: what it does
- `pack`: which layer it's in
- `path`: where to find it
- `requires-sudo`: whether it needs privileges
- `side-effects`: whether it modifies state

Then read the actual source file. The `# marvin:` block is never the whole story.

## Validating declarations

The `marvin-commands check` command runs in CI as part of the Rules check:

- **Missing**: an executable without a `# marvin:` block is flagged
- **Stale**: for argparse scripts, if `--help` output drifts from the declared arguments, it's flagged (detected during test runs)
- **Pack violations**: if a core-pack script imports a fleet-pack module, it's flagged

Additional help safety checks (running entrypoints with `-h`, `--help`, no args to detect crashes) run as part of the full test suite, not in CI's changed-file scan.

## Generating declarations

A one-time helper derives declarations from existing scripts:

```bash
marvin-commands generate /path/to/file.py
```

This outputs:
- `summary` from the file's docstring first line (or `None`)
- `arguments` from a captured `--help` run (for argparse scripts only)
- `pack` from heuristics (path: `lib/` = core, `skills/*/scripts/` = pipeline, `bin/` = core by default)
- `requires-sudo` / `side-effects` from grep heuristics with low-confidence flags

Hand-correct any low-confidence guesses and add the block to your file.
