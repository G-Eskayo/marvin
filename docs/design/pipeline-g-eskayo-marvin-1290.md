## North-star fit

**Reuses before adding anything new:**
- `docs/design/864-projects-shipped/projects_shipped.js` — every rule for Projects and Shipped (`orderProjects`, `isCollapsed`, `sectionsOf`, `lanesOf`, `trackOf`, `stripOf`, `liveLine`, `shippedDays`, `pageOf`, `shippedLede`, `perDay`) is already built and tested (25 tests in `dashboard/test/projects_shipped_proto.test.js`) and already carries the owner's approved Decisions from PR #1052 (tiers=#935's words, lanes=line+tag, macro=life track+14 days, no-ship-step=dimmed note). I extend this file and its 25-test suite rather than forking a second copy.
- `docs/design/864-projects-shipped/index.html`, `shoot.mjs`, `README.md`, `sample_data.js` — the whole mock-up scaffold (hash-linkable state, `mockbar()` toggle buttons, Chrome/Playwright screenshot runner) stays; I extend it in place instead of starting a new `docs/design/1290-*` folder, since this is the same screen finishing its approval round, not a new design question.
- `dashboard/src/components/ProposalsSection.jsx` — its real copy (Problem/Fix/Why, tags, size/area, `★ north_star_name`, button labels, empty/error/problems/done states) is the source of truth for the Proposals mock-up's fidelity; I mirror its markup and field names in `sample_data.js`/`index.html` instead of inventing new wording (today's `proposalsView()` stub in the mock-up already shows a cruder version of the same thing).
- `dashboard/src/components/WorkshopTab.jsx`'s `WorkshopControl` — the Now·Projects·Shipped·Proposals tab order/labels already exist there; the mock-up's `VIEWS`/`control()` already matches it, so no change needed except keeping it in sync.
- `dashboard/src/lib/next_step.js`'s `buildNow` — pure, no React/IPC; I reuse it directly (imported in a small Node script) to derive real `section`/`owner`/`verb` for MARVIN's own open tickets/PRs from real `gh` data, instead of re-deriving that logic a third time.
- `dashboard/electron/main/mockups.js` — the sandbox contract (mock-up window: `marvin-mockup:` scheme only, no network, no `window.api`, and `resolveMockupPath` only ever serves files inside the mock-up's own folder on the PR's own repo+commit) is what forces the "real data" design below: it must ship as a committed static file in **this** repo, not a live fetch.

**Why this is the simplest sufficient approach:** the sandbox makes "real data behind a switch" mean a second static data file (`real_data.js`) swapped in for the sample one at render time, not a live API call — anything else would need new sandbox-escape plumbing that north star 1 (minimise resources) and the existing security boundary both argue against. Scope is also kept to MARVIN's own project: MARVIN (`G-Eskayo/marvin`) is already fully public, so its real tickets, PRs and merge history carry no privacy cost; every other catalog project (Seal Speak, finance-os, prep-labels, …) stays on the existing synthetic `sample_data.js` rows, because committing their real titles/goals into this public repo would violate [[feedback-no-private-names-in-public-repos]]'s spirit even though that memory is about people, not projects — real content from a *private* repo is the same leak. This is not treated as a style preference to ask about; it's forced by where the files must live.

**Where it spends/saves:** no React/build tooling, no server, no repeated fetches — one short-lived Node script run once (reusing the GitHub gate's `gh` wrapper, already authenticated) produces a small committed JSON/JS snapshot; opening the mock-up costs nothing at runtime, same as today.

**Phone-OS / human-experience fit:** continues folding Projects, Shipped and Proposals into one Workshop screen (north star 2); this ticket only produces the mock-up and Decisions for #864 to build from — it leaves Gil better informed before approving a build, not more passive, and it doesn't touch `dashboard/src` at all.

**Truthful motion:** a one-shot static snapshot can't honestly show "something real just happened" (`liveEvent`/pulsing stages depend on live queue/timeline state this headless script can't reach) — real mode gets accurate `section`/`stage` from real GitHub state via `buildNow`, but never claims a live pulse it can't back up. That's a forced design consequence of the existing truthful-motion rule, not a guess.

## Tests first

#1290 carries no "How we'll try to break it" of its own; I derive the test list from its acceptance criteria, #864's parent checklist (already covered by the existing 25 tests — verified, not re-tested), and the misuse categories the north-stars doc requires, extending `dashboard/test/projects_shipped_proto.test.js` (pure logic, no DOM, per the file's own convention):

