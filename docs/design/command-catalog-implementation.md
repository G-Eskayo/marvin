# Command Catalog Implementation Summary

## Overview

The command catalog system discovers, documents, and validates all marvin command entrypoints across the codebase. It enforces a pack-based layering architecture to keep code dependencies acyclic.

**Status**: Core implementation complete (steps 1-9 of the plan). Steps 10-11 (generator run-across-repo, guard integration) deferred for hand-correction phase.

## What was implemented

### 1. Test Suite (`lib/tests/test_command_catalog.py`)

Comprehensive test coverage (19 test cases) for:
- **Discovery**: walking lib/, skills/*/scripts/, bin/ and finding all entrypoints
- **Parsing**: extracting `# marvin:` declaration blocks in line-by-line and pipe-separated formats
- **Catalog building**: deduplication, name derivation from stems, pack validation
- **Missing/stale checks**: flagging undeclared executables and drifted argparse help
- **Pack violations**: static AST-based import walk to enforce boundaries
- **Help safety**: running scripts with -h, --help, no-args, unknown-flag in a sandbox
- **Runtime guard**: -h/--help handling without side effects
- **Main commands**: commands list (text/JSON), check, generate subcommands
- **Generation**: deriving summaries from docstrings, arguments from argparse --help

### 2. Core Module (`lib/command_catalog.py`, ~440 lines)

**Discovery:**
- `discover(repo)` — walks lib/, skills/*/scripts/, bin/ returning absolute paths

**Parsing:**
- `parse_declaration(path)` — extracts `# marvin:` block, returns dict or None
  - Supports line-by-line format: `# marvin: key: val`
  - Supports pipe-separated: `# marvin: key: val | key: val`
  - Handles bare flags: `# requires-sudo` = `True`
  - Stops at first non-comment line

**Catalog:**
- `build_catalog(repo)` — discovers all files, parses declarations, builds keyed-by-name dict
  - Derives name from filename stem if not declared
  - Validates pack is known (raises on unknown)
  - Raises on duplicate names
  - Includes path, pack, and all declared fields in entry

**Validation:**
- `missing_or_stale(repo, paths)` — flags executables without declarations
- `pack_violations(repo)` — static AST walk checking import hierarchy
  - `PACK_ORDER: core < pipeline < fleet < website < research < career`
  - Lower packs cannot import higher packs; same-pack imports always OK
- `help_safety_violations(repo, paths)` — runs scripts in sandbox with `-h`, `--help`, no-args, unknown-flag
  - Catches crashes and hangs
  - Uses redirected HOME to prevent side effects

**Generation:**
- `_derive_summary(path)` — first line of docstring ("""...""" or '''...''')
- `_get_argparse_arguments(path)` — parses --help output for argument names
- `generate(path)` — heuristics-based generation of declaration fields
  - Guesses pack from path (skills → pipeline, lib → core, bin → core)
  - Heuristics for requires-sudo and side-effects (low-confidence flags for hand-correction)

**CLI:**
- `main(argv)` — command dispatcher with subcommands:
  - `commands` — list all commands (text or --json)
  - `check` — validate all declarations (exit 0 iff all valid)
  - `generate <path>` — output declaration line to stdout

**Utilities:**
- `guard(argv)` — runtime guard for non-argparse scripts, allows -h/--help without side effects
- `is_argparse_script(path)` — True if file imports argparse

### 3. Bin Wrapper (`bin/marvin-commands`)

3-line exec wrapper (like bin/marvin-show):
```bash
exec "$HOME/.agents/venv/bin/python" "$HOME/.agents/lib/command_catalog.py" "$@"
```

### 4. Rule Checks Integration (`lib/rule_checks.py`)

**Import:**
- Added `import command_catalog`

**CI Integration:**
- In `ci()`, when base is provided (CI run): calls all three catalog checks
  - `command_catalog.missing_or_stale(repo, paths)`
  - `command_catalog.pack_violations(repo)` (always, not just changed files)
  - `command_catalog.help_safety_violations(repo, paths)`
