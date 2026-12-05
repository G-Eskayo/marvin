## North-star fit

**Reuses, before adding anything:**
- `config/wezterm/marvin.lua:M.apply` — the one guarded entry point every Mac already loads (`wezterm_look.py`'s installed loader calls `require('marvin').apply(config)` inside a `pcall`). New hyperlink/quick-select config is added inside this same function; no new install step, no change to `wezterm_look.py` or `marvin_hooks.py`.
- `config/wezterm/helper_tabs_marvin.lua` — the existing pattern for a second small Lua module wired via its own inner `pcall(function() require('x') end)` inside `M.apply`, so a bug in the new module can't break the font/palette that already work. A new `config/wezterm/links_marvin.lua` follows the same shape.
- `lib/marvin_show.py:build_request` / `repo_of_dir` / `session_project` — already resolve "which repo is this terminal in" and already render a URL inside the dashboard window ("Open in browser" is the escape hatch — this is literally the "not a browser" behaviour the ticket asks for). Teaching `build_request` one more target shape (`#N`, `owner/repo#N`) reuses this resolution instead of re-implementing git-remote parsing in Lua.
- `dashboard/src/lib/linkify.js:linkifyPlain` — the dashboard already has a battle-tested regex for `#N` / `owner/repo#N` inside markdown (CONTEXT.md:1073-1085, `relations.js`). Its shape (digits 1-6, boundary exclusions) is reused for the terminal rule; it cannot be reused *verbatim* because WezTerm's hyperlink/quick-select regexes run on the Rust `regex` crate, which has no look-around (`(?<!...)`, `(?!...)`) at all — only `linkify.js`'s *intent* carries over, rewritten with capture groups + `highlight` instead.
- `lib/tests/test_wezterm_look.py` — the existing test idiom (write a throwaway `wezterm.lua`, run the real `wezterm` binary with `--config-file`, assert via `wezterm.log_info`/`assert()` inside the Lua itself, skip if WezTerm isn't installed) is reused for the new tests rather than inventing a Lua test framework.
- `dashboard/electron/main/show_window.js:parseShowRequest` / `resolve` / `FileView.jsx` — the existing file-viewer pipeline (`kind: 'file'`) is extended with one optional field (`line`) rather than building a second viewer.

**Simplest sufficient approach:** no new services, no new IPC surface, no new URI-opening framework. Two small Lua tables added to the existing config module, one new CLI-target shape in an existing CLI, one optional field threaded through an existing viewer.

**Where it spends, not saves, resources:** genuinely new surface area is small but real — `links_marvin.lua`'s `open-uri` handler, and the dashboard's line-jump rendering in `FileView.jsx` (today `<pre>{file.content}</pre>`, no line numbers at all) — this is new code, not reuse, and is the bulk of the work.

**More capable, not more passive:** removes a manual hunt (copy a ticket number, switch to a browser, paste into GitHub's search, or scroll a file counting lines) for an action that stays entirely keyboard/click driven in the terminal Gil is already in.

**Which machine:** no machine choice applies — this is local WezTerm config plus the already-shared dashboard; it runs wherever WezTerm and the dashboard run (both Macs, per #1069's sync).

---

## Design

**1. Ticket/PR links (`#N`, `owner/repo#N`) → `marvin-show`, in the dashboard, not a browser.**

`bin/marvin-show`'s `build_request` (`lib/marvin_show.py`) gains one more recognized `target` shape, checked before the existing `http(s)://`/file branches:

```
TICKET_REF = re.compile(r"^(?:([\w.-]+/[\w.-]+))?#([0-9]{1,6})$")
```

If it matches: `repo = m.group(1) or repo_of_dir(cwd)` (same helper `build_request` already calls for `--pr` without `--repo`); if no repo can be resolved, `Refused("Say which repo: owner/repo#N, or run this from inside that repo's clone")`. Otherwise `body = {"kind": "url", "url": f"https://github.com/{repo}/issues/{n}", **extra}` — reusing the existing `kind: 'url'` path verbatim (GitHub redirects `/issues/N` to `/pull/N` when `N` is a PR, so one code path covers both tickets and PRs, matching the ticket title). No dashboard-side change needed for this half: `show_window.js`'s `kind: 'url'` branch already renders it inside the project's own window with "Open in browser" in the header (`ShowWindow.jsx`), which is exactly "the dashboard, not a browser."

`config/wezterm/links_marvin.lua` only has to: match the ref text, wrap it as `marvinref://<ref>` (a non-validated custom scheme, extracted by plain prefix-stripping, not URL-parsed, so a literal `#` inside it is never a problem), and on `open-uri` spawn `marvin-show '<ref>'` with the pane's cwd. All repo resolution stays in Python, tested with the existing pytest patterns in `lib/tests/test_marvin_show.py`.

**2. File paths (`path:line`) → `marvin-show`, opened at the line.**

Today's `FileView.jsx` renders code/text as a single `<pre>{file.content}</pre>` — no line numbers, no scroll target. "Opens at the line" requires adding that, end to end, reusing the existing kind:'file' pipe:

- `lib/marvin_show.py`: new `--line <int>` CLI flag; when set and the target resolves to `kind: "file"`, add `line` to the posted body.
- `show_window.js:parseShowRequest`: accept an optional `line` (positive integer) on `kind: 'file'` only.
- `show_window.js:resolve`: copy `line` onto the returned `item` for the file branch (`publicItem` already forwards every field except `read`, so no further change needed there).
- `ShowWindow.jsx`: pass `item.line` down: `<FileView file={file} line={item.line} ... />`.
- `FileView.jsx`: when `kind === 'code' || kind === 'text'` and a `line` prop is given, render numbered rows instead of a bare `<pre>`, and `useEffect`-scroll + highlight that row on mount/line change. No behaviour change when `line` is absent (every existing caller — Docs tab, DocsExplorer — keeps working unchanged).

`links_marvin.lua`'s file rule captures `path` and `line` (and optional `:col`, ignored for now — FileView has no column concept) and spawns `marvin-show '<path>' --line <line>`, cwd = the pane's cwd, so relative paths resolve exactly like `marvin-show` already does for any other relative target. A path that doesn't exist is refused by the *existing*, already-tested `check_path`/`checkShowPath` — nothing new to guard here, the click is just a silent no-op (same as any other `marvin-show` failure run detached).

**3. Regex constraints (Rust `regex` crate, no look-around):** WezTerm's `hyperlink_rules`/`quick_select_patterns` are matched by the Rust `regex` crate, which supports `\b`/`\B`/`^`/`$` but **not** `(?=...)`, `(?!...)`, `(?<=...)`, `(?<!...)`. `linkify.js`'s lookbehind-based guards cannot be ported as written. Instead:
- the owner/repo rule is unambiguous on its own (`letters/letters#digits`) and needs no guard;
- the bare `#N` rule uses a **non-highlighted leading context group** instead of a lookbehind: `(?:^|[\s(,:;])(#(?:[0-9]{1,2}|[0-9]{4,5}|[0-9]{7,}))\b`, `highlight = 1`, `format = 'marvinref://$1'` — this also requires the digit run to be length 1-2, 4-5, or 7+, **excluding exactly 3 and exactly 6 digits** (see Decision below);
- precedence over `http(s)://...#fragment`: the custom rules are appended *after* `wezterm.default_hyperlink_rules()` in the rule list, and WezTerm matches rules in order without re-matching a span another rule already claimed — the built-in URL rule (which greedily eats the whole `http://host/path#123`) claims the span first, so the bare-`#` rule never sees it. (Verify this ordering/precedence against the installed WezTerm version while building — it's asserted by the existing `test_wezterm_look.py` style of driving the real binary, not assumed.)
- regex literals are written as Lua long-bracket strings (`[[...]]`), not quoted strings, so Lua's own backslash-escape processing never touches `\b`, `\s`, `\d` before they reach the Rust engine.
- the file:line rule requires at least one `/` in the path (`(?:\.{1,2}/|~/|/)?[\w.-]+(?:/[\w.-]+)+`) before `:digits`, which is what keeps `example.com:8080` and bare `foo.py:42` (no slash) from matching — a deliberate scope limit, noted rather than hidden. A second rule covers the same shape quoted (`"...":N` / `'...':N`) for paths with spaces; an unquoted, unescaped space in a path has no reliable terminator in a line of text and is out of scope (true of effectively every terminal's clickable-path feature, not just this one).

**4. Command injection is a live risk, not a theoretical one.** The matched text comes from arbitrary terminal output — anything printed by any program, including something adversarial. The handler must never build a shell string by concatenation. `links_marvin.lua` gets one `shell_quote(s)` helper (wrap in `'...'`, `'` → `'\''`), applied to every value (`ref`, `path`, `line`) before it reaches `os.execute(... '&')`. This is tested explicitly (see tests below), not just asserted.

**5. Non-blocking spawn.** `marvin_show.py`'s `deliver()` can block up to ~60s waiting for the dashboard to launch. The Lua side must never wait on that: `os.execute(string.format('%s >/dev/null 2>&1 &', cmd))` backgrounds and returns immediately (verify at build time whether WezTerm's sandboxed Lua exposes a nicer primitive, e.g. a documented non-blocking spawn call, in which case prefer it — don't guess the name now, name whichever one is actually in the installed WezTerm's Lua API docs, since `os.execute` is the safe fallback either way).

**6. Quick select** (`config.quick_select_patterns`) reuses the *same* ticket-ref regex (one definition in `links_marvin.lua`, consumed by both the hyperlink table and the quick-select table — no duplicated pattern to drift). Adds, additionally:
- commit SHA: `[0-9a-f]{7,40}\b` (WezTerm does **not** build this in by default — confirmed by checking `wezterm.default_hyperlink_rules()`/docs, not assumed — so this is new, not duplicated).
- branch names: `ticket/[A-Za-z0-9][\w-]*` (matches both `ticket/1486-settle-retry` and `ticket/review-blocked-draft-pr`, the two real shapes seen in this repo's own merge history).
No custom action needed — WezTerm's default QuickSelect action (copy to clipboard) already satisfies "copying them takes one keystroke" (story 34); nothing to build there.

---

## Decisions
<!-- marvin:decisions -->
### hex-ambiguity: A bare `#123` (3 digits) or `#123456` (6 digits) is indistinguishable, by text alone, from a 3- or 6-digit hex colour (`#RGB`/`#RRGGBB`). WezTerm's regex engine has no look-around, so there's no way to peek at surrounding context to tell them apart. Which way should the bare `#N` hyperlink/quick-select rule break the tie?
- [x] A: Never link/select exactly-3 or exactly-6 pure-digit refs. Hex colours are always safe; a legacy 3- or 6-digit ticket mention (today's tickets are 4+ digits and climbing) stays plain text.
- [ ] B: Always link/select `#N` regardless of digit count. Every ticket stays clickable, including old 3-digit ones; a literal hex colour typed as plain text (not in backticks) becomes a wrong-but-harmless dashboard click.

---

## Tests first

One file per concern, following `lib/tests/test_wezterm_look.py`'s pattern (real `wezterm` binary, skipped if not installed, `wezterm.log_info`/inline `assert()` for anything that needs WezTerm itself to evaluate; plain pytest for anything that's pure Python logic). Rust-regex-crate matching itself is asserted via the real binary (a mock regex engine could hide a look-around that Rust silently can't run); the dispatch/shell-escaping logic is pure Lua with no WezTerm API dependency and is tested directly.

**Ticket/PR ref resolution (`lib/tests/test_marvin_show.py`, extends it):**
1. `marvin-show '#1072'` inside a repo clone resolves to `https://github.com/<that repo>/issues/1072` (kind: url).
2. `marvin-show 'G-Eskayo/marvin#1072'` resolves to that repo regardless of cwd (another repo's ticket, from the ticket's own break-it list).
3. `marvin-show '#1072'` run outside any git clone is refused plainly (no repo to resolve against) — not a crash, not a wrong guess.
4. A PR number through the same path (`#1517`) — GitHub's own `/issues/N` → `/pull/N` redirect means no special-casing is needed, but add one case to confirm it's not accidentally routed differently.

**Hex/URL/boundary ambiguity (new `lib/tests/test_wezterm_links.py`, real-binary pattern from `test_wezterm_look.py`):**
5. `#123` and `#123456` (pure digits, 3 and 6 long) are NOT turned into links — the ticket's own named break case, resolved per the Decision above.
6. `#1072` (4 digits, today's real range) IS turned into a link.
7. `owner/repo#123` (3 digits) **is** still linked — the owner/repo prefix already disambiguates it from a hex colour, so the length exclusion must not leak into that rule.
8. A `#` inside a URL (`http://example.com/page#123`) is not separately turned into a ticket link (claimed by the built-in URL rule first).
9. `foo#123` (word character immediately before `#`, no slash) is not linked — the ticket is unambiguous here but the word-adjacency case isn't explicitly listed, so cover it as an added misuse.
10. `path/to/file.py:42` and `./config/wezterm/marvin.lua:10` are turned into file links; `example.com:8080` and bare `foo.py:42` (no slash) are not (documented scope limit, tested so it can't silently regress).
11. A quoted path with spaces, `"path with spaces/file.py":7`, is turned into a file link at line 7; the same text unquoted is not mis-captured as a huge chunk of the surrounding line.
12. A nonexistent path's link click does not crash or hang WezTerm (spawns `marvin-show`, which refuses via the already-tested `check_path`; nothing else happens).
13. A broken/syntax-error `links_marvin.lua` leaves the font, palette and helper-tab colours still working (mirrors `test_a_broken_look_file_leaves_wezterm_working_on_its_own_settings`, but for the new module specifically, proving the added inner `pcall` isolates it).

**Command injection / adversarial terminal text (new, in the same file — this is the one the ticket's own list didn't name but the north star's "attacked like an adversary would" rule requires):**
14. A file path containing shell metacharacters (`` `$(rm -rf ~)` ``, `; touch /tmp/pwned`, a literal single quote, a trailing backslash) is passed to `marvin-show` as a single safely-quoted argument, never concatenated into a shell string that could execute it. Assert via a fake/stub `marvin-show` (a tiny script that just dumps `argv` to a file) that the argv array received is exactly `[path]`/`[path, '--line', n]` — not that some other command ran.
15. A ticket ref can't realistically carry shell metacharacters (digits/letters/slash only per the regex itself) — covered implicitly by test 5-9's regex shape, no extra case needed.

**Non-blocking spawn:**
16. Triggering a link when `marvin-show` would hang (stub that sleeps) does not block the WezTerm config/UI thread — the `open-uri` handler returns immediately regardless of how long the spawned process takes.

**File:line through the dashboard (dashboard/test, extends `show.test.js`/adds a `FileView` test):**
17. `parseShowRequest({kind:'file', path, line: 42})` accepts it; `line: 0`, `line: -1`, `line: 'x'`, `line: 1.5` are all rejected (bad/malformed input).
18. `parseShowRequest` with `line` on `kind: 'pr'` or `kind: 'url'` is rejected (out of scope for this ticket, don't silently accept it elsewhere).
19. `FileView` with `line` set renders a row for that line and it is visible/scrolled-to (via its ref's `scrollIntoView` being called, or an equivalent assertable signal); `FileView` with no `line` renders exactly as it does today (regression guard — every existing `FileView` test must still pass unchanged).
20. A `line` far beyond the file's length (huge/malformed input) doesn't crash the viewer — renders the file with no highlighted row, or clamps, rather than throwing.

---

## Task List

1. `lib/marvin_show.py`: add the `#N`/`owner/repo#N` target branch to `build_request` (reusing `repo_of_dir`/`session_project`), plus the `--line` CLI flag threaded into the `kind: "file"` body. Tests 1-4, 17 (CLI side).
2. `dashboard/electron/main/show_window.js`: `parseShowRequest` accepts optional `line` on `kind: 'file'` only; `resolve`'s file branch copies it onto `item`. Tests 17-18.
3. `dashboard/src/components/ShowWindow.jsx` + `FileView.jsx`: thread `item.line` down; render numbered/highlighted/scrolled-to code view when present, unchanged otherwise. Tests 19-20.
4. `config/wezterm/links_marvin.lua`: pure `resolve()`-style functions (regex tables, `shell_quote`, URI-prefix parsing, command building) kept separate from the thin `wezterm.on('open-uri', ...)` glue, mirroring `wezterm_cli.py`'s injected-callable style so command construction can be exercised without a live WezTerm GUI where possible. Tests 5-16.
5. `config/wezterm/marvin.lua`: wire `links_marvin`'s hyperlink/quick-select tables into `M.apply` (appended after `wezterm.default_hyperlink_rules()`), with its own inner `pcall`, matching the `helper_tabs_marvin` precedent. Test 13.
6. `lib/tests/test_wezterm_links.py`: new file, real-binary-driven tests per items 5-16.
7. Extend `lib/tests/test_marvin_show.py` and `dashboard/test/show.test.js`/`FileView` tests per items 1-4, 17-20.
8. Confirm during build, not guessed here: WezTerm's exact rule-precedence/overlap semantics for `hyperlink_rules`, whether `quick_select_patterns` is additive or replaces the built-ins, the `open-uri` return-value convention (which boolean suppresses the default action), and whether a non-blocking spawn primitive exists in the installed WezTerm's Lua API versus falling back to `os.execute ... &`. Adjust the implementation (not the intent) to match whatever the real binary does, the same way `test_wezterm_look.py` already treats WezTerm as the real collaborator rather than a mocked one.