1. **`pickDataset(mode, sample, real)`** (new, in `projects_shipped.js`): `mode='real'` with `real` present merges MARVIN's real project/history/proposals over the sample set, leaving every other project untouched; `mode='real'` with `real` missing/`undefined`/malformed falls back to sample and never throws; `mode='sample'` and an unknown/garbage mode (`'drop-table'`, `123`, `null`) both return sample unchanged; called twice with the same inputs is idempotent (same output, no leaked state).
2. **Real-shaping fixtures** (`fetch_real_data.mjs`'s pure shaping step, tested as a plain function, not via a live `gh` call): a `gh issue/pr list` row missing labels/milestone still lands in lane `'Unsorted'` and a valid section, never dropped; 500 synthetic rows (huge input) shape and paginate correctly through the existing `pageOf`; a malformed/empty `gh` JSON result (empty string, `null`, a truncated array) yields an explicit empty real dataset, never a silently-looks-like-zero backlog; an item `buildNow` can't place (no owner, unreadable state) still surfaces, never dropped (mirrors the existing "unknown section/tier is shown, never dropped" rule already tested for sample data).
3. **Script failure modes** (described, verified by running the script, not a unit test): no `gh` auth / GitHub unreachable when generating `real_data.js` → the script exits non-zero and writes nothing, so a bad run can never silently overwrite a good committed snapshot with an empty one.
4. **Proposals shaping**: an empty proposals array renders the existing "No proposals right now" empty state, not a blank page; a proposal missing optional fields (`technical`, `size`, `area`, `returned`) renders without those elements rather than crashing; a `problems` (unreadable file) list is capped at 5 with "…and N more," matching `ProposalsView`'s own rule; a `done` row renders the ✓ line and, when `status.ticket` is set, the "Open #N" link — when it isn't, no dead link.
5. **Widths**: extend `shoot.mjs`'s `SHOTS` so Projects, Shipped and Proposals each get a shot at 860, 1080 and 1440px; the existing `scroll > 0` sideways-scroll check (already in `shoot.mjs`) still runs against every new shot, so a width that breaks layout is caught the same way it is today.
6. **A person's mistakes**: opening the mock-up before `real_data.js` exists (e.g. a fresh checkout that hasn't run the fetch script) must not throw — `pickDataset` already covers "real missing → sample," and `index.html`'s script tag for `real_data.js` must tolerate the file being absent (checked via `typeof globalThis.RealMarvin === 'object'`, not an unguarded reference).

Existing coverage I'm reusing, not re-testing: all 25 tests already in `dashboard/test/projects_shipped_proto.test.js` (Other-first/empty, parked projects, garbage project input, saved-collapse choice, PR-only tiers, lane-less items, each ship-step state, refused approves, row with no time, page out of range) — these already answer #864's parity checklist for Projects/Shipped and stay green, unchanged.

## Decisions

<!-- marvin:decisions -->
### real-scope: Real data behind the switch — which project(s) can it show?
- [x] MARVIN only (its own tickets, PRs and merged history — already public); every other project stays on the existing sample data (shown first)
- [ ] Every catalog project, with real titles and goals from private repos committed into this public mock-up folder

### real-proposals: Does the real-data switch include real Proposals?
- [x] No — Proposals always shows the sample proposal; MARVIN's own ideas routinely touch other, private projects by nature (shown first)
- [ ] Yes, but only proposals whose `area`/project tag is MARVIN itself
- [ ] Yes, every current proposal as stored today

## Notes
Anything about wording, which widths to keep beyond 860/1080/1440, or how far "real" should go can go as a note on either question above.

## Task List

1. Extend `docs/design/864-projects-shipped/sample_data.js`'s `proposals` array to match `ProposalsSection.jsx`'s real fields (`north_star_name` instead of `star`, plus `area`, `source`, `added`, one `technical`, one `returned`, one unreadable `problems` entry, one `done` entry) — safe, already-synthetic data, no privacy change.
2. Rewrite `proposalsView()` in `index.html` to mirror `ProposalsSection`'s real layout and copy (Problem/Fix/Why rows, tags, `★` north star, action-label row, empty/error/problems/done states), reusing the existing `tag()`/`from()` "where this comes from" annotation convention already used elsewhere on the page.
3. Add `pickDataset(mode, sample, real)` (and a small `mergeReal(sample, real)` helper) to `projects_shipped.js`, replacing `const S = globalThis.Sample864` in `index.html` with `let S` reassigned via `pickDataset(st.data, Sample864, globalThis.RealMarvin)` at the top of `render()`.
4. Add a `data: 'sample'|'real'` entry to `index.html`'s `DEFAULTS`/hash state and a `mockbar()` toggle button group for it (same pattern as the existing `words`/`lanes`/`macro` groups), defaulting to `'sample'`.
5. Write `docs/design/864-projects-shipped/fetch_real_data.mjs`: a one-shot Node script (not run inside the sandbox) that pulls MARVIN's own open issues/PRs and merged-PR history via the GitHub gate (`~/.agents/bin/gh`), shapes them into `next_step.js`'s `buildNow` input and the mock-up's row schema, and writes `real_data.js` (`globalThis.RealMarvin = {...}`) into the mock-up folder — failing closed (no output file) on any `gh`/auth/network error, never overwriting a good snapshot with an empty one.
6. Run `fetch_real_data.mjs` once to produce the committed `real_data.js` snapshot, and add the `<script src="real_data.js">` tag to `index.html`, guarded so its absence doesn't throw.
7. Write the tests in "Tests first" items 1, 2 and 4 in `dashboard/test/projects_shipped_proto.test.js`; keep the existing 25 passing unchanged.
8. Extend `shoot.mjs`'s `SHOTS` list with Projects/Shipped/Proposals shots at 860, 1080 and 1440px (sample data, matching the privacy boundary above), keeping its sideways-scroll check.
9. Update `docs/design/864-projects-shipped/README.md` to describe the Proposals view, the real/sample switch and its MARVIN-only scope, and the new widths.
10. Run the screenshot script, open a draft PR with the new screenshots pinned and the Decisions section above, and show it to Gil with `marvin-show docs/design/864-projects-shipped/index.html --pr <N>`.