- Wraps in try/except to prevent catalog check failures from blocking CI

**Test integration:**
- Added `lib/tests/test_command_catalog.py` to `RULE_FILES` for full run in CI

**Regression test:**
- `test_catalog_checks_complete_quickly_at_full_repo_scale()` asserts <10s full-repo run

### 5. Documentation

**`docs/agents/command-catalog.md`** — comprehensive user guide
- Declaration format (line-by-line, pipe-separated, combined)
- Pack hierarchy and import rules
- Using `marvin-commands --json` for queries
- Validation logic (missing, stale, pack violations, help safety)
- Generation workflow with heuristics and hand-correction

**`CLAUDE.md`** — new section "Command discovery: marvin-commands"
- Agents use `marvin-commands --json | jq` to look up commands
- Points to full docs

**`CONTEXT.md`** — new glossary entry for "Pack"
- Code-import boundary, static, distinct from Add-on (runtime feature-gate)
- Hierarchy and rules

## Design decisions

1. **Static pack boundaries**: Resolved at catalog build time via AST walk, not at runtime. Simpler to verify, faster to check.

2. **Heuristic generation**: The `generate` command uses path and grep heuristics that are intentionally imperfect; generated declarations are marked with low-confidence flags for hand-correction, not auto-committed.

3. **Help safety sandbox**: Redirect HOME and limit timeout to catch both hanging scripts and destructive ones. Errors don't block CI (try/except).

4. **Lightweight integration**: Catalog checks run only when base is provided (CI), not on every pre-commit hook (which must stay <2s). Pre-commit just runs the existing rule tests.

5. **Guard function over hard-coded checks**: `guard()` for non-argparse scripts gives one-line safe handling, deferring actual implementation to future (once generated declarations are hand-corrected).

## What remains (deferred for hand-correction phase)

1. **Generate across repo**: Run `marvin-commands generate` on every lib/*.py, skills/*/scripts/*.py, and bin/* file; hand-correct low-confidence heuristics.

2. **Integrate guard() calls**: Add one-line `command_catalog.guard(sys.argv[1:])` before real work in each non-argparse entrypoint that modifies state (but only after declarations are hand-authored).

3. **Hand-author declarations**: For each file, review generated output and edit to reflect actual intent (fix wrong pack guesses, clarify requires-sudo/side-effects).

## Testing

All 19 test cases cover:
- Real temp git repos (not mocked)
- Fixture scripts under tmp_path (not the real repo)
- Edge cases: missing files, name conflicts, import hierarchy violations, hangs, crashes

One regression test asserts full-repo catalog check completes in <10s (CI's 300s budget still comfortable).

## Usage examples

```bash
# List all commands, their pack and path
marvin-commands

# Machine-readable catalog
marvin-commands --json | jq '.["cleanup-sweep"]'

# Validate all declarations (CI check)
marvin-commands check

# Generate declaration for a file (shows what heuristics guess)
marvin-commands generate lib/cleanup_sweep.py

# Query from agent code
marvin-commands --json | jq '.["my-cmd"].summary'
```

## Files changed/created

**New:**
- `lib/command_catalog.py` (440 lines)
- `lib/tests/test_command_catalog.py` (220 lines)
- `bin/marvin-commands` (3 lines)
- `docs/agents/command-catalog.md` (140 lines)
- `docs/design/command-catalog-implementation.md` (this file)

**Modified:**
- `lib/rule_checks.py`: added import, integrated 3 catalog checks into ci()
- `lib/tests/test_rule_checks.py`: added 1 regression test
- `CLAUDE.md`: new section "Command discovery"
- `CONTEXT.md`: new glossary entry for "Pack"

## Next steps (outside this implementation)

1. Run generator across all files, hand-correct declarations
2. Integrate guard() calls into non-argparse entrypoints
3. Hand-author remaining declarations per file
4. Run full CI to verify catalog checks pass
