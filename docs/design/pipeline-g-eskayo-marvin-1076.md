## North-star fit

**Reuses, before adding anything** (exact prior art, confirmed against current `origin/main`):
- `marvin_session.open_session` (`lib/marvin_session.py:340`) for "open this ticket's session."
- `marvin_show.build_request` / `deliver` / `project_of_repo` / `read_catalog` (`lib/marvin_show.py:231,334,254,74`) for "show in the dashboard" — same call shape `marvin_show.main()` itself uses (`lib/marvin_show.py:489-524`).
- `task_dispatch.dispatch` / `select_machine`, and `machine_profile.remote_macs`'s `os == "macos"` discriminator (`lib/machine_profile.py:207`) for "the Mac Mini" (not the Linux box, ADR 0069) — for "send to the Mini."
- `chat_send.clean` / `on_screen_prompt` (`lib/chat_send.py:43,67`) for input-safety and permission-dialog checks.
- `wezterm_cli.Wezterm` (`lib/wezterm_cli.py:126`) as the one wrapper that calls `wezterm cli`.
- `session_work.list_chats` / `_mac` (`lib/session_work.py:510,349`) for the pane→ticket lookup, and the Lua-glue-shells-to-tested-Python split `helper_tabs_marvin.lua` already uses.
- **Most of all: the already-open draft PR #1589** (`pipeline/g-eskayo/marvin#1076`, commits `e441a3cf`/`c90e4a12`). It already built exactly this slice, passed tests, and fixed the 4 must-fix review findings (async-promise bug, swallowed stderr, no-op open, leaked temp file). That work is reused wholesale, not rebuilt.

**Why this is the simplest sufficient approach:** the ticket asks for palette entries that call existing commands — no new store, no new WezTerm wrapper, no new dashboard endpoint. PR #1589 already found that shape. What's actually needed now is **not a redesign**, just re-synchronizing ~2026-12-05-vintage integration glue with 2026-12-11 `main`, which has drifted in three places since the PR's last real merge (details below).

**Where it spends/saves:** spends a small, bounded fix (two Python call sites, one small function body, one Lua merge) instead of a full rebuild; saves re-deriving and re-reviewing 489 already-reviewed lines and 20 already-written tests.

**More capable, not more passive:** it only removes keystroke/menu-hunting friction for actions Gil already decided to take (open/show/handoff/dispatch); it decides nothing on his behalf.

---

## Why PR #1589 can't just be merged as-is

Checked `origin/pipeline/g-eskayo/marvin#1076` (`c90e4a12`) against current `origin/main` (`3cac0c57`) directly — not from the PR's comments, which claim it's "ready for review":

1. **`config/wezterm/marvin.lua` — real conflict, not stale metadata.** The PR's last "merge main" commit reverted `apply()` to a snapshot that predates #1073/#1074: it drops the `status_line.lua` require, the `readability.lua` require (glass/solid toggle + crisp font-size keys), and the solid-glass guard in `focus_handler`. GitHub's `mergeable: CONFLICTING` is correct; this needs a real rebase onto current `main`, keeping both the existing `pcall(function() require('readability')...)` / `status_line` wiring **and** adding `pcall(function() require('command_palette_marvin') end)` beside it.

2. **`lib/task_dispatch.py` — the PR's branch silently reverts marvin#1479's SSH-retry fix.** Diffing the PR branch against `main` shows it deletes `_ssh()` (the retry-on-timeout wrapper) and its 5 tests in `test_task_dispatch.py`, reverting `_read_remote_dispatch_state`, `machine_load`, and `_run_remote` to raw `subprocess.run` calls with no retry. Merging this PR today would **quietly undo a different, already-shipped fix.** `mini_device_id()` must be re-added on top of current `main`'s `task_dispatch.py` (which keeps `_ssh()` intact), not on top of the PR's stale copy.

3. **`lib/marvin_palette.py:show_action` / `dispatch_action` call APIs that no longer exist in this shape.**
   - `marvin_show.build_request(ticket, url, projects)` (positional) — current signature is `build_request(target: str, *, pr, repo, project, topic, label, cwd, projects, ...) -> tuple[dict, str]` (keyword-only, returns a tuple). The PR's call doesn't match at all.
   - `marvin_show.deliver(request)` — current signature is `deliver(body: dict, port: int, ...) -> tuple[int, dict]`; the PR's call is missing the required `port`.
   - `task_dispatch.mini_device_id` — **does not exist anywhere in `main`'s history** except introduced inside this PR's own first commit. Since it's referenced as a function-signature default (`mini_device_id: Callable = task_dispatch.mini_device_id`), importing `marvin_palette.py` against current `main` raises `AttributeError` at module load, before any test runs.

