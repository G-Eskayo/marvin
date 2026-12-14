All tooling needed to regenerate the mock-up screenshots is present. Now writing the plan.

## North-star fit

**Reuses:** `docs/design/1738-workshop-deny-motion/index.html`'s existing `DEFAULTS` object (the UI's toggle-default config) and `record.mjs`'s existing `VARIANTS` list (the screenshot-recording infra already built in round 3) — both already contain everything needed to express the owner's answers. No new code, abstraction, or file is needed; this is a values-only edit to config already shaped for exactly this purpose. The reply-with-addressed-marker pattern is reused from the PR's own prior comment at `IC_kwDOSl4FW88AAAAByj6dYg` (2026-12-14T04:55:59Z).

**Simplicity check:** the owner answered four toggle questions (`pace`, `label`, `lift`, `path`) plus an empty `other`. Three of those toggles (`pace`, `label`, `lift`) currently default to the *other* option than what was chosen; `path` already defaults to the chosen one. The minimal, sufficient change is flipping those three default values in one object literal — no new toggle, scene, or test is required, since `deny_motion.js`'s engine already supports every chosen value and the existing test suite (127 passing per the PR body) already locks the mirrored-merge mechanics in place.

**Token/resource cost:** near-zero code change; the only real cost is one `record.mjs` run (Chrome + ffmpeg, already present in this environment — verified `/Applications/Google Chrome.app`, `ffmpeg`, and `dashboard/node_modules/playwright-core` all exist) to retake the two `deny-*` GIFs/PNGs whose appearance changes, plus a re-pin and a reply comment.

**Decision verified against code:** confirmed by reading `index.html`'s script block — `DEFAULTS = { scene: 'deny', pace: 'merge', label: 'show', lift: 'subtle', path: 'straight' }`. The owner picked `pace: 'slower'`, `label: 'hide'` (don't show), `lift: 'pronounced'`, `path: 'straight'` (already matches). The engine-internal fallback defaults in `deny_motion.js`'s `check()` (`pace='merge', label='show', lift='subtle'`) are a *different* thing — a Reduce-Motion test (`deny: a fade, then the 0.2 s close; no band; the words still show`) relies on `check()`'s `label` default staying `'show'` when `planDeny({ reduced: true })` is called with no `label`. Changing that default would break a passing test for no reason the ticket asks for, so only the page's UI `DEFAULTS` changes, not the engine's.

**More capable, not more passive:** this just finishes relaying the owner's own explicit choices into the artifact he's reviewing — it doesn't decide anything for him; the empty `other` answer means there's nothing further to interpret.

## What changes and why

1. `docs/design/1738-workshop-deny-motion/index.html` — `DEFAULTS`: `pace: 'merge' → 'slower'`, `label: 'show' → 'hide'`, `lift: 'subtle' → 'pronounced'` (`path` unchanged). This makes the page open already showing what was decided.
2. `docs/design/1738-workshop-deny-motion/README.md` — change "What the owner picks" into "What the owner picked" (or similarly mark the resolved values), so the doc matches the page instead of presenting all four as still-open.
3. Regenerate screenshots via `node docs/design/1738-workshop-deny-motion/record.mjs <outDir>` and re-pin. Only `deny-merge-pace.gif/png` and `deny-slower.gif/png` actually change pixels (neither variant overrides `label`, so both currently render with the `'show'` default and will render with `'hide'` after the fix — the "↩ Sent back" text disappears, matching "Don't show it"). The three `move-*` and `deny-reduced-motion` variants explicitly set every toggle they vary and are untouched by the `DEFAULTS` edit, so those four images are unchanged — the reply says so rather than re-pinning them needlessly.
4. No change to `deny_motion.js` or its tests — verified above that doing so would contradict an existing test.
5. Reply on PR #1740 with `<!-- marvin:decisions-addressed -->`, naming the commit, confirming which two screenshots were retaken/re-pinned and why the other four stand unchanged. No Decisions section needed — the owner's `other` answer was empty, and round 3 already closed the one open question (whether a denied PR travels to "MARVIN is on it"); nothing new is ambiguous.

## Tests written first

The ticket's "How we'll try to break it" lists two cases; there's no code behavior change (only a default-value and doc edit), so these are checked as assertions/verifications rather than new unit tests, run before any edit:

1. **"The notes contradict a chosen option: say so instead of guessing."** — Verify: read PR #1740's full comment history (done above) and confirm the `other` note (04:49:21, "two different things... needs the light effect... in amber") is already satisfied by round 3's commit (04:55:13, predates these decisions) and doesn't contradict pace/label/lift/path. Re-check: the *latest* `other` decision (04:58:21, empty) has no text, so there is nothing to reconcile — confirmed no contradiction exists before editing.
2. **"The PR changed since the decisions: re-read it before acting."** — Verify: `git fetch origin feat/1738-deny-motion-mockup` and read the current `index.html`, `deny_motion.js`, `README.md`, `record.mjs` at the branch tip (done above, commit `c0372c6`) rather than trusting the ticket body's quoted snippet. Confirmed: no commit has landed between the 04:58 decisions and now.
3. **Existing `dashboard/test/deny_motion.test.js` (127+ tests) must still pass unchanged** after the `index.html`/README edits — it only runs against `deny_motion.js`, which isn't touched, so this is a regression guard, not new coverage: run the suite after editing to confirm zero diffs in pass count.
4. **Malformed/missing query params in `index.html`:** confirm `DEFAULTS` is still a complete object (all five keys present) after the edit — a missing key would make `$(k).value = state[k]` throw on page load (`state[k]` is `undefined`, assigning to a `<select>.value` silently fails rather than throwing, but `plan()` would then call `D.planDeny`/`planMove` with `state.pace` etc. `undefined`, which `check()`'s own defaulting via `{pace = 'merge', ...} = {}` would mask only if the key is *absent* from the object passed in — since `state[k]` would be `undefined` but still present as a key, destructuring default does apply for `undefined` values, so this degrades safely either way). Verified by inspection, no script execution needed since it's a static JSON-like literal edit.
5. **`record.mjs` run idempotency / concurrency:** re-running `record.mjs` is safe to repeat (it recreates its own temp dir via `mkdtempSync` and overwrites `<outDir>` files with `-y`), so a failed or interrupted first run can be safely rerun without manual cleanup.
6. **Wrong screenshot host/pinning:** re-verify against the HARD RULE in memory — PR images must go through the private-repo raw-host convention already used by the existing six screenshots (`raw.githubusercontent.com/G-Eskayo/marvin-instance/<sha>/docs/screenshots/...`), gated by `bin/gh`; the new GIFs must follow the same path convention and go through that same gate, not a different host.

## Decisions

None needed — the owner's latest decisions carry no open question and no contradiction with round 3's code.

## Task List

1. Confirm current branch state matches what's planned above: `git fetch` + re-read `index.html`, `README.md`, `deny_motion.js`, `record.mjs` at HEAD of `feat/1738-deny-motion-mockup` (guards against the "PR changed since decisions" break case) — done during planning, repeat immediately before editing in the implementation session.
2. Edit `docs/design/1738-workshop-deny-motion/index.html`: change `DEFAULTS` to `{ scene: 'deny', pace: 'slower', label: 'hide', lift: 'pronounced', path: 'straight' }`.
3. Edit `docs/design/1738-workshop-deny-motion/README.md`: update the "What the owner picks" section to state the picked values instead of presenting them as still open.
4. Run `dashboard` test suite (`deny_motion.test.js` + full suite per the full-suites-before-hand-merge rule) to confirm no regression from the two doc/config-only edits.
5. Run `node docs/design/1738-workshop-deny-motion/record.mjs <outDir>` to regenerate all six variants; diff against the committed GIFs/PNGs to confirm only `deny-merge-pace` and `deny-slower` changed pixels (lost the "↩ Sent back" text), and that the other four are byte-for-byte (or visually) identical.
6. Commit steps 2–3 together with a message naming marvin#1738 and PR #1740's decisions comment.
7. Push the two changed screenshots through the existing private-repo raw-host pinning flow (`bin/gh`-gated) and re-pin them in the PR body's `<!-- marvin:shots -->` block at the new commit SHA; leave the other four shots pinned at their current commit since they're unchanged.
8. Post the reply comment on PR #1740 carrying `<!-- marvin:decisions-addressed -->`: name the commit, state that `pace`, `label`, and `lift` defaults were carried out (`path` already matched), note the empty `other` answer needed no action, and say the two retaken/re-pinned screenshots vs. the four left standing, with the reason.
9. `marvin-show` the updated mock-up page (and/or the two new GIFs) in the reply so Gil can see the result without opening a temp path.
10. Confirm ticket #1747 self-closes once the PR carries the addressed-marker reply (per `lib/owner_decisions.py`); no manual close needed.