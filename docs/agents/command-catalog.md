# Command catalog: finding marvin's commands

`marvin-commands` lists every marvin command: a Python file in `lib/` or `skills/*/scripts/` (tests left out), or any
file in `bin/`. It only reads files. It never imports or runs a command, so it is safe to call anywhere.

```
marvin-commands                  every command: name, pack, path
marvin-commands --json           the same as JSON, one entry per command
marvin-commands check            unknown packs, one name declared twice, imports across packs
marvin-commands generate <file>  a suggested declaration for a file, read from the file alone
--repo <dir>                     another checkout (default: the one the command lives in)
```

For one command: `marvin-commands --json | jq '.["morning_brief"]'`. Each entry has:
- `path`
- `summary`: the declared one, else the first line of the docstring (or of a bin script's first comment)
- `pack`: `null` until the file declares one
- `requires-sudo`: default false
- `side-effects`: default **true**; only a declaration says a command doesn't change anything
- `declared`: whether the file has a `# marvin:` block

The entry is a pointer, never the whole story. Read the file.

A name two files share (two skills' `run.py`, say) is listed under each file's path without its suffix:
`skills/a/scripts/run`.

## Declaring a command

A declaration is the file's leading comment block, after any shebang, starting with a `# marvin:` line:

```python
#!/usr/bin/env python3
# marvin: pack: core | summary: Does something
# requires-sudo
# side-effects: false
```

Keys: `pack`, `name`, `summary`, `requires-sudo`, `side-effects`, `arguments` (a JSON list). Separate several on one
line with `|`. `requires-sudo` and `side-effects` take `true`/`false`, and a bare key means true. The block ends at the
first line that isn't one of these keys, so a `# TODO:` after it is not read as part of it.

Packs are code-import layers, lowest first: `core`, `pipeline`, `fleet`, `website`, `research`, `career`. A file may
import its own pack or a lower one. `check` reports a declared file that imports a module declared in a higher pack.
Files with no declaration are left out of that check.

## Today

Few files declare themselves yet. Adding declarations, a CI check for them, and a sandboxed check that `--help`
never runs a command's real work are a follow-up to marvin#1196. They wait for that sandbox, because running every
command for real is the bug the ticket exists to prevent (marvin#762).

For a script without argparse, `command_catalog.guard(sys.argv[1:], USAGE)` as the first line under
`if __name__ == "__main__":` makes `-h`/`--help` print the usage and exit 0, and makes an unknown flag or stray
argument exit 2, before any real work starts.