4. **`mini_device_id()`'s own filter is unsafe once reapplied.** Registry fixtures (`lib/tests/test_dispatch_fallback.py:17-20`, `lib/tests/test_device_status.py:18-21`) show `mac-mini-2012` — "the box," Linux, untrusted, pull-only per ADR 0069 (`device_status.py:55`'s `BOX_ID`) — is *also* tagged `kind: "desktop"`. A filter of `kind == "desktop"` alone (what the PR's `mini_device_id()` and the pre-existing `pick_fallback_mac` scan both do) can return the box instead of the real Mac Mini. "Send a command to the Mac Mini" must never land on the untrusted box. The existing, correct discriminator is already in this codebase: `machine_profile.remote_macs()`'s `info.get("os", "macos") == "macos"` check (`lib/machine_profile.py:207-210`). `mini_device_id()` needs that filter added.

None of this is a redesign — it's resynchronizing integration points against the interfaces they call, plus one correctness fix that was always latent.

---

## Tests (written first)

Reusing PR #1589's already-written, already-passing 20 tests in `lib/tests/test_marvin_palette.py` as-is where they don't touch the drifted surfaces (open_action's 4 tests, handoff's 4 tests, dispatch's input-validation tests 9-13, the CLI/main tests 18-20, `chat_for_pane`'s test 17). New/changed tests, one per break-it case plus the drift found above:

**Ticket's "How we'll try to break it":**
1. `test_open_action_session_error_surfaces_as_message` (kept from PR) — the command missing on this Mac.
2. `test_open_action_no_chat_for_pane` (kept) — no ticket for the current tab.
3. `test_dispatch_action_no_mini_registered` (kept, but fixture must include `mac-mini-2012` as `kind:"desktop", os:"linux"` alongside *no* macOS desktop, to prove it's still correctly "unreachable" not "found the box") — the Mini unreachable.
4. `test_dispatch_action_mini_offline_or_busy` (kept) — the Mini unreachable (reachable in registry, refused by `select_machine`).

**Drift-specific tests (new, replacing the stale ones):**
5. `test_show_action_builds_and_delivers_with_current_api` — fakes `build_request` returning `({"kind": "url", ...}, "https://...")` and `deliver` returning `(0, {"ok": True, ...})`; asserts `build_request` is called with keyword args `pr=None, repo=<repo>, project=<result of project_of_repo>, topic=None, label=None, cwd=chat["cwd"], projects=<catalog>` and `deliver` is called with `(body, <port>)` — locks in the real signatures so a future drift fails loudly again.
6. `test_show_action_deliver_nonzero_code_is_a_refusal` — `deliver` returns `(3, {"reason": "The dashboard isn't running..."})` → `{"ok": False, "message": "The dashboard isn't running..."}`, not a crash and not treated as success.
7. `test_mini_device_id_prefers_the_macos_desktop_over_the_linux_box` — registry with both `mac-mini-2012` (`kind:"desktop", os:"linux"`) and `gils-mac-mini` (`kind:"desktop", os:"macos"`) in that insertion order → returns `gils-mac-mini`, never the box. (The exact bug found in review point 4.)
8. `test_mini_device_id_returns_none_when_only_the_box_is_registered` — only `mac-mini-2012` registered → `None`, "Mac Mini is not available" — not a false "found it."
9. `test_pick_fallback_mac_still_prefers_the_macos_mini_on_tie` (new, closing the pre-existing gap `pick_fallback_mac` had zero tests for) — tied load scores between the box and the real Mini → picks the real Mini. Kills the mutation-report's surviving mutants on `lib/task_dispatch.py` lines 270/271/275 (`negate-condition`/`flip-comparison` on this exact tie-break).
10. `test_ssh_retry_tests_still_pass_after_rebase` — not a new unit test, but a required **verification step**: after rebasing onto current `main`, rerun `lib/tests/test_task_dispatch.py`'s existing 5 `_ssh`-retry tests (`test_a_safe_call_retries_once_with_a_longer_connect_timeout` etc., marvin#1479) and confirm the diff to `task_dispatch.py` touches only `mini_device_id`/`pick_fallback_mac`, not `_ssh`/`_read_remote_dispatch_state`/`machine_load`/`_run_remote`.
11. `test_marvin_palette_imports_cleanly_against_current_task_dispatch` — a plain `import marvin_palette` at module load, asserting no `AttributeError` — guards against this exact "default-arg references a function that doesn't exist" failure mode recurring silently.

**Misuse the ticket's list didn't name (kept from PR #1589's design, still valid):**
12-20: empty/huge/non-string/escape-sequence command text (reusing `chat_send.clean`'s rules), dispatch always tagged `need="general"` never `"test"/"bench"/"quarantine"`, handoff refused on an on-screen permission dialog, handoff allowed while "working" (a local self-interrupt, unlike cross-machine `chat_send`), a dead pane's `WeztermError` caught not raised, `chat_for_pane` never cross-matches another Mac's same pane id, bad/missing/negative `--pane` CLI argument, unknown CLI action, `list_chats` re-called fresh on every invocation (never cached across calls — guards `/clear`/branch-switch between palette presses).

**Mutation-score closures (from the PR's own report, still open):** tests asserting `send_text(pane, "\r", paste=False)` specifically (kills the flip-bool on line 129), tests that pass a real non-default `show_action`/`handoff_action` into `main()` and assert it — not the module-global — is what runs (kills the `is None`/`is not None` flips on lines 140/142), and a test asserting `main([])` returns exactly `2` (kills the return-none mutant on line 152).

---

## Decisions

```markdown
## Decisions
<!-- marvin:decisions -->
### show-target: What does "show this in the dashboard" show?
- [ ] A: The ticket's GitHub issue page (always available, one call, no extra lookup — what the already-built code does today)
- [ ] B: The ticket's open PR if one exists, falling back to the issue (richer, but needs an extra `gh pr list` call per press, and an undefined case while no PR exists yet)
```
> **Note:** PR #1589's finishing round already shipped option A without this ever being asked — the Decisions mechanism was never invoked on this ticket or PR. Carrying it forward here rather than letting the silent choice stand, per the "don't guess silently" rule.

---

## Task List

1. Fetch and check out `pipeline/g-eskayo/marvin#1076` (PR #1589's branch, commits `e441a3cf`, `c90e4a12`) as the starting point — reuse its 489 lines rather than rewriting.
2. Rebase/merge current `origin/main` into it properly:
   - `config/wezterm/marvin.lua`: resolve the conflict by keeping `main`'s current `apply()` (status_line + readability requires, the solid-glass guard in `focus_handler`) and adding `pcall(function() require('command_palette_marvin') end)  -- command palette actions (marvin#1076)` alongside the existing requires.
   - `lib/task_dispatch.py`: take `main`'s current version (which has `_ssh()` and its retry behavior intact) as the base. Do **not** carry over the PR's reverted `subprocess.run` call sites. Re-add only `mini_device_id()` and the `pick_fallback_mac()` edit on top of that current base.
   - `lib/tests/test_task_dispatch.py`: keep the current `main` file's `_ssh`-retry tests (marvin#1479) intact; add the 3 `mini_device_id` tests plus the new tie-break test (item 9 above) on top.
3. Fix `task_dispatch.mini_device_id(devices=None)`: add `and info.get("os", "macos") == "macos"` to its filter, matching `machine_profile.remote_macs()`'s existing discriminator (`lib/machine_profile.py:207`), so it never returns `mac-mini-2012` (the box).
4. Fix `lib/marvin_palette.py:show_action`: replace the positional `build_request(ticket, url, projects)` / `deliver(request)` calls with the real API — `build_request(url, pr=None, repo=repo, project=project_of_repo(repo, projects), topic=None, label=None, cwd=chat.get("cwd") or ".", projects=projects)` then `deliver(body, port)` (port read the same way `marvin_show.main()` does: `MARVIN_DASHBOARD_REFRESH_PORT` env var, else `marvin_show.DEFAULT_PORT`), treating `code == 0` as success and `answer.get("reason")` as the failure message.
5. Update/replace the two stale `show_action` tests in `lib/tests/test_marvin_palette.py` (currently calling the old 3-positional-arg fakes) with tests 5-6 above; keep the rest of the 20 existing tests.
6. Add the import-sanity test (item 11) and the mutation-closure tests (`\r`/`paste=False`, injected-callable-used, `main([]) == 2`).
7. Run `lib/tests/test_marvin_palette.py` and `lib/tests/test_task_dispatch.py` to green; confirm with a diff that `_ssh()` and its 5 tests are unchanged from current `main`.
8. Resolve the `show-target` Decision once the owner answers (A ships as-is; B would need a small follow-up — out of scope to build speculatively now).
9. Run the full Python + vitest suites (not just the new/changed files) before handing off, per the standing "full suites before a hand-merge" rule — this ticket's first two attempts both failed at the `git commit` step itself, so confirm the commit step succeeds cleanly this time, not just that tests pass.
10. Manually verify in a real WezTerm session (no Lua test harness exists in this repo): all four palette entries appear and toast correctly in a ticket worktree's chat tab; "no ticket for this tab" in a plain tab; "Hand off" refused while a permission dialog is on screen; "Send a command to the Mac Mini" lands on the real Mini, not `mac-mini-2012`, when both are registered.
11. Update PR #1589 (same branch/PR, not a new one) with the fixes and the Decisions block, since it already carries `Closes #1076` and the review history.