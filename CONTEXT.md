# MARVIN — Context Glossary

Domain terms only. No implementation details — see `docs/adr/` for decisions and rationale.

## Code organization

- **Pack**: a code-import layer a command declares in its leading `# marvin:` comment block: `core`, `pipeline`,
  `fleet`, `website`, `research`, `career`, lowest first. A command may import its own pack or a lower one. Read from
  the file, never at runtime, so not the same as an **Add-on** (ADR 0071/0072), which is a runtime feature gate.
  See `docs/agents/command-catalog.md`.

## Session continuity (in design, 2026-07-12)

- **Session bridge**: every Claude Code session's transcript includes a `bridge-session` entry
  (`bridgeSessionId`, matching the `claude.ai/code/session_...` URL format) — real, but confirmed
  by direct test to be a one-way link for the web/mobile monitoring view only. It is **not** a
  mechanism the CLI itself uses to resume a session cross-machine: `claude --resume <id>` and
  `claude agents --json` were both tested from MacBook Pro against a session that only exists on
  Mac Mini — both came back empty/not-found, purely local-file/local-process lookups. Ruled out as
  a shortcut; genuine custom automation is needed for cross-machine continuity.
- **Session transcript**: the local, per-session `.jsonl` file under
  `~/.claude/projects/<slugified-cwd>/<session-id>.jsonl` — deliberately excluded from `~/.claude`
  code sync (90MB+ of raw, private, per-session history; see [[0022]]'s `.gitignore` scope).
  Distinct from a **handoff doc** (`~/.claude/handoffs/*.md`), a hand-authored summary + resume
  prompt, which *is* synced.

## Databases (in design, 2026-10-14)

Storage plan §9 F6 (`docs/plans/storage-and-distribution-2026-10-06.md`). Databases here are for **fast access**,
not for saving space: all of MARVIN's own text is about 1.7 GB per Mac. Gil wants several databases, each with
one job, starting with the history store.

- **History store**: one queryable record of what MARVIN did on both Macs: pipeline runs and failures, launches,
  GitHub calls, errors, health checks, the disk ledger, usage. It makes the dashboard faster and gives MARVIN's
  tools real history to query, instead of each feature parsing ~20 JSON/JSONL files per Mac (over ssh for the
  other Mac). Built first. Since #621 (ADR 0080) it's `~/.agents/var/marvin.db`, the **one store per Mac** that
  also takes health, run costs and search; the old `~/.claude/history.db` is copied in once and left as a backup.
- **Pattern store**: what worked and why, so builds and designs draw on proven solutions instead of improvising.
  Overlaps the qa-agent knowledge base (Chroma, `~/.claude/chroma`), memory files and the XERJ research ticket
  (#441). Designed after the history store; not to be confused with it (history = what happened, pattern = what
  to repeat).
- **Outbox** (history store): a job's JSONL log file once the history store exists. Jobs keep appending to it;
  the loader moves its lines into the database, and trims them only once they're stored, backed up and no longer
  read from the file (ADR 0066).

## GitHub traffic ledger (GitHub repository views, clones, referrers)

**Traffic ledger** (`~/.claude/logs/github-traffic.jsonl`): daily repository traffic data from GitHub's API
(views, clones, referrers, popular paths, stargazer count) for configured repositories. Each line is one
(device, repo, date) entry; the daily fetch overwrites by-day entries idempotently. Fetched once daily by
the `github-traffic` job on the Mini, exposed in the Metrics tab's Repository Traffic section.

Configuration lives at `~/.agents/instance/config/traffic.json`:
- `repos`: list of "owner/repo" repositories to track (required)
- `launch_moments`: optional array of `{date, event, description}` markers (e.g., major release dates)
  to annotate the traffic charts with significant moments

GitHub keeps 14 daily buckets; each run records every complete UTC day it still holds (so a missed run is
backfilled) and never today's partial bucket. A later run merges into a day and never replaces a recorded number
with a failure. A day GitHub returned no bucket for has no views/clones field: a gap, never a zero. The 14-day
snapshot (referrers, popular paths, stars) is stored on the last complete day. Fetch outcomes are classified per repo: success (200), deferred (202, rate-limited), not-found (404),
forbidden (403), non-JSON response, or error. The Mini's Accounts check (`check_github_traffic_access`) reads
the last run timestamp from `~/.claude/logs/github-traffic-state.json`, written by the fetch.

## Code sync (built 2026-07-09/12 — distinct from cross_machine_merge.py's data sync)

- **Code sync**: keeping a git repo identical across MARVIN's known machines via git
  commit/push/pull, run through `code_sync.py` — distinct from **data sync**
  (`cross_machine_merge.py`), which unifies *runtime output* (qa-knowledge, research-feed,
  digests) via SSH/ChromaDB transfer, not git. The two solve structurally different problems
  (one machine's code should be everyone's code; one machine's *findings* should be everyone's
  findings, but by union/merge, not overwrite) and are not meant to share a mechanism. Two repos
  use it: `~/.agents` (GitHub remote) and `~/.claude` (a curated, allow-listed subset — memory,
  CLAUDE.md, commands, handoffs, shared backlogs — self-hosted remote, see below).
- **Bidirectional**: either machine can commit and push — no single "authoritative" machine for
  code, unlike data sync's fixed merge authority (always the stationary machine). Chosen because
  the actual goal is "work on either machine, it doesn't matter which" (the "one computer, two
  machines" vision), not because work is currently split evenly — as of today nearly everything
  happens on the Mac Mini, but the design shouldn't assume that stays true.
- **Scoped commit exception**: an explicit, narrow carve-out from the standing "never commit
  without being asked" rule (`CLAUDE.md`'s Git Safety Protocol) — automatic commit+push is
  permitted, but *only* for the two synced repos, in service of not having to manually remember
  to push after every session. Not a general loosening of the rule elsewhere.
- **Sync-log transparency**: every auto-commit, auto-push, and auto-pull writes to
  `~/.claude/sync-log.md`, checked at session start — mirrors the existing `auto-fix-log.md`
  pattern (autonomous action, no approval gate, but nothing happens silently).
- **Self-hosted sync** (`~/.claude` specifically): no third-party remote — Gil's direction was
  unambiguous ("always go with the more secure approach when it comes to sensitive information").
  A bare git repo on Mac Mini (`~/.claude-sync.git`), reached over Tailscale/SSH like git worked
  before hosted services existed. `~/.agents` keeps its GitHub remote (skill code, lower
  sensitivity); `~/.claude` holds personal memory and would otherwise put `.claude.json`-adjacent
  content at third-party risk.
- **Conflict-marker guard**: `push()` scans every changed file for literal `<<<<<<<`/`=======`/
  `>>>>>>>` lines before committing, and refuses (logs + notifies, commits nothing) if any are
  found. Exists because a stash-pop conflict can leave markers sitting in a working-tree file, and
  without this check the *next* automated push — including an unattended daily cron — would
  commit and propagate that corruption with nobody watching. See [[0022]] for the real incident
  that motivated this.
- **Union-merged files** (ADR 0076, 2026-10-26): in the synced Claude dir, the files every machine appends to
  (`sync-log.md`, `auto-fix-log.md`, `quarantine.md`, `improvement-queue.md`, `projects/*/memory/*.md`) merge with
  git's `union` driver, so a stash pop on them never stops sync. code_sync writes the rule into the clone's own
  `.git/info/attributes` before every stash or merge (fresh machines included; never into the engine repo). After a
  merge it removes exact duplicate memory-index lines and logs them; anything else union got wrong (a changed line
  kept beside its edit, a doubled heading, one memory linked twice) is a yellow Health card until the file is fixed.
  Conflicts in any other file still stop for a person. Memory notes left the union rule the same day (ADR 0077).
- **Drift fixes** (ADR 0077, 2026-10-26; the laptop's Claude dir went 4 days without a push):
  - **Partial push**: a push commits and pushes every changed file except those under a **live-edit lease** (a live
    session edited it within `session_work.LIVE_S`) and those still holding conflict markers; held files wait a cycle.
    The whole push defers only when every changed file is held. A marker file is still refused, per file.
  - **Commit before merge** (synced Claude dir only): pull commits local work first, then a real `merge --ff`; no stash
    or pop. The engine and the instance keep stash → merge → pop (their commits are code under extra guards).
  - **Keep-both resolution**: in the Claude dir, a conflict confined to `suggestions.md` and memory notes is resolved
    (note: the remote's text, then `## Also from <machine> (<date>)` with this side's other lines; suggestions: entry
    union, then re-sorted) and shown as an `auto-resolved` item on the `sync:union-review` card. Any other conflict
    still stops for a person.
  - **Stuck episode**: a repo failing push or pull for 30 min sends one `notify()`, and one "back in sync" when it
    clears (`~/.claude/logs/code-sync-stuck.json`, per machine). No per-run failure banners any more.
  - **Contained stash**: a leftover stash whose every file equals HEAD's is dropped and logged (sha kept in the log);
    any other stash is kept and the run refuses, as before.
- **Stale-code dispatch guard** (marvin#458, 2026-10-26): the ticket pipeline refuses to start any new work while
  its own `~/.agents` checkout is stale: behind origin/main by changes that landed on main more than 2 h ago
  (`failure_breaker.CODE_STALE_GRACE_HOURS`, judged by first-parent landing time), or code sync is stuck on a
  conflict or leftover stash (`code_sync._stuck_from_previous_run`). It reads origin/main as the last fetch left it
  (no network) through the same repo-state script `repo:sync` uses. A live reading, never stored: Health's
  `pipeline:breaker` card is red with the fix text while it holds, and both clear once the checkout catches up.
  Local commits ahead of origin never block. **Fails open** when origin/main can't be read (card shows
  "couldn't measure"), so one git hiccup can't halt every project; a conflict or stash still blocks. Never resolves
  the conflict. Found when a ticket needing a person was rebuilt ~122 times on a Mac three days behind main.
  **Handover**: a paused scan writes its fix text into the scanner heartbeat (`scanner_role`, `"paused"`), so the
  standby treats the primary as quiet and scans until the primary writes an unpaused heartbeat. The primary's role
  never depends on the standby (no ping-pong; both stale = nobody dispatches, both red). In the overlap hour,
  `ticket_pipeline._claim` re-reads labels after claiming and backs off if another `claimed:*` is present (at most
  one scanner keeps a ticket; a failed re-read keeps the claim).

- **Intent-vs-reality audit**: comparing documented intent (docstrings, ADRs, roadmap `[decision]`/
  `[research]` markers, memory) against actual current system state to find gaps nobody's reported
  yet — distinct from `diagnose`, which starts from a *known* symptom and root-causes it. Same
  underlying move already named in the roadmap's brain-map section (§L, "systematically surface
  where things should connect but don't"), applied to a new surface. Motivating case: the
  2026-07-09 quarantine investigation — `calibrate.py`'s own docstring said `record_label()`'s
  "intended caller" was "the quarantine review workflow, once built," and nothing had ever built
  it. That comparison is exactly this agent's job.
- **Trigger**: reactive, not scheduled or user-invoked-by-name. I (the main conversation agent)
  judge when a moment warrants it — a direct verification question I can't confidently answer, a
  noticed mismatch between something I just read (a docstring, an ADR) and observed system state,
  or Gil expressing suspicion something isn't working as documented.
- **Mechanism**: no new standalone infrastructure (not another `background_review.py`-style
  detached `claude -p` script) — dispatched via the existing `Agent` tool's `run_in_background`
  mode, which already provides backgrounding, its own safety/tool model, and a
  notify-when-complete mechanism. This is a new *skill* (trigger conditions + investigation prompt
  template), not new code.
- **Fix authority**: allowed to apply low-risk fixes, but reuses `auto_fix.py`'s existing
  safety-netted mechanism for that rather than inventing new fix-application logic — the agent's
  job is discovery and classification (is this fixable within `auto_fix.py`'s existing narrow
  safety boundaries, or does it need real judgment?), not new fixing infrastructure.
- **Output routing, by risk tier**: low-risk findings it fixes itself go through `auto_fix.py`, which
  (since 2026-10-26) fixes queued NAMING/KISS items in its own worktree on `auto-fix/<date>`, runs the
  covering tests before and after, and opens one PR a day for Gil's merge gate; it never edits the shared checkout.
  Each run is logged in `auto-fix-log.md`, same as any other auto-fix. Findings needing real judgment (like
  2026-07-09's rubric/prompt fixes — genuine design decisions, not mechanical pattern-matching) go
  to `suggestions.md` for review, unimplemented — no new dedicated findings file, reusing the
  queue that already exists for exactly this purpose.

## Value metrics (marvin#1241)

Automated measurements of MARVIN's value (cost, speed, quality) recorded continuously and published to the portfolio
when they cross an **evidence bar** (marvin#1241).

- **Value metric**: a named measurement of one dimension of MARVIN's value—e.g. `tokens-per-merged-pr`, `send-back-rate`,
  `cycle-time-days`. Each has a **direction of good** (`up` for higher is better, `down` for lower is better, `band`
  for a target range). Measured on a schedule (`on-merge` or `nightly`) or manually via CLI. Stored as snapshots in
  `~/.claude/logs/bench/metrics/value-metrics.<machine>.json` through `metrics_registry.py` (the same append-only store
  used for all subsystem metrics). Never persisted to git; each machine records its own history independently.
- **Evidence bar**: the threshold for a metric to become **public-eligible** (safe to show on the portfolio). Built on
  three dimensions: a **minimum number of snapshots** (5), a **minimum time span** (7 days), and **minimum trigger
  diversity** (3 distinct events that triggered measurements). All three must be met; a metric below the bar trends
  privately in the dashboard but never reaches the portfolio. Thresholds are decision A from marvin#1241 (recommended,
  balanced between responsiveness and robustness). Once a metric crosses the bar, it stays public in future measurements
  unless the history is manually pruned.
- **Publishing hand-off**: when an on-merge metric completes measurement, `after_merge()` checks if it's public-eligible;
  if yes and the value changed (via `metrics_registry.compare()`), it emits one event to the inbox pile `public-metrics`,
  read by the publishing loop (#1146). The portfolio consumer fetches that inbox and updates its graphs.

## MARVIN Mobile (in design, not yet built)

- **MARVIN Mobile**: the project and naming-convention name for MARVIN's native iPhone app — used
  for the repo, docs, tickets and code identifiers. Not what the user sees: the installed app's
  display name is just **MARVIN**. One app, not several — it supersedes the separately-scoped
  "voice client" from July 2026 and the roadmap's WhatsApp/Telegram companion idea.
- **Surface**: one of MARVIN Mobile's three top-level ways in — **Voice**, **Chat**, **Dashboard**.
  All surfaces talk to the same mobile backend; a surface is a view onto MARVIN, not a separate agent.
- **Voice**: the spoken surface — speech in, speech out. What July's ADRs 0001–0005 called the
  "voice client" is now this surface, not a standalone app.
- **Voice endpoint** (ADR 0075): the one place spoken words reach MARVIN — words in, a reply written to be spoken out,
  every exchange in the Thread. The Siri doorway, the Mac voice loop and the Voice surface all call it.
- **Siri doorway**: "Hey Siri, MARVIN" on a HomePod, iPhone, Watch or car runs a Shortcut that hands the conversation to
  the voice endpoint. Siri only opens the door. _Avoid_: "Siri integration" (MARVIN doesn't extend Siri, it replaces
  what Siri answers).
- **Mac voice loop**: MARVIN's own wake word ("Hey MARVIN"), local speech in and out, on a Mac with a microphone; it
  can play through the HomePods over AirPlay.
- **Chat**: the typed conversational surface — what the WhatsApp/Telegram companion idea was
  reaching for, delivered natively instead of through a third-party messenger.
- **Dashboard**: the phone's view of what the desktop dashboard shows. Same data, phone-shaped
  layout — not a pixel copy of the Electron app.
- **Mobile backend**: the process on a machine in MARVIN's Tailscale network (not on the phone)
  that the app connects to for full MARVIN — real Claude model, skills, memory, dashboard data.
- **Thread**: the single continuous MARVIN conversation on the phone, shared by Chat and Voice
  (a spoken exchange shows up as text in the same Thread). Proactive messages from MARVIN land
  here too. There is one Thread, not a list of conversations.
- **Chat tab**: a person's interactive MARVIN session running in a WezTerm pane on a Mac (marvin#1060, PRD #1058).
  Recorded by its SessionStart hook in the live session list, keyed by (Mac, WezTerm GUI socket, pane) and checked
  against the pane's tty; the pane owns the record, so /clear or a resume only updates its Claude session id. It is
  alive while WezTerm still lists the pane with that tty and its claude process runs; nothing ages it out. Helper
  tabs and one-off `claude -p` runs are not chat tabs. _Avoid_: calling it a "Chat" (the phone's typed surface) or a
  "Session" (the phone backend's rotations, or the Claude Code session id it carries).
  - **Helper pane splitting** (marvin#1077): When a chat starts a helper, two new panes can split automatically: one
    to tail the helper's transcript progress (live-rendered status), one to run this repo's test suite. Shell split is
    Cmd+D; tests split is Cmd+Shift+T (native WezTerm keybindings, in `config/wezterm/marvin.lua`). Both are best-effort
    (no failure if WezTerm isn't reachable) and silent (never shown as failures).
- **Session** (in the MARVIN Mobile sense): one underlying Claude Code session behind a stretch of
  the Thread. The backend rotates to a fresh Session on topic shift or length, carrying a short
  summary forward; Gil sees one Thread, never the rotations. Every Session is a normal Claude
  Code session, resumable from a terminal. Thread ≠ Session: one Thread, many Sessions over time.
- **Proactive delivery**: the one path by which MARVIN reaches Gil unprompted — into the Thread,
  with a push. Owns quiet hours, batching and the acted-on/ignored record. Every proactive message
  goes through it regardless of what caused it.
- **Trigger**: a thing that hands a message to proactive delivery. Event triggers (PR ready,
  ticket needs an answer, health issue, digests ready) and the calendar-gap trigger (a lull in
  Gil's schedule) are both triggers; neither is a delivery mechanism of its own.
- **Quiet hours**: sunset to sunrise at the phone's current location. Non-urgent messages are held
  and batched until sunrise.
- **Urgent**: a message allowed through quiet hours — health failures that would otherwise leave
  MARVIN (or the phone's connection to it) broken overnight. Everything else is non-urgent.
- **Online mode**: the app can reach the mobile backend. Full MARVIN capability.
- **Offline mode**: no connectivity of any kind (true off-grid). Falls back to a small
  local/open-weight model on the phone. Degraded — no skills, no memory read/write, conversational only.

## Task-dispatch (v1 built and tested; mode 2 built and applied to research-colony)

- **Task-dispatch**: a general primitive for location-transparent work execution across MARVIN's
  known devices — submit a unit of work without specifying which physical machine runs it; the
  system decides based on availability. Deliberately general, not cron-specific — MARVIN's own
  scheduled jobs (research-colony, daily-digest, cross-machine-merge) are the first real consumer
  that validates it, not the whole scope. This is the third leg of the "multiple computers, one
  computer for MARVIN" vision — distinct from data unification (`cross_machine_merge.py`) and
  single-model compute unification (`exo`, splits one model's layers across both machines
  simultaneously). Task-dispatch is about independent, separable units of work, not splitting one.
- **Work unit**: an arbitrary shell command — the maximally general choice. Both known consumers
  (running a cron script; an ad-hoc headless `claude -p` reasoning task, per the NetworkChuck/Terry
  precedent) reduce cleanly to a shell command, so the dispatcher doesn't need special-case
  knowledge of Python vs Claude invocations.
- **Machine selection**: auto-selects by liveness + current load by default, with an explicit
  target override always available (e.g. "run on mac-mini specifically because the model's already
  cached there," as happened during today's exo work).
- **Dispatch-state file**: a small local JSON file each machine maintains (`busy`, `task`,
  `started_at`), written by the dispatch-runner itself when a dispatched task starts/finishes. The
  remote dispatcher checks it over SSH before selecting a machine — precise about "is this machine
  running something *dispatched*," deliberately not raw OS-level CPU/memory load, which would need
  an arbitrary busy-threshold with no real data behind it and would flag unrelated normal use as
  "busy."
- **Three dispatch modes, only the first is v1 scope**: (1) **single-target dispatch** — pick one
  available machine, run there, get the result back; the foundation the other two need, and the
  only mode designed/built in this pass. (2) **fan-out + merge** — run the *same* task on *both*
  machines independently (diversity of results, not failover — two independent runs can surface
  different findings), collect once both finish, merge/dedupe/reprioritize by reusing
  `cross_machine_merge.py`'s existing LLM-merge logic directly. (3) **exo-scheduled dispatch** —
  for work needing genuine split compute (not just parallel independent runs), route through `exo`,
  with real scheduling/visibility so it can be monitored happening, not silently kicked off. Modes
  2 and 3 are logged as the immediate next extensions, deliberately not built now — single-target
  dispatch's interface should stay composable enough that they layer on without reworking it.
- **Result handling (single-target dispatch)**: supports both — fire-and-forget for cron-style
  replacement (the dispatched script writes its own output, e.g. research-feed, nothing needs to
  block waiting), and synchronous wait-and-capture for an interactive ask ("run this on whichever
  machine's free and tell me the result"). Caller picks per-call, not a global setting.
- **Failure handling**: fails loud, no automatic retry-elsewhere in v1 — if nothing's available, or
  the selected machine drops mid-task, the failure is reported clearly (matches the day's whole
  theme: hook-errors.log, cron-health.md, quarantine.md all exist because silent failure is the
  recurring real problem). No auto-retry because arbitrary shell commands aren't guaranteed
  idempotent — retrying blind risks double-running something that shouldn't run twice.
- **v1 build scope**: the dispatch primitive itself, proven against a real test task — not a
  rewiring of the existing cron jobs (research-colony, daily-digest, cross-machine-merge) to use
  it. Migrating live, currently-working production jobs onto a same-day, freshly-built mechanism is
  real risk for no immediate benefit; prove it solid first, migrate one job at a time later.
- **Primary automation host** ([[0032]], 2026-09-01): `ticket-pipeline`'s own scanning cron moved to
  mac-mini (always-on) rather than macbook-pro (sleeps/closes between naps) — `select_machine()`
  itself needed no changes, since it was already machine-agnostic. `dashboard-webhook` runs on both
  machines until G-Eskayo/marvin#112 (env-aware webhook URLs) ships and makes consolidating it onto
  mac-mini actually safe.

### Fan-out + merge (mode 2), first application: research-colony

research-colony already runs independently on both machines (two separate launchd triggers, 09:00
daily) — this is redundant *by design*, not a bug: Gil wants two independent runs specifically
because "having two different agents doing it each day could mean we get more valuable
information." `cross_machine_merge.py` already merges the resulting research-digest via an LLM
pass, but on a **fixed 30-minute buffer** (fires at 09:30, just hopes both machines finished by
then) — a real, current fragility, not a hypothetical one.

- **Orchestration shape, resolved 2026-07-08**: layer on top of the existing independent triggers,
  don't replace them with a single orchestrating dispatch point. A single orchestrator would be a
  new single point of failure for *triggering* — if it's asleep, work wouldn't start anywhere that
  day, which is worse than today's actual resilience (both machines already try independently
  regardless of the other's state).
- **Completion signal, resolved 2026-07-08**: event-driven, not polled. Each machine's research-
  colony run executes through task-dispatch's local self-targeting (gets busy/done tracking for
  free via the existing exit-trap mechanism, zero changes needed to `run_colony.py` itself). That
  same exit trap, on completion, checks the *other* machine's dispatch-state: if it's also done,
  trigger the merge right then — "last one out closes the door," no fixed wait, no polling loop. If
  the other isn't done yet, do nothing; its own completion-check will catch the both-done condition
  when *it* finishes.
- **Merge authority stays fixed**: the merge itself always runs on the stationary machine (Mac
  Mini), matching `cross_machine_merge.py`'s existing rule. If the MacBook Pro is the one that
  finishes second, it dispatches the merge *to* the Mac Mini via task-dispatch rather than running
  it locally.
- **Fallback safety net**: the existing 09:30 scheduled trigger stays, but becomes a backstop, not
  the primary mechanism — it checks whether today's merge already happened via the event-driven
  path (an existence check on the expected `{date}-merged.md` output file guards against double-
  triggering) and only acts if it hasn't, proceeding with whatever's available, same graceful-
  degradation behavior `cross_machine_merge.py` already has for a genuinely unreachable machine.

## MR pipeline (in design, 2026-08-19)

- **MR pipeline**: the mechanism by which MARVIN's own autonomous/background-initiated work (self-
  improve sweeps, daily-digest/research-colony findings, anything that currently lands in
  `suggestions.md`/`quarantine.md`) gets carried through requirements → design → tasks → sandboxed
  implementation → a pull request, so Gil's review step becomes "approve/adjust/deny a real diff"
  instead of "approve/adjust/deny a prose suggestion." Explicitly does **not** cover live,
  interactive coding sessions — those stay direct-to-working-tree, since Gil is already hands-on by
  definition whenever he's driving the conversation.
- **Ticket backbone**: the MR pipeline's ticket layer is built on the existing, already-wired-but-
  never-turned-on GitHub Issues system on the `~/.agents` repo (`G-Eskayo/marvin`), using the
  `to-prd`/`to-issues`/`triage` skills as-is rather than a new bespoke store — `to-prd`'s User
  Stories section, `to-issues`'s HITL/AFK tracer-bullet breakdown, and `triage`'s state machine
  already cover most of what this pipeline needs; it extends rather than replaces them.
- **Sandbox isolation** (tentative default, not explicitly re-confirmed after the conversation moved
  to metrics — revisit if this turns out wrong): git worktree isolation (`EnterWorktree`/
  `ExitWorktree`), not a full VM/container per run. Protects code; does NOT automatically protect
  shared local state (ChromaDB collections, `settings.json`, launchd/cron) — a given ticket's
  verification step is responsible for copying/stubbing whatever shared state it actually touches.
- **Verification / trust mechanism**: before an MR is ever raised, the agent runs inside the sandbox
  in a tune-and-compare loop against **per-subsystem living metrics files** (formalizing the
  `bench/RESULTS.md` pattern route.py's classifier work already uses — baseline, change, re-measure,
  iterate until it's actually better, not just different), indexed from one lightweight central
  pointer file. This comparison is what makes the MR trustworthy regardless of which model produced
  the diff — trust lives in the verification step, not in the model tier.
- **Execution model tier**: flagship Claude models (Sonnet/Opus) handle planning (ticket → PRD →
  design → tasks); execution of the tasks themselves defaults to **Haiku** for now (same harness,
  ~60% cheaper, already wired via `route.py`'s routing table) — true local/Ollama-driven execution
  is deliberately deferred to a v2 effort, since no tool-using harness exists yet that can drive an
  arbitrary local model through file edits/tests/git (this is the same still-open
  "model-adaptive harness" `[decision]` already sitting in `marvin-roadmap.md` §D). Not folding that
  build into this pipeline's critical path.
- **MR-ready notification**: uses the existing `PushNotification` tool (Remote-Control-connected →
  pushes to Gil's phone) rather than a new dedicated bot — confirmed by Gil to already fire
  correctly from cron-triggered background jobs, not just live interactive sessions. No Telegram/
  WhatsApp bot needed unless this stops being sufficient later.
- **Approve action**: the MR-approval dashboard is a trigger, not a queue — clicking approve fires
  an n8n webhook that runs `gh pr merge` directly, no live Claude session required for the merge
  itself. "Deny"/"adjust" are different in kind (judgment calls, not mechanical actions) and still
  need their own resolution.
- **PR evidence schema**: every MR-pipeline PR — whether autonomously raised by `mr_raiser.py` or
  manually raised via a live ticket-pickup session — follows one fixed, structured body format
  (metrics comparison, test results, dev-environment evidence, links back to the originating
  ticket's requirements/design rather than duplicating them into the PR itself), so the dashboard's
  MR-review detail view has exactly one shape to parse regardless of how a PR came to exist. v1
  requires every section present on every PR. A later iteration is expected to make section
  requirements *adaptive per-ticket* — e.g. a future n8n classifier node deciding a pure backend
  ticket doesn't need dev-environment evidence — but that's explicitly deferred, not designed now:
  build the fixed structure first, make it adaptive later.
- **Dashboard hosting, revised**: not Claude Artifacts (cloud-hosted) after all — Gil's direction is
  a **natively-run app on both machines** (Mac Mini + MacBook Pro), since the metrics data is
  already local; no reason to round-trip it through the cloud. The MR-review dashboard and the
  metrics scorecard are converging toward **one app with multiple tabs**, explicitly expected to
  grow a third tab for MARVIN activity/log detail and evolve into a general MARVIN health-check
  monitor over time — purely functional (checking on what MARVIN is doing, legible to a lay person).
  Distinct in purpose from `brain-map` (giving MARVIN a sense of life/growth to watch over time as a
  companion visualization) — neither replaces the other, but they're allowed to converge or relate
  as part of the same larger story of MARVIN over time, not walled off from each other by default.
  The anticipated third tab is now in progress as the "Activity" board (G-Eskayo/marvin#109's PRD)
  — the GUI itself still runs on both machines as originally decided here; only its webhook/refresh
  data-source URLs become device-aware ([[0032]]), not the app's own location.
- **Dashboard tech stack**: Electron + React, matching [[project-finance-os]] (Gil's other native
  app) — chosen specifically for cross-platform portability as more machines join MARVIN's known
  devices, e.g. [[project-third-node-kali-hackintosh]]'s deferred Linux node. Portability applies to
  the UI shell; the data layer underneath (launchd vs. a Linux scheduler, OS-specific paths) would
  still need real per-OS handling whenever a non-macOS node actually comes online — not solved by
  the framework choice alone.
- **Ticket trigger**: `suggestions.md`/`quarantine.md` stay exactly as they are today — the cheap,
  lightweight pre-ticket triage stage for every raw finding from `self-improve`/`daily_digest`/
  `research-colony`. Promotion into a real GitHub ticket (which kicks off the full requirements →
  design → sandbox → MR pipeline) reuses their **existing** priority sort and `tau` calibration as
  the automated threshold — no new scoring mechanism to build, and no manual per-item "make this a
  ticket" step, per Gil's direction to automate start-to-finish. Gil's real checkpoint stays the
  MR-approval dashboard, not a pre-promotion gate.
- **Build-type ticket**: a ticket implementing something that didn't exist before (a new feature,
  tab, flag) — there is no prior baseline to improve on. Distinct from a **tunable-subsystem
  ticket** (e.g. improving route.py's classifier accuracy), where a real before/after metrics
  comparison is the natural verification. A build-type ticket's "passing" gate is mechanical
  (tests pass, build is clean, nothing else regressed) rather than a metrics-improvement
  comparison — resolved 2026-08-28 to keep `metrics_registry.compare()`'s single interface
  (verdict must be "improved" to pass) usable for both cases without forking it, by feeding it a
  trivial pass/fail-shaped metric for build-type tickets rather than adding a second code path.
- **MARVIN quality/usage tracking** (separate open thread, not part of the MR pipeline): ambient
  tracking of how well MARVIN performs and how much it's actually used across *every* Claude Code
  session — not just headless ticket runs. Explicitly distinct from a build-type ticket's
  passing gate (one PR's tests vs. MARVIN's overall behavior). Nothing collects this data today.
  See [[project-marvin-tool-invocation-metrics]] (memory) — the same idea, raised independently
  during an earlier Instagram-triage session the same day. Deserves its own dedicated design pass,
  not a tangent inside the MR pipeline's build.
- **MARVIN version**: one combined semver identity for the whole `~/.agents` repo (not per
  component — the dashboard app's own `package.json` version is separate, not yet reconciled with
  this), read from a root `VERSION` file. Bump type comes from the merged ticket's labels
  (`enhancement` → MINOR, `breaking-change` → MAJOR, neither → PATCH), not from a human decision at
  merge time — resolved 2026-08-28 specifically because Gil wants something a human recognizes as
  a version, not a raw commit SHA. A `CHANGELOG.md` entry (title + PR link, human-readable) is
  generated alongside every bump.
- **Ticket design doc / task list**: the planning artifact a ticket's execution phase produces
  before writing any code — grounded in the current state of the files it expects to touch (read
  fresh, not guessed), covering the ticket's "What to build" and every acceptance criterion. A
  task list is derived from it, and execution works from that task list rather than a raw prose
  plan. Both are committed as files inside the ticket's own worktree/branch — part of the PR diff,
  reviewed by the same merge-time gates as the code (see [[0029]]) — not written direct to
  `CONTEXT.md`/`docs/adr/` the way a live grilling session does it. Resolves issue #69's question
  ("design the designing"), scoped specifically to `ready-for-agent` tickets.
- **Guiding framing**: the whole pipeline is explicitly meant to work like the scientific method —
  suggestion/quarantine finding = hypothesis, sandboxed execution = controlled experiment,
  metrics-comparison (see Verification/trust mechanism above) = measurement, the MR = the write-up,
  Gil's approve/deny = peer review. Not just a metaphor — it's the actual justification for why the
  sandbox and the metrics-comparison step both exist as hard requirements, not nice-to-haves.
- **Answers are the approval** (decided with Gil, 2026-10-30): a PR that asks for Decisions has one button, named by
  the answers. All answers match what's built: **Merge with these answers** (saves them and merges in one press). Any
  answer changes something, or a note is typed: **Send back with answers** (MARVIN rebuilds; the PR returns as a
  normal review). A mock-up or plan PR, with nothing to merge: **Send answers**, laid out like a ballot. The option
  that was built is pre-selected on screen but never ticked in the PR until Gil presses the button.

## Auto-merge (designed 2026-10-09, #332, ADR 0064)

Why: a pipeline PR waits a median 9.4 h for Gil's Approve while building takes ~25 min, and only 5 pipeline PRs have
ever been closed unmerged. Gil approves almost everything; the wait is the cost.

### Language

- **Auto-merge**: a PR merges without Gil's Approve because it is low-risk; Gil sees it in a summary afterwards.
- **Low-risk**: judged by **what a PR touches**, not its size (size only as a generous sanity cap). Green checks,
  the merge gate passing and a green main are always required.
- **Owned area**: a process Gil has handed to MARVIN to run and improve: pipeline workings (scanner, agent
  instructions, conflict repair, evidence checks), background jobs (digests, research colony, self-improve, sweeps,
  morning brief, skills), ticket and board upkeep (triage/priority/tagging rules, catalog, boards, docs, READMEs,
  lexicon, the map), and Health + Metrics (fixes; its redesign, #279, is a separate session). Its low-level tickets
  auto-merge.
- **Core area**: always waits for Gil, whatever the ticket: the merge gate and auto-merge itself (so it can never
  loosen its own rules), hooks / settings / permissions, sync, secrets, and anything that deletes files.
- Gil's standing boundary (2026-07-08): MARVIN owns its own systems' fixes and improvements, "things that don't affect
  core files or deleting my files".

### Decided so far

- What a PR touches decides, not how big it is.
- The four owned areas above; the core area above.
- **Other projects earn it with a trust ramp**: a test command Gil trusts and dispatch on; the profile names the
  project's own core paths (always ask); the first **5** pipeline PRs wait for Gil, and if all merge without a denial
  and nothing breaks after, auto-merge switches on for that project. A denial or a merge that breaks its tests resets
  the ramp to 5. **finance-os always asks** (real financial data).
- **A test tries to break it** (Gil's definition of TDD here): every feasible way a person or the system could use
  *or misuse* the change, checking it behaves appropriately: bad, empty, huge and malformed input; each dependency
  failing (network, GitHub refusing, disk, missing or corrupt files); repeats, concurrency and wrong order; wrong
  permissions or machine; stale state; a person's mistakes. Tested against the real collaborator's rules wherever a
  mock could hide them. Outward-facing work is also attacked like an adversary would. Enforced at five gates (ADR
  0063): ticket section, verify, a mutation check (≥ 80 % of planted bugs caught to auto-merge), a commit check for
  direct commits (a stated reason to skip), and the Health trend.
- **Hearing about it**: an "Auto-merged" list in the dashboard, each with a one-click Revert; the morning brief opens
  with one line ("auto-merged since yesterday: N, all green"); a phone push only when something goes wrong (a revert,
  main red, a trust ramp reset).
- **Revert** (for now): undoes at once (a revert commit after a quick test run, no Approve wait); asks Gil for an
  optional one-line reason (what #73's learning step uses); sends the ticket back with that reason as its new
  requirement; resets the trust ramp for that area or project (its next 5 PRs wait for Gil).
- **Safety brake**: auto-merges go one at a time, each waiting for main-health to pass on the previous one; a red main
  pauses all auto-merging everywhere (phone push naming the likely PR) until main is green again; when the red appears
  within 30 min of an auto-merge and that PR's own tests fail on main, it is reverted automatically, once per incident
  (if that doesn't fix main, everything waits for Gil); no quiet hours.
- **The governor** (Gil's addition; #327 widened): an observer over the whole system that sees which sections are busy
  (ticket builds, auto-merge, research, background jobs, live sessions) and their priority, knows the limits (GitHub
  allowance, machine load, token budget, review backlog), and sets each section's dial: open it up when resources are
  free, throttle lower-priority sections when they are tight. Auto-merge pace is one dial (one at a time by default).
  The throttle button is the governor's on/off.
- **Switching on**: 3 days of **shadow mode** on the mini (where merges happen; laptop use doesn't matter): every PR
  card shows what auto-merge would have done and its mutation score while Gil keeps approving. Then a report (would
  have merged N; any Gil would have denied) surfaces in the next session's start report, the morning brief and an MR
  Review banner. Auto-merge switches on **only when Gil says yes**; until then it keeps shadowing.
- **Deciding the area**: one readable rules file lists owned and core paths; the rules file is itself core (auto-merge
  can never widen its own permissions); one core file anywhere in a PR makes the whole PR wait. **New folders need no
  permission** (Gil): a new folder inherits its parent's area; a brand-new top-level folder counts as owned, but at
  most 3 a week auto-merge (past that, they wait: a burst of folders usually means sprawl). Health tracks file, folder
  and repo-size growth, and the output-contracts check (#305) flags files nothing reads, so growth stays bounded.
- **Dependencies and size**: adding or upgrading a dependency (package.json, requirements, a Swift package manifest)
  always waits for Gil (supply-chain trust); more than 1,500 changed lines (tests included) waits too (the ticket was
  probably too big). Design complete: ADR 0064.

## Dashboard app — Files tab (in design, 2026-08-27; folded into Docs 2026-10-21, #403 / #570)

- **Folded into Docs** (marvin#570 "Docs: fold the Files tab into Docs", decided in #403, design
  `docs/plans/docs-files-merge.md` §0): there is no Files tab any more. Each outbox item shows in the Docs tab under
  the project it is matched to, as a **Deliverable**; what no project claims is **Unsorted**. The history below is
  kept for the reasoning; `outbox.js` and its guards are still the only way into `~/.claude/outbox`.

- **Files tab**: a read-only viewer tab in the MARVIN dashboard (`~/.agents/dashboard`, alongside
  the already-shipped Metrics and MR Review tabs) for browsing files MARVIN produces as
  deliverables. Not a general filesystem browser and not an editor — those were both explicitly
  ruled out early. Kept as its own tab rather than folding into the planned "MARVIN activity/log"
  progress view (G-Eskayo/marvin#82) — the two serve different jobs: the Files tab shows *what
  MARVIN produced*, the activity tab (not yet built) shows *what MARVIN is doing*.
- **File view** (marvin#402, 2026-10-21): every outbox file shows in its most readable form through one component,
  `FileView` (also renders the Docs tab's documents, so #403's merge-or-not reuses it). Main (`outbox.js`) decides the
  kind from the name and checks the bytes: images go as `data:` URLs (sniffed, so a text file named .png is a card),
  markdown's relative images come through `outbox:image` (resolved against the file's folder, same traversal guard),
  PDFs use pdf.js's own viewer component (`PdfView`: PDFViewer with text, link and form layers and find) in the
  dashboard's dark style, with our toolbar (page n of N, outline, zoom, find, full size, Open in Preview). Chromium's
  embedded viewer was rejected by Gil 2026-10-21 as clashing; then he asked for its interactivity back for large PDFs.
  Pages set up lazily (`disableAutoFetch`), rendered only when viewed; PDF JavaScript never runs; links leave only as
  http/https/mailto via `outbox:openLink`; form edits are never saved. HTML renders in `<iframe sandbox="" srcdoc>` behind a deny-all CSP (no scripts, no
  network), CSV/TSV as a table. Anything else, too large or unreadable: a card with name, kind, size, Reveal in Finder.
- **Image viewer**: one full-size viewer (`ImageViewer`) for MR Review, Docs, Files and Portfolio. ✕, Esc or a click
  outside the picture closes it; pinch / ⌘-scroll / + − Fit 100% / double-click zoom; tall screenshots open
  fit-to-width. Gotcha behind "✕ doesn't work": the header strip is a `-webkit-app-region: drag` title bar, and
  Electron hit-tests drag regions above the page, so any overlay drawn over the header must declare `no-drag`.

## Vitals (v5 grilling with Gil, 2026-10-29)

- **Vitals**: the one place that answers "is the system behaving the way we want, and if not, why, where and how do
  we fix it". It replaces the Health and Metrics tabs. It is also the **portal** where problems get fixed, not just
  seen. It covers everything we build that needs monitoring (MARVIN, and the features and products built with it),
  not only MARVIN. It shows what is real, live, and independently of whatever it monitors.
- **Healthy**: three measured things together:
  - **Independence**: how much of the work runs without paid services, at the same quality and latency.
  - **Flow**: every budget is used up to just before its limit, and no capacity runs out.
  - **Nothing broken silently**: the precondition for the other two.
- **Flow** (Gil's "like a river"): MARVIN throttles itself, the agents and the experience *just before* a limit, so
  work keeps moving and never hits the wall. Using a budget to about 99% is the goal; hitting 100% (a refusal, a
  throttle, a stalled queue) is a failure.
- **Budget vs capacity**: a **budget** is a use-it-or-lose-it allowance (the Claude plan's usage window, the monthly
  API credit, GitHub's hourly calls, our own machines' idle compute), where unused is waste. A **capacity** is space
  that must stay free (disk, memory, thermal headroom), where nearly full is a stall about to happen. Flow means
  budgets near their limit and capacities below their safe line.
- **Soft line and hard line** (of a budget): at about 90% (soft line) MARVIN sheds low-priority background work;
  at about 99% (hard line) it starts nothing new and lets running work finish. Interactive sessions are throttled
  too, after background work and in steps: at the soft line their sub-agents and mechanical steps move to a
  cheaper model and a one-line notice shows; near 95% they warn before starting anything big and offer to queue it
  or run it on the API credit; at the hard line a big task needs Gil's yes. Nothing is cut off mid-task.
- **Pace** (of a budget that expires, like the API credit or the weekly plan limit): projected spend to the reset
  date. Under pace, queued work is pulled forward; over pace, it is slowed, so the budget lands near its limit.
- **Plan reading**: one row of the Claude plan's own meters (5-hour and weekly used %, and when each resets), as
  Claude Code reports them, in `~/.claude/logs/plan-usage.jsonl` (`lib/plan_usage.py`). A row is written only when a
  meter changes. No reading means "not enough data", never 0%.
- **Unused window** (of the 5-hour limit): five whole hours this week when no 5-hour window was running, so a
  window's worth of the plan could have been used and wasn't. A **nearly unused** window ran but peaked under 10%.
  When 5-hour windows hit the limit while the week is projected to end under 100%, the 5-hour limit is the
  **binding limit**: it is costing weekly allowance.
- **Plan first** (billing, Gil 2026-10-30): every build runs on the Claude plan while it has room, however many run
  at once. A run that hits the plan's usage limit retries at once on the API credit, and that Mac stays on the credit
  for an hour before trying the plan again (`dispatch_concurrency.plan_limited`). A spent credit falls back to waiting
  for the plan. A mark also expires as soon as this Mac's plan-usage log shows a newer 5-hour window has opened, not only
  after the hour. Each switch is a line in `~/.claude/logs/builder-billing.jsonl`.
- **Fix level**: every fix Vitals offers is one of three. **Auto**: low-risk, reversible, touches only MARVIN's own
  state; MARVIN runs it at once and reports it. **One tap**: a button Gil presses (spends a budget, touches another
  project, or is hard to undo). **Decision**: a real choice with options. An auto fix that fails twice drops to one
  tap, with the reason.
- **ROI** (for MARVIN): measured by the north stars, as Independence and Flow over time, not as a separate hours
  ratio.
- **Monitored system**: MARVIN, plus anything MARVIN is connected to: work MARVIN does on a project (its
  pipeline, agents and helpers), and products MARVIN runs or keeps updated (the portfolio site, whose purpose is to
  stay current with what we're working on). A product that runs on its own with no tie to MARVIN is *not* one:
  the Seal Speak app itself isn't watched, but the agents working on Seal Speak are.
- **Purpose (of a monitored system)**: the one job it exists to do, stated as a signal that can be measured, e.g.
  the portfolio site's "every active project's page reflects work merged in the last 30 days".
- **Missed purpose**: a monitored system that is running without errors but not doing its job. Vitals shows it in
  amber at the top of that system, with the reason and a fix. It is red only when it has also blocked something
  else (a deadline, another system). It is not the same as a **decision**: a real choice for Gil (retire a producer,
  lower a target), which goes to the decision lane.
- **Independence** (measured): for each kind of work (coding tickets, research, review, embeddings and search,
  transcription, voice), the share of runs done on our own machines and models. A run counts only if it holds the
  bar: quality within 5% of the paid baseline and latency within 1.5×. These are starting bars; *beating* the paid
  baseline on both is a stretch north star. Paid thinking (the Claude plan, the API credit, other paid models) still
  does part of the work and is counted, but the direction is always less of it.
- **Outside dependency**: rented infrastructure we rely on but don't think with (GitHub, Tailscale, ngrok, hosting,
  the Apple developer account). Tracked separately from Independence. The aim is that builds lower it over time.
- **Truthful motion** (the live map and Vitals views): nothing moves unless something real happened, at a speed a
  person can follow. A part lights when it works and stays red when it fails until it passes. A link lights only
  when real traffic crosses it. Idle parts are still. The camera never moves by itself.
- **Body and Work** (the map's two halves): **Body** is what MARVIN is made of, grouped by the Vitals regions.
  **Work** is what MARVIN is working on: one node per monitored system or project, holding its **workers** (chat
  helpers, pipeline builders, spawned agents, the scheduled jobs that serve it) and the files they touch. Links
  between the halves are real traffic.
- **Worker**: anything that does work on a project while it runs: a chat helper, a pipeline builder for a ticket, an
  agent a session spawned, a scheduled job. Different from the **Autonomous Agents** branch of today's map, which is
  only the scheduled jobs.
- **Worker lifecycle on the map**: a worker shows only while it runs. One that finishes cleanly leaves at once (its
  history is in Activity). One that dies stays red until a retry passes, its ticket closes or its PR merges, or Gil
  dismisses it: the map shows what is actually unresolved, never settled history. Scheduled jobs follow
  the same rule: visible while running, red if they failed, otherwise not shown. Nothing fades.
- **The map as background**: the live map is the backdrop of MARVIN, not a page you open. The desktop wallpaper and
  the dashboard show the same map, kept identical, and Vitals sits on top of it.
- **Map colour**: each region and the Work half has its own clearly different hue, so a colour says what a part is
  without a legend. Red (failure) and amber (missed purpose) are reserved. Brightness shows activity.
  **Shape** is a second cue for every part (what kind of thing it is), whatever the colour, because it reads
  faster.
- **Vitals tab layout**: a verdict line (healthy or how many things need Gil, Independence, Flow) and a "what needs
  you" column, worst first, with the live map. Whether the column sits over the map or below it is still open.
- **Leaf node**: the outermost parts on the map (files, functions, sub-agents). They light when touched, the same as
  any other part.
- **Listening sign**: the map's mark that it is still hearing from the parts that report to it. When a producer
  stops reporting, its part goes grey ("not hearing from it"), so a quiet system and a deaf one never look the same.
- **Peer watch**: the Macs check on each other, over the link they already share (Tailscale), on triggers, never on
  a timer: each sends a word when something changes and when it goes to sleep, and a Mac that goes quiet without
  saying so is flagged by the other. It is how Vitals stays independent of the Mac it runs on.
- **Stale verdict**: the verdict line carries its age, and turns amber once it is older than the sweep should allow.
  A verdict is never trusted past its age.
- **Common cause**: failures that share one root (main is red, so every build fails) fold into one row in "what
  needs you" ("main is red · 15 builds blocked"), with the blocked parts under it. The map still marks each one.
  See `lib/common_cause.py` (ADR 0084).
- **Unstable**: a check that keeps flipping between passing and failing. It shows amber as unstable instead of
  blinking, so the map's motion stays truthful.
- **Stage view**: the map and Vitals as shown to someone else (a demo, a screen share). Names of tickets, files and
  private projects are hidden; only shapes, colours and activity show.
- **Fix work** (and the budget lines): an auto fix is not new work. It passes the hard line, because a fix is often
  what frees room for work (clearing a cache, freeing memory).
- **Reversible** (of an auto fix): every auto fix leaves a record of what it changed and an undo. A fix that can't
  be undone fully is not auto; it is one tap.
- **Throttle badge**: the badge an interactive session shows while it is throttled, with its step, so a slowdown
  never looks like a bug.
- **Hand work**: work Gil does outside the pipeline (a push, closing a ticket). Vitals counts it and clears the
  reds it resolves, the same as pipeline work.
- **Watcher cost**: what the map and Vitals themselves use (CPU, GPU, memory). Shown in Energy like any other part,
  never hidden.
- **Not enough data yet**: the state of a measure that has no baseline or history (a new install has no paid baseline
  and doesn't know its plan's limits). Never shown as 0% or as healthy.
- **Menu bar meter**: a small MARVIN item in the macOS menu bar, there from login whether or not the dashboard is
  open. In the bar: this Mac's CPU and GPU as two tiny live bars and a dot in the Vitals verdict colour. Clicked:
  every Mac's CPU, GPU, memory and thermal, its top processes, any Mac asleep or gone quiet, and a way into Vitals.
  It reads the same numbers as Vitals, so the two never disagree.
- **Dead and stuck** (of a worker): **dead** means its process ended without finishing; it is red at once. **Stuck**
  means alive but with no **progress** (its log or transcript grew, a commit landed, it moved stage) for longer than
  its limit: a builder or chat helper 15 min (amber) and 45 min (red), a spawned agent 10 and 30, a scheduled job 3x
  and 6x its usual run. **Can't tell** (its Mac is asleep or out of reach) is grey, never red.
- **Progress check**: when a worker reaches a limit, MARVIN looks at it before calling it stuck (is it running tests,
  using CPU, talking to the network). If it is really working, it goes back to green and its limit starts again. A check can reset a worker at most
  twice without real progress; the third time it goes amber anyway ("busy but not advancing").
- **Dismiss and mute**: **dismissing** a red item clears that one occurrence; if the same failure happens again it
  comes back red, marked "seen before". **Muting** keeps a known failure quiet until an end date, and the mute itself
  shows in Vitals. Neither ever hides a failure invisibly.
- **Recurring issue**: a failure that keeps coming back. Vitals counts every occurrence so recurring ones can be traced
  to their root and fixed. The third dismissal of the same failure becomes a decision: fix the root, mute it, or
  retire the check.
- **Shared truth**: one owner per kind of thing, not "the Mini wins". GitHub owns PRs, tickets, claims and its call
  allowance (each Mac only holds a copy; the newer read wins). The Mac mini owns merges and the shared sync repo.
  Each Mac owns its own load, tokens, sessions and failures. Whether a Mac is alive is owned by the others. Each Mac
  pushes its own activity to the others as it happens, so every map shows the same work with no hub.
- **Mac state**: **awake**; **asleep** or **off** (it said so before it went: calm, with "last seen", never an
  error); **gone quiet** (it dropped off without a word). A laptop that is asleep or off is never shown as dead or
  failing. Only an always-on machine (the Mac mini) turns red, and only after a grace period.
- **Machine health**: each computer's own load (CPU, GPU, memory, thermal) shown in Vitals per Mac. It belongs to
  MARVIN's health because the point is for the computers to work together as one; work should go to whichever Mac
  has room, and to the GPU where it can.


## Health monitoring (in design, 2026-10-01)

- **Check**: a single, named assertion about one piece of a monitored system (see Vitals) (a token
  file, a ChromaDB collection, a dispatch lock, a cron job) that resolves to a severity plus a
  human-readable detail message. The atomic unit of the whole system — everything else (coverage,
  the dashboard tab, the anomaly layer) is built out of a growing list of these.
- **Severity**: a check's result, one of five states. 🔴 **red** — actively broken right now.
  🟡 **yellow** — degraded or stale-by-design (e.g. a documented fallback is in use), not broken.
  🟢 **green** — verified healthy as of the last run. ⚫ **unmonitored** — a real, discovered piece
  of infrastructure with no check registered for it at all; distinct from grey, since it isn't a
  staleness problem, it's a coverage gap. Grey is not a fifth discrete severity — see Staleness
  gradient.
- **Staleness gradient**: a visual dimension layered on top of a check's last-known severity, not
  a severity itself — as `now - last_checked` grows past that check's own declared tolerance, its
  color desaturates toward grey. A check that has never run at all renders as pure grey with no
  color underneath. Each check declares its own tolerance (a daily cron check tolerates a day; a
  storm-detection check should grey out within ~30 minutes) — decoupled from how often the
  scanner itself runs.
- **Coverage**: the fraction of MARVIN's actually-existing infrastructure (every real launchd job,
  every registered machine, every synced repo) that has a matching check registered, computed by
  enumerating those sources directly rather than against a hand-maintained list — the existing
  `cron_health.py`'s `JOBS` dict is the cautionary example: 5 hand-listed jobs against 14 real
  ones, silently missing `ticket-pipeline` the entire time it was spiraling. Coverage closes gaps
  in *named, enumerable* things; it cannot discover a category of failure nobody has instrumented
  at all (the unmonitored marker only fires for things the system can see exist).
- **Numeric-anomaly check**: a check that emits a tracked number (not just a severity) — a
  comment-posting rate, a log-growth rate, a process count — recorded as a time series via
  `metrics_registry.py`'s existing baseline/current/compare primitive (previously used only for
  ticket code-quality metrics). Flags a sharp deviation from the metric's own rolling baseline
  generically, without anyone having pre-written a rule naming the specific failure shape — how a
  ticket retry storm's comment-velocity spike would be caught without a "storm detector" ever
  having been written.

## Entity IDs (ADR 0079, accepted 2026-10-27, marvin#697)

- **Entity ID**: the one name every part of MARVIN uses for the same thing (an ADR, a ticket, a project, a memory note).
  It has the form `kind:key`, for example `adr:0070` or `ticket:G-Eskayo/marvin#691`. It is **derived** from what a
  system already holds (a path, the text "ADR 0070", a ticket reference). It is never assigned or stored.
- **Alias**: another name for an entity that can't be derived, for example "Seal Speak" for `project:clarity-captions`.
  There is no central alias table. Each project declares its own aliases in a small `marvin.json` at its repo root,
  next to the code it names. Everything that can be derived stays out of it.
- **Project ID**: `project:<repo-name>`, derived from the project's GitHub repo name. A project that exists only as a
  memory note (an idea with no repo yet) is known by its note, `memory:<slug>`. When it gets a repo, the repo's
  `marvin.json` lists that memory ID as an alias, so earlier links still land on the project.
- **ADR ID**: `adr:<repo>/<NNNN>`, because ADR numbers are only unique within one repo. A bare "ADR 0070" means the
  ADR of the repo the text lives in. A memory note belongs to no repo, so a bare ADR reference there is ambiguous and
  must name the repo. Two ADRs in one repo must never share a number.
- **Kinds (v1)**: a fixed vocabulary.
  - Work: `ticket:<owner>/<repo>#<n>`, `pr:<owner>/<repo>#<n>`, `adr:<repo>/<NNNN>`, `doc:<repo>/<path>`.
  - Things: `project:<repo>`, `skill:<name>`, `machine:<id>`.
  - Knowledge: `memory:<slug>`, `paper:<doi>`.
  - Code: `code:<repo>/<path>`, one per file.
  - Stores: `qa:<id>`, `feed:<id>`. These are qa-knowledge lessons and research-feed items, named by their
    existing store IDs.
  Tickets and PRs carry the owner because other people's repos are in scope (the universal and marketplace plans).
- **Mentions**: the entity IDs a piece of text refers to, derived when it's written. A lesson or feed item carries its
  mentions, so it links into the rest of the graph. A research-feed correlation names the lesson it matched by ID,
  never by a copy of its text.
- **Why code IDs are files, not symbols (v1)**: a symbol's ID disappears when it is renamed or moved, which breaks every
  link to it. Files are steadier, and git's rename detection lets links follow a moved file. Symbol IDs wait until
  renames can be followed.

## Code graph freshness (built 2026-10-26, marvin#691)

- **Code graph**: graphify's `graphify-out/graph.json`, the graph CLAUDE.md tells agents to query first. It's built by AST
  parsing only (no LLM), so it is only as good as it is current.
- **Graph refresh**: `lib/graphify_freshness.py refresh`, the one writer.
  - It runs `graphify update`, records the result in `graphify-out/.marvin_freshness.json`, and prunes the dated
    backup snapshots to the newest 7.
  - It runs from the post-commit, post-merge and post-rewrite hooks, and from the Health drill-down's "Rebuild graph
    now" button.
  - Its hook block replaces graphify's own post-commit rebuild, so only one process writes the graph.
  - Install it with `graphify_freshness.py install-hooks ~/.agents` (setup.sh does this).
  - Re-running `graphify hook install` puts graphify's own block back, which brings back two writers.
- **Why a stamp and not `built_at_commit`**: when graphify finds no topology change, it leaves graph.json untouched,
  so `built_at_commit` lags a graph that is in fact current. The stamp's `last_ok_head` is the truth.
- **Health check `graphify:fresh`**:
  - **green:** no graph-tracked file changed since the last good refresh.
  - **yellow:** behind, under 24 h.
  - **red:** behind for more than 24 h, the last refresh failed, the hooks are missing, or the build commit isn't in
    the repo.
  - It reads only the tail of graph.json plus one `git diff --name-only` (trees, not history, so a build commit off
    to the side of HEAD still works). Cost is O(changed files).
- Background: `docs/research/knowledge-graphs-2026-10-26.md`. The graph was 84 commits stale because code_sync lands
  commits with `git merge`, which never fired graphify's post-commit hook.

## Memory lint (built 2026-10-26, marvin#695)

- **Memory lint**: `lib/memory_lint.py` checks the memory folder.
  - It finds broken `[[links]]` (with a suggestion), links broken across a line, notes with no inbound link, git
    conflict markers, bad frontmatter, and MEMORY.md index drift in both directions.
  - It reports and suggests; it never edits a note.
  - The first step of the knowledge-graph follow-ups (#695–#699, `docs/research/knowledge-graphs-2026-10-26.md`).
- **Link resolution**: a link resolves by a note's file stem or its `name:`, case-insensitively. An alias (`|label`)
  or heading (`#Why`) is ignored, and links inside code are not links.
  - MEMORY.md is the index, not a note, so its entries never count as inbound links.
  - A suggestion is offered only for a typo (at most 2 edits) or a missing type prefix (`catch-x` for
    `feedback-catch-x`). A similarity ratio is not enough, because names share long prefixes.
- **Health check `memory:lint`**: red on conflict markers; yellow on broken links, index drift or bad frontmatter.
  Notes with no inbound link are counted but stay green. Cost: O(notes + links), about 0.05 s for 164 notes.
- `node_type` and `modified` are optional fields written by tooling, not required.

## Profile parity (built 2026-11-02, marvin#1038)

- **Public profile facts**: the owner's decided public facts (headline, current title, counts, names that never
  appear, private values that never go public), each with its source and decision date. They live in one file in the
  private instance, `config/public-profile.json`, never in the engine.
- **Surface**: one place those facts show up: live web pages, a PDF, a local file (the master resume), a GitHub
  profile, or a git branch of a site's source. A surface that can't be read is **couldn't check**, never a pass.
- **Parity rule**: a test of a surface's text against the facts: `forbid`, `count` (exact or at least), `title_near`
  (the title nearest an employer must be the real one) and `require`. An unconfirmed fact makes a **question** for the
  owner, not a plain mismatch. A broken rule is itself a finding.
- `lib/profile_parity.py` runs every rule on every surface and reports per surface and field; private matches are
  redacted in every output. **Health check `profile:parity`**: amber naming the surface and field on drift, unknown
  when nothing could be read, nothing at all when the instance keeps no facts file. Surfaces are re-read at most every
  6 hours, or as soon as the facts file changes.

## Features coverage (built 2026-12-06, marvin#1243)

- **Features catalogue**: the owner's product features (each feature: id, name, status, public/private flag, number counts),
  each with its current status (shipped / in testing / planned / retired), when it changed, and evidence. They live in one
  file in the private instance, `config/features-catalog.json`, like the profile facts, never in the engine.
- **Surface**: one place those feature descriptions show up: live web pages, a PDF, a local file, a GitHub profile, or a git
  branch of a site's source — the same kinds as profile parity (reuses `profile_parity.py`'s readers). A surface that can't be read is **couldn't check**, never a pass.
- **Coverage rule**: a test of a surface's text against the catalogue: does the feature appear, with the right status and counts, and never on a public surface if private?
  Reuses profile parity's rule kinds (`forbid`, `count`, `title_near`, `require`), one per feature-surface pair. Status words
  match against a vocabulary (default: shipped→["shipped","live","in production"], in_testing→["in testing","beta"], etc).
- `lib/feature_parity.py` compiles each feature into rules, runs them on every surface via the aggregated `"(all)"` field
  (joined text across all fields), and reports per surface and feature. Private feature mentions are redacted. **Health check
  `features:coverage`**: amber when features drift from catalogued status/count/presence, unknown when nothing could be read,
  nothing at all when the instance keeps no catalogue. By design (ADR...): ticket filing follows the existing ticket pipeline
  like `parked.py` does; `source` tags in entries let #726 (add-on loader) and #1241 (value metrics) start feeding the
  catalogue's raw data later. Surfaces are re-read at most every 6 hours, or as soon as the catalogue file changes.

## Memory graph (built 2026-10-26, marvin#696)

- **Memory graph**: `lib/memory_graph.py` follows memory's `[[links]]` instead of grepping for them. It is built
  fresh from the files on every call, using memory_lint's parsing and resolution with dangling links dropped, so there
  is no stored graph to go stale. About 0.3 s for 164 notes, including the Python start.
  - `neighbors <note>`: links in and out.
  - `path <a> <b>`: the shortest chain of links, in either direction.
  - `related "<query>"`: Personalized PageRank seeded from the notes whose name or description matches the query.
- **Why the blend in `related`**: plain PPR ranks the middle of a chain above the note that matched, because it
  collects mass from both sides. The score is half the direct match and half PPR closeness. Notes the seeds can't reach
  score nothing, so popularity alone never surfaces a note.
- When to use it: "what's connected to X", or finding notes near a topic. Grep is still the tool for an exact string.

## Replaced memory facts (built 2026-10-26, marvin#698)

- **Replaced fact**: a memory note whose fact no longer holds. It is never deleted, and never left standing beside its
  replacement as if both were true. Its `metadata` block says so with optional fields:
  - `superseded_by: <slug>`: the note that replaced it.
  - `invalid_at: YYYY-MM-DD`: the day it stopped holding, for a fact that ended with no replacement (a dropped plan).
  - `valid_from: YYYY-MM-DD`: when it started holding.
- **Current**: a note that is neither superseded nor past its `invalid_at`. `memory_graph related` ranks a replaced
  note at a quarter of its score and marks it, so it remains findable as history but is never the first answer.
- Pattern: the bi-temporal "invalidate, don't delete" approach of Zep/Graphiti
  (`docs/research/knowledge-graphs-2026-10-26.md`, pattern 5).
- The memory lint flags: a `superseded_by` that names no note, two notes replacing each other, and dates that aren't
  `YYYY-MM-DD`. A `superseded_by` counts as a link, so the replacement is never an orphan.

## Dashboard app — Docs tab (built 2026-10-01)

- **Docs tab**: a read-only, cross-project viewer onto `CONTEXT.md` + `docs/adr/*.md` + `README.md`,
  rendered as formatted markdown, for every repo across the whole GitHub account that actually has a
  `CONTEXT.md` at its root — auto-discovered the same way Health tab coverage is (an enumerated
  inventory, not a hand-maintained list), not just MARVIN's own docs. Distinct from the Files tab
  (which shows MARVIN's own generated *deliverables* in `~/.claude/outbox/`) — this shows each
  project's *design history*, sourced live from GitHub rather than the local filesystem so it reads
  identically regardless of which machine happens to have which repo cloned locally. v1 is markdown
  only; Jupyter notebook rendering is deliberately deferred until a real project actually produces
  one, and when it lands it's meant to be full-fidelity (rendered plot/image output), not a
  text-only reduction.

## Dashboard app — Activity tab: backlog + queue (in design, 2026-10-01)

- **Activity tab scope**: the single place for the whole ticket-pipeline picture — the backlog, the
  live queue order, what each device is doing now, and per-ticket stage timelines/cost. Supersedes
  the standalone scope of #115 (per-device columns), #117 (unclaimed backlog), #118 (MR-origin
  device); all three were reopened 2026-10-01 after being closed in error (only #113/#114/#116 had
  actually shipped).
- **Queue order**: the order `ticket_pipeline.py` would actually dispatch tickets — today oldest
  `createdAt` first among `ready-for-agent` tickets with no `claimed:*` label. **Decided: read-only
  for v1, but the data shape carries an explicit per-ticket `position`/`priority` field now**, so
  adding steering (reorder/pin from the dashboard, with the scanner honoring it) later is purely
  additive. Deliberately not building steering before the queue has been seen and judged worth
  steering. The read-only view must be derived from the same selection logic the scanner uses
  (one source of truth), not a second hand-written sort that can drift from real dispatch.

- **Backlog sections** (decided 2026-10-01): four labeled sections, in dispatch order — **Running now**
  (claimed + in flight), **Queue** (eligible: `ready-for-agent`, no claim, in the order the scanner
  would pick), **Parked** (failure-capped or awaiting a human, each with its reason and failure
  count), **Not ready** (open but not yet `ready-for-agent`). Parked work must be visible: today's
  12 parked tickets were only discoverable by reading raw issue comments, the same silent-failure
  shape as PR #119 before the MR-Review fix.
- **Multi-project tickets (known gap, planned next version)**: each project should have its own
  ticketing, but the pipeline is single-repo today — `ticket_pipeline.py`/`run_ticket.py` hardcode
  `REPO = "G-Eskayo/marvin"`, so e.g. killer-sudoku's open issues never dispatch. v1 of this tab
  stays single-project but every ticket record carries its `repo`/project key from the start, so
  grouping by project is additive, not a rewrite (same reasoning as the steering-ready `position`
  field above).

- **Ticket source** (decided 2026-10-01): each project declares where its tickets live — GitHub Issues
  (MARVIN, killer-sudoku, clarity-captions) or a persisted markdown task list (finance-os, local-only
  by design because it holds real financial data). The Activity tab reads every source through one
  interface and renders them identically. **finance-os is a first-class source, not excluded.** v1
  builds only the GitHub reader; the interface exists from day one.
- **Portfolio orchestration (new design thread, not Activity-tab v1)**: Gil runs several large
  projects and many small ones concurrently, and wants the orchestrator to allocate machine/token
  capacity across *all* of them so progress is made everywhere, not one-at-a-time (see memory
  `feedback-parallel-progress-not-strict-sequencing`). **Due dates become a first-class concept** in
  the system — until now nothing in a ticket record expresses time. Ticket records carry an optional
  `due` field from v1 (same additive reasoning as `position` and `repo`); what a due date *means*
  to scheduling (hard vs. soft, per ticket vs. per project/milestone) is still open — to be grilled
  separately, not decided here.

- **Due dates** (decided 2026-10-01): a due date carries a `hard`/`soft` flag, chosen per item,
  defaulting to **soft** so nothing becomes urgent by accident. *Hard* = fixed date (e.g. the
  captioning app, 2026-10-25): the orchestrator works backward from it, warns loudly when at risk,
  and shifts capacity toward it. *Soft* = raises priority as the date nears but never pre-empts
  other work. **A date can sit on a project or on a ticket** (the hard/soft flag stays per item, not
  tied to level -- small projects have no project/ticket split, and a hard date can belong to a
  one-off item). A ticket's **effective due date** is the earlier of its own date and the date
  inherited from its project, and it inherits that date's hardness -- the orchestrator needs per-ticket
  urgency worked backward from a project date, so a date stored only on the project would give it
  nothing to prioritize tickets with. Hard-on-project / soft-on-ticket is the default *emphasis* in
  the UI, not a rule. Decided 2026-10-01; milestone-level dates deferred.

## Dashboard app — Project boards (Jira-style, decided 2026-10-03)

Gil's ask: when MARVIN starts working on any project it creates a board for it, and every ticket
its ticketing system creates shows up there with drill-down status. Boards live in the Activity tab
(the per-project board is the main view; the old flat pipeline list stays as a "Pipeline log" view).

- **Board = registry entry + derived view, never stored tickets.** `~/.claude/boards/registry.json`
  (per-machine: `~/.claude` syncs on a default-deny allow-list and this file is NOT on it, so each
  machine's discovery builds its own; decisions like due dates live in the shared catalog overrides) lists `{repo, name, addedAt, due?, dueHard?}`. Tickets are always
  read live from the project's tracker (GitHub Issues + PRs today; source interface for the finance-os
  task list later), so a board can't drift from the real tickets. `lib/board_registry.py:ensure_board()`
  is idempotent; `ticket_pipeline` calls it on claim and `to-issues` calls it after filing, so "MARVIN
  starts working on a project" creates the board by construction. Seeded: marvin, clarity-captions,
  killer-sudoku.
- **Columns (derived by one pure function, `dashboard/electron/main/board.js`, first match wins):**
  1. **Done** — issue closed.
  2. **In review / testing** — an open PR **names** the ticket (PR body `Closes #n` or `Part of #n`, from this
     repo or any other onboarded project's: see **Names its ticket** below), or the last
     pipeline stage is verifying/gate/merging. Card shows the PR link and whether the PR carries
     Dev Environment Evidence; clicking the PR opens it in the MR Review tab.
  3. **Blocked** — label `blocked`; or `Blocked by #n` in the body with #n still open; or the
     pipeline's last stage failed and nothing is running. Card always states the reason.
  4. **In progress** — `claimed:*` label or a live dispatch, **and** some sign of life: a live dispatch, a
     pipeline stage, or a touch on the ticket within 24h. A claim with none of those is a stale claim and
     sits in Blocked ("Claimed by X but no activity for N days"): a claim label is a statement, not
     evidence (found 2026-10-05: 14 stale claims were showing as "in progress" and also stopping the
     pipeline from dispatching, since it only picks unclaimed tickets).
  5. **Ready** — `ready-for-agent` / `ready-for-human`, unclaimed (badge shows which).
  6. **Backlog** — everything else open (`needs-triage`, `needs-info`, unlabelled).
- **Drill-down**: reason for the column, labels, body, linked PRs, and the per-stage timeline (only
  MARVIN-repo tickets have stage events today; stage storage is keyed by number, so other repos get
  GitHub-derived status only until stage keys carry the repo — additive, noted not built).
- **Open tickets are never crowded out**: open issues are fetched on their own (limit 1000) and only the
  100 most recent closed ones, because a single newest-200 query silently drops the oldest open ticket
  once a repo passes 200 issues. A repo gets a board if it has *any* issue, not only the pipeline label.
- **Titles always travel with numbers** (never a bare `#n`).
- **Nothing here is invoked by hand (decided 2026-10-03, Gil: "the idea is automation").**
  Boards *appear* via `board_registry.discover()` (hourly, inside the `ticket-pipeline` run: any
  non-archived repo of the owner that has the `ready-for-agent` label gets a board) plus the claim and
  `to-issues` hooks. Board *contents* poll GitHub every 60s while the tab is open. The *app itself* is
  rebuilt and relaunched by the 30-min code-sync cycle (`dashboard_rebuild.py`): a change settles for
  15 min, and a running app is rebuilt once it is >=1h behind (was 2h / 24h, which made a new feature
  take up to a day to show). Trade-off accepted: the relaunch drops unsaved in-tab edits (Portfolio).

- **Names its ticket (2026-11-02, marvin#1004).** An open PR names its ticket as `Closes #n` (it finishes the ticket;
  GitHub closes it on merge) or `Part of #n` (a step: a mock-up, a stacked slice, a plan, docs; the ticket stays open).
  Either form takes `owner/repo#n` or the issue URL. The relation index has them as two relations, `closes` and
  `part-of` ("part of" / "worked on in" in the Related panel); a bare mention or "for #n" is only `mentions`. Both put
  the ticket's card In review and satisfy the parity check. PRs are matched across repos: every board gets every
  onboarded project's open PRs (read once per project, the same cached board data the relation index uses), so a
  marvin-instance PR that closes a marvin ticket moves that card. One parser per language,
  `dashboard/electron/main/ticket_refs.js` and `lib/pr_ticket_check.py`, both run
  `dashboard/test/fixtures/pr_ticket_refs_cases.json`. `bin/gh` refuses a PR body that names no ticket
  (`PR_NAMES_NO_TICKET`; override `MARVIN_NO_TICKET="<reason>"`). The rule: `docs/agents/issue-tracker.md`.

### Triggers over polling (decided 2026-10-03)

Principle: **trigger at the place state is stored, not at the places it's written** (writers are
unbounded: any chat, either machine, raw `gh`, the GitHub UI). Polling stays only as a backstop.
- **Local state** (`ticket-stages/`, `dispatch-state.json`, `boards/registry.json`): the Electron main
  process watches the files and emits a debounced `activity` trigger to the renderer. Catches Python
  and Node writers alike.
- **GitHub state** (issues, labels, PRs, comments): the webhook-server receives real push notifications
  from GitHub via Tailscale Funnel (`POST /github-webhook`, ADR 0075) with HMAC-SHA256 verification
  (zero rate-limit cost, event-driven latency) and relays them to peers (`POST /github-webhook-relay`).
  The ETag watch (`webhook-server/gh_watch.js`) remains a ~20s backstop, sending one conditional request
  per registered board repo against its most-recently-updated issue (304 = free against the rate limit)
  and, on change, pinging the app's `/refresh` port with topics. "Change" is the newest issue's number
  + `updated_at` from a 200's body, never the ETag alone (marvin#603: GitHub sent a new ETag on every
  200 for four hours on 2026-10-22 and every repo "changed" every tick, ~150 gh calls a minute). The
  webhook was rejected in 2026-10-03's decision but became viable in late 2026 when Tailscale Funnel
  went live for the Mini; setup: `dashboard/webhook-server/scripts/setup_github_funnel.sh`.
  Real push is now live (implemented 2026-12-04): `github_webhook.js` verifies GitHub's HMAC-SHA256
  signature with constant-time comparison, deduplicates deliveries by ID across a 24-hour window,
  and relays to peers via `/github-webhook-relay` using peer-address allowlisting (Tailscale/loopback only).
  The ETag backstop is kept unslowed and unchanged as a fallback.
- **GitHub checks** (marvin#555, 2026-10-21; replaces #554's 90 s re-read of the whole PR list): checks
  starting or finishing are not issue updates, so the change-detector never sees them. The **check watch**
  (`createCheckWatcher` in `gh_watch.js`) runs in the dashboard's main process and the mobile backend, which
  hold the cached PR lists: every ~20 s, for each commit the cached list shows with checks pending, one
  conditional request to `GET /repos/{repo}/commits/{sha}/check-runs` (plus `/status` only when that PR uses
  commit statuses). A 304 is free; a 200 re-reads that repo's list only if the checks differ from what the
  list showed. A commit is dropped (etag forgotten) once the list no longer shows it pending. Its last
  probe is MR Review's "Last checked".
- **Issue-list bodies** (marvin#1501, 2026-12-03): the ticket scan (`ticket_pipeline._open_issues`, also read by
  `rework_status`) and the running list (`ticket_queue._fetch_open`) read `GET repos/{repo}/issues` a page at a time
  through `lib/gh_etag_cache.py`. Each page is saved under `~/.claude/cache/gh-etag/` with its ETag and Link header;
  the next read sends `If-None-Match` and a 304 (free) reuses the saved page. Unlike the change-detector this caches
  bodies, so a 200 always replaces the copy and any failure raises (never the saved copy as if unchanged). gh exits 1
  on a 304; the gate logs it as `"status": 304` in gh-calls.jsonl. The dashboard's issue and PR lists are not on it yet.
- **Merge progress** (marvin#568, 2026-10-21; marvin#1488 recovery, 2026-12-04): the merge gate reports
  each stage (queued, fetching, rebasing, installing, tests with a live count, merging, after-merge checks, done) and
  the webhook pushes it on the Approve request's own response, streamed (it reaches the dashboard on whichever Mac
  clicked, with a keepalive ping every 10 s to detect dead sockets). The stream ends (dropped by a webhook restart,
  network failure, or the Mac sleeping): the dashboard detects the dead socket within 30 s of the last keepalive or
  progress event, shows "Lost contact with the merge service; checking whether the merge is still running…", and
  probes `/merge-progress` for the current state, then `/inflight` to see if the merge is still in flight, with
  bounded polling (the merge's normal time limit). If a successful or failed merge outcome is found, it resolves to
  that outcome; if polling times out with no answer, it falls through to "interrupted" (the stream went away and
  the merge's status could not be verified). The main process folds the events into the merge op (`src/lib/merge_progress.js`,
  the same reducer the webhook uses) and pushes `mr:mergeEvent`; a card reads once on mount. A PR merged by hand on
  GitHub mid-merge ends as "Merged on GitHub" on the next change trigger (one `gh pr view` per merging op, none
  otherwise).
- **Coverage guard**: the 60s backstop poll compares what it fetched with what it last showed; a change
  no trigger announced is appended to `~/.claude/logs/trigger-misses.jsonl` and surfaces as the
  `triggers:missed` Health check, so a gap identifies itself instead of waiting to be noticed.
- **Actions confirm, they do not poll**: what an action wrote is shown at once and confirmed once (see "Dashboard actions
  render their true result locally at once, and confirm in the background" below).
- **Enforced, not remembered (marvin#556)**: `dashboard/test/polling_guard.test.js` fails on any new `setInterval`,
  recurring `setTimeout` (self-rescheduling, in a loop, a sleep awaited in a loop) or TTL name in the dashboard's source
  unless it is a UI clock (callback only calls useState setters) or allowlisted with a count and a one-line reason.
  Delegated design/fix prompts open with `lib/north_stars.py preamble`: read this file's decisions, name the pattern reused.
- **Not built, deliberately**: a rebuild-on-pull trigger (the sync cycle already rebuilds right after it
  pulls; only the cycle gap + 15-min settle remain). The Docs tab has its triggers since 2026-10-21: local clones'
  docs and refs (`docs`), the outbox (`outbox`, #570), and one conditional request when a GitHub-only project is
  opened (#565).

- **Owner decisions waiting on MARVIN** (marvin#607, 2026-10-22): "nothing happened for N hours" needs a clock, and
  the hourly ticket scan already is one, so there is no new loop. One GraphQL search per scan reads every registered
  repo's open PRs (last commit, last 30 comments) and the follow-up tickets (2 points). An unanswered owner Decisions
  comment becomes one `ready-for-agent` follow-up ticket after 4 h; the dashboard ranks it first from the issue list it
  already caches. Rules in `docs/agents/decisions-format.md`.

- **Answers aren't built yet** (marvin#1261, merge-time re-check): when the owner approved a PR after answering
  Decisions, the merge server checks whether work has been committed since the answers (a reply, a completed follow-up,
  or as-built answers). If not, merge refuses (`OWNER_DECISIONS_UNBUILT`) and re-queues the same Approve so it retries
  when the answers are tested and built. This fresh re-check happens just before the gate runs, right after UI images
  and decision structure have been verified, and gates both the gate and the merge itself. Code:
  `lib/owner_decisions.py::pr_built_status`, `dashboard/webhook-server/owner_decisions_gate.js`.

### Dashboard actions render their true result locally at once, and confirm in the background (decided 2026-10-21)

Gil, 2026-10-21: "Clicks render the true result instantly and confirm in the background", and "I want that to be
accurate, not just a show." Measured before (pipeline review, PR #572): answering Decisions on PR #569 took 46.7 s to
unlock Approve, because the dashboard marked all 13 repos changed and re-listed them before showing what it had just
written. Approve spent 10.4 s re-listing every repo for its order check, and the webhook read the PR 7 times in a row.

- **Show GitHub's own answer to the write, at once.** A write's reply (the PATCH's body and ETag, the merge result, the
  label the webhook set) is applied to the dashboard's memory of GitHub (`github_state.js` `patch`). The screen reads it
  from there, so Approve unlocks the moment GitHub accepts the Decisions edit. Never a guess.
- **Confirm that one PR or ticket, once, in the background**: a conditional request (the `gh_watch.js` ETag pattern; a
  304 is free). No timer, and no retry loop. Later changes arrive the usual way (change watch).
- **If GitHub disagrees, the view takes GitHub's version and says so** in plain words (MR Review's amber "GitHub
  disagreed" note). No record comment claims answers GitHub did not store.
- **Never re-list every repo after one action.** `githubChanged(null)` is not an action's follow-up. Overlapping
  `mr:list` calls share one build. A slow read that left before a local write never overwrites it, and two clicks on
  one PR write in order.
- **Approve's preflight uses what the dashboard has**: the remembered list plus one conditional check of that repo's
  open PRs (heads, bases). The webhook's checks share one PR read (`webhook-server/pr_snapshot.js`). The merge gate
  still re-checks everything server-side, so a stale screen cannot merge what it should not.
- Code: `dashboard/electron/main/local_first.js` and `mr_actions.js`. Tests try to break it: GitHub rejecting the write,
  storing something else, changing after it, rapid clicks, a slow re-read and offline (`test/local_first.test.js`,
  `test/mr_actions.test.js`, which also counts GitHub calls over a boot and a session of clicks).
- New dashboard actions follow this rule, and the polling guard's header points here.

## Pipeline visibility — stage strip (built 2026-10-09, ADR 0074 (numbered 0073 until 2026-10-26, which the support link also holds), ticket #217)

Gil's problem 2026-10-09: debugging "where is this PR stuck?" required SSH + log archaeology into
`~/.claude/logs/ticket-stages/`. Pipeline stage events exist, the dashboard reads them, but only in
a vertical drill-down list. No high-level "where now?" at a glance on ticket/PR cards, and patterns
like "most PRs stall at the gate" couldn't be spotted.

- **Horizontal stage strip** renders above the existing vertical history on ticket and PR cards. One
  pill per canonical stage in order (`claimed → planning → executing → verifying → gate → merging →
  versioning → rebuilding → done`), with a symbol and color for the *latest* status of that stage:
  ◌ pending / ✓ passed / ✕ failed / ◐ running / ⏱ stalled / ⟳ needs-rebase / ∅ skipped.
- **Stall detection**: a `status: "started"` event older than its per-stage threshold (10 min default,
  35 min for gate) renders stalled. Detection never uses `isLiveNow === false` as proof (could be
  running elsewhere); only `isLiveNow === true` positively overrides a stale timestamp.
- **Remediation lookup**: failed stages show the error code and human-readable remediation on hover,
  extracted tolerantly from `"CODE: message"` format — missing codes degrade to raw detail, never throw.
- **Draft → ready**: when `readyIfDraft` marks a draft PR ready, a new `merging: passed` stage event
  records the milestone for visibility.
- **Pure derivation + presentational component** — `dashboard/src/lib/stage_strip.js` (pure function,
  no React) + `StageStrip.jsx` (React component); reused by both dashboard now and future MARVIN
  Mobile renderer. Tests: 21 unit tests for status, stall, code extraction, remediation, state
  combinatorics.
- **Cross-project correctness**: every `repo` param is threaded through (`window.api.activity.timeline`,
  `recordStage`, draft→ready write) so the strip works identically for clarity-captions, portfolio,
  mobile, or any onboarded project.

## Project catalog and the master "Where things are" doc (decided 2026-10-05)

Problem found 2026-10-05: the Docs tab listed 4 projects because it only counted GitHub repos with a
root `CONTEXT.md`; Gil has 18 repos, ~6 non-GitHub project folders, and 17 portfolio-site projects, and
nothing connected them. "Where things are" was only the tidy agent's file-filing report (counts per
`~/Documents` folder), not an index. Related stores that did exist but did not know each other:
`findit` (file name/text search), the memory index, `manifest.json` (skills only), qa-knowledge.

- **One record per project**, generated by `lib/project_catalog.py` from four discoverers: GitHub repos
  (`gh repo list`), local project folders (`~/Documents/Projects`, `~/Developer`, `~/.agents`; the
  children of `experiments/` count as projects), the portfolio manifest
  (`portfolio-website-updater/deploy/other-projects/manifest.json`), and memory notes that mention the
  project. A portfolio entry with no repo (mancala, bug bounty...) is a project in its own right
  (`kind: portfolio-only`), never dropped.
- **Record**: `id, name, kind (repo|local|portfolio-only), repo, visibility, description, localPaths
  (newest clone first), docs{context,readme,adrCount}, tags, status, lastActivity, portfolio{url,title,
  category}, board, memory[] (pointer to memory notes), summary_md (the project card)`. Status is derived
  from last activity (active <=30d, recent <=180d, dormant older, archived from GitHub), never typed.
- **Generated vs decided**: discovery output is per-machine (`~/.claude/catalog/projects.<device>.json`,
  not synced, because local paths differ per machine). Human/MARVIN *decisions* live in the shared
  `~/.claude/catalog/overrides.json` (name, tags, status, ignore, portfolio link, due/dueHard, milestones[], notes) and
  are merged on read; discovery never writes it. Portfolio entries are matched to repos by slug-token
  overlap (one-to-one, best first); `overrides.portfolio` fixes any wrong match.
- **The master doc**: `_WHERE-THINGS-ARE.md` keeps its filing sections and gains a generated Projects
  section (grouped by status, each with repo, folder, docs, portfolio page, tags) plus pointers to memory.
  The tidy agent asks `project_catalog.py render` for that section when it writes the file.
- **One real copy per project (2026-10-07)**: `primaryPath` = `overrides.primaryPath`, else a full clone over a
  worktree, else `~/Developer` over other folders over iCloud `~/Documents`, else the newest. `localPaths` lists
  the primary first, so everything that takes "the" path (Docs tab, portfolio lookup) uses the same copy. The map
  shows the others as "other copies".
- **The map is clickable (2026-10-07)**: each project has a `[Docs](dash://doc/<id>/CONTEXT.md|README.md)` link
  (opens in the Docs tab) and an `[Open folder](file://…)` link; knowledge pointers, Documents buckets and inbox
  items are `file://` links too. `file://` works in any markdown viewer; in the dashboard it goes through
  `docs:openLink`, allowed only under the search roots plus `~/.claude` and `~/.agents`, never a hidden path below
  them. Folders and documents open, anything else is only shown in Finder, so a link can never run code.
- **A failed refresh never empties the list (2026-10-07)**: if `refresh` fails or times out, the map renders the
  last catalog under a ⚠ line saying how old it is (it hung on local folders at 03:01 that day and the list
  silently vanished). Health's `catalog:fresh` still flags a stale catalog.
- **Search covers cloud drives (2026-10-07)**: `findit` and the Docs file search include `~/Library/CloudStorage`
  (Dropbox etc.); Nourished sat unfound in Dropbox until then. The two root lists (find_file.py `ROOTS`,
  files_search.js `SEARCH_ROOTS`) must stay in step.
- **Autonomy**: the catalog refreshes daily with the tidy agent (03:00), hourly inside the
  `ticket-pipeline` run, and on demand (`project_catalog.py refresh`, Docs tab refresh). Health check
  `catalog:fresh` goes amber if this machine's catalog is stale, so silent failure is visible.
- **File search folded in (2026-10-05)**: the Docs search box also runs `findit`'s Spotlight search
  ("Files on this Mac": name matches, then text-inside-file matches) beneath the doc results. One
  implementation: `~/.claude/organize/find_file.py` is now importable (`search()`, `--json`) and the
  dashboard calls it; each file is attributed to the catalog project whose folder contains it (longest
  folder prefix wins), and a click reveals it in Finder (only inside the searched folders). Spotlight
  is per machine and not synced. `~/Developer` was added to its roots (the live clarity-captions clone
  lives there and `findit` never saw it).
- **Docs tab**: lists every catalog project, not just doc-first repos. Each gets a "Project card" page;
  projects with a `CONTEXT.md`/`README.md` show those too (local first, GitHub fallback). The master doc
  appears as its own entry. Cards and the master are searchable.
- **Deliverables** (marvin#570, 2026-10-21): the Docs tab also shows `~/.claude/outbox`. Drill-down, one control per
  level: Project (sidebar) → Kind (ONE chip row: Docs / Decisions / Deliverables, filtering the tree while browsing
  and the results while searching) → Folder or file (tree, three collapsible groups) → Content (main pane). No page
  tabs. A **Deliverable** is an outbox item matched to a project from text (`electron/main/deliverables.js`, a port
  of the design's measurement script, tiers name / inside-name / number / content / docs phrase, each needing exactly
  one winner); **Unsorted** holds what no project claims (with "left in mixed folders" for split folders). The match
  map is saved (`~/.agents/var/outbox-matches.json`, MARVIN-owned), cached by (item name, mtime) and re-matched per changed item on
  the `outbox` file trigger (a recursive watch). One search covers docs and deliverables (text of md/txt/json/csv/html
  under 200 KB, every file by its path words). Every click is local: a test (`test/docs_clicks_network.test.js`)
  drives every Docs click handler through counting fakes and requires zero gh, fetch and network-git calls.
  Card covers are 360 px thumbnails made once by Electron's own image code and kept in `~/.agents/var/thumbs`
  (pruned to the newest 2,000). pdf.js (with one shared worker) and the markdown renderer are warmed at idle after
  boot (`docs_warm.jsx`), so the first open is not the slow one. Tree groups' open state is remembered per project.
- **Saved copy** (marvin#565, 2026-10-21): a project with no local clone is read from its saved copy
  (`electron/main/docs_saved.js`, one JSON per repo in `~/.agents/var/docs-github/`, MARVIN's own gitignored
  per-machine state, never `~/.claude`), so a click never calls
  GitHub. Opening the project sends **one conditional request** for its git tree (`If-None-Match`, the
  `gh_watch.js` pattern): a 304 is free and ends there; a 200 downloads only the docs whose blob sha changed, and
  the tree and open file update in place. The first copy is seeded from the docs search index, checked by git
  blob sha. The source line shows the copy's age ("from GitHub, 2 h ago · checking…", then "· up to date").
  The search index rebuild goes through the same copy: one conditional request per repo instead of every file.
  The phone backend (`mobile-backend/dashboard_api.js`) serves the same copy: `/docs/tree` sends the open-time check
  after answering, `/docs/revalidate` waits for it.
- **MARVIN-owned state** (2026-10-21, self-reliance): per-machine state and caches live under `~/.agents/var/`
  (`marvin_paths.js`, gitignored). Nothing new goes under `~/.claude`; an older copy there is moved over once.

### Cross-links by project, and Background work (decided 2026-10-05)

- **The project id is the shared key.** Docs (catalog), Activity boards (board registry) and MR Review
  each had their own project list; they now link by the catalog project id (`projectIdOf(repo)` in JS
  matches `slug()` in `project_catalog.py`). Links: project card shows its board counts + "Open board",
  board header "Docs →", MR detail "Docs →" / "Board →", a PR chip on a board card opens that PR in MR
  Review. Navigation is one `nav` object in `App.jsx` that the target tab reads once per navigation.
- **Relationships are derived from text, not stored (decided 2026-10-05, Gil: "connect them relationally,
  not another button")**: `electron/main/relations.js` reads every ticket and PR body, every doc, and each
  PR's changed files, and derives edges: ticket->ticket (blocked by / mentions), ticket->doc ("ADR 0033"
  resolves to that project's `docs/adr/0033-*.md`, also `CONTEXT.md`/`README.md` and explicit paths),
  PR->ticket (closes / part of / mentions), PR->doc (changes / mentions), doc->ticket (`#12`, `owner/repo#12`),
  doc->doc. Edit a doc or a ticket and its relations change with it; nothing to sync. Code fences and
  inline code are ignored. Surfaces: `#12` and `ADR 0033` inside a doc or ticket body are clickable
  (linkify, `dash://` links that stay in the app); a **Related** panel on every doc, ticket and MR lists
  what it points at and what points at it, with each ticket's board column and each PR's state; clicking
  goes to it (doc -> Docs, ticket -> its drill-down, PR -> MR Review). The `to-issues` template has a
  `## Docs` section so links are deliberate. The index is cached 60s and dropped on the activity/docs
  triggers. Not built: section-level links (a ticket naming a heading inside CONTEXT.md), links from
  memory notes.
- **More boards, archive, tags (2026-10-05)**: every active or recent catalog project gets a board even
  before its first ticket (`board_registry.discover(extra_repos=...)`, hourly in the ticket-pipeline run);
  boards of dormant/archived projects sit under a "Dormant boards" menu, kept not deleted. Done shows the
  last 14 days; older closed tickets collapse into an Archive under it. Cards show every label as a tag
  (typed: type / state / claim / priority / other), blockers, age and PRs, and a tag bar filters the board.
- **MR Review spans projects, the merge gate does not.** It lists every registered repo's open PRs (keys
  are `repo#number`; old bare numbers in the seen-file are read as marvin's). Approve/Deny are refused in
  the main process for any non-marvin PR (derived from the PR url, not a renderer flag) because the gate
  rebases in marvin's checkout and runs marvin's pytest/vitest. Other projects show "Review on GitHub"
  until each has its own merge profile (open work: a per-project merge profile; clarity-captions is Swift).
  Found on first run: 4 finance-os PRs (#7-#10) had been invisible because only marvin was listed.
- **Where things live (decided 2026-10-05, Gil's call; extended 2026-11-09, 2026-11-12)**: the **Activity** tab
  is the project boards and nothing else. A ticket's pipeline history (stage by stage, machine, cost) is the
  drill-down you click into on its card; the old standalone "Pipeline log" list is retired. The
  **Workshop ▸ Now** tab merged Activity and MR Review (#862, #863): ticket and PR work awaiting each party
  (Your move, Up next, Stuck, etc.) plus the parallel ticket toggle and chat helpers. Device columns and machine 
  health are shown at the top of Health ▸ Checks. Everything about the *machinery* lives in the **Health** tab, 
  in three views: Checks, **Autonomous agents**, **Tool & skill usage**.
- **Autonomous agents** (Health): every launchd agent on the machine (schedule, running now/pid, last exit)
  joined with what it reports about itself. `lib/job_events.py` is the run log for non-ticket jobs (the sibling
  of `ticket_stages`): `@job_events.reported(name)` on a script's entry point records start, steps
  (`job_events.step(...)` from anywhere) and outcome, rewritten after every step, last 20 runs per job in
  `~/.claude/logs/jobs/<job>.json` (per machine, not synced). The job is named from launchd's
  `XPC_SERVICE_NAME`, so a shared script run under two schedules (daily-digest / research-colony) gets two
  logs. Best-effort: recording can never break the job; a clean `sys.exit(0)` is a pass; a run "in progress"
  for >30 min is shown as crashed. All 12 scheduled agents are decorated; the 3 always-on services
  (dashboard-webhook, desktoplive, ngrok) show running/stopped from launchd. Agents that haven't run since
  being instrumented show "not reporting steps yet" rather than looking healthy by omission. Run logs with no
  launchd agent of their own (project-catalog, dashboard-rebuild, tool-usage) appear as sub-jobs.
- **Tool & skill usage** (Metrics): `lib/tool_usage.py` reads the Claude Code session transcripts
  (`~/.claude/projects/**/*.jsonl`, the same source as the usage-accounting work) and reports, per tool, skill,
  MCP server and subagent type: calls, outcome (ok / error / declined / interrupted / **invalid call** = wrong
  parameters, schema not loaded, unknown skill / **expected** = grep no-match or tests failing while developing),
  last used, a 30-day sparkline, and the interactive / headless / subagent split. Each failure is classified by
  cause (permission denied, file missing, wrong parameters, timeout, network, git error, etc.; "other" < 5%).
  Purpose text shows what each tool and skill is meant for. A MARVIN skill counts as used when loaded via the Skill
  tool **or** by reading its `SKILL.md` (CLAUDE.md's routing table invokes most that way; counting only the Skill
  tool wrongly said 23 of 27 never fired, the truth was 10). Rescanned on demand when older than 10 min (~1.5s).
  **Not measured:** whether the *right* skill fired for a request (that needs intent classification against the
  routing table; candidate next step using `route.py`'s classifier).

### Ticket agents and the completed record (decided 2026-10-05)

- **Completed work is reference, not clutter (Gil: "how will we know where we are going if we don't remember
  where we have been")**: every project's board has a **Completed** view next to the board: all closed
  tickets (up to 1000, not just two weeks), newest first, grouped by month, searchable and filterable by tag,
  with how long each took and the merged PR that closed it (from its `Closes #n`). Clicking one opens the
  same drill-down (docs it referenced, tickets it relates to). The Done column's Archive is only a
  convenience; this is the record.
- **Six ticket agents** (`lib/ticket_agents.py`, rules in pure `lib/ticket_policy.py`), run inside the
  hourly ticket-pipeline scan across every board repo. They change only **labels and comments**, write every
  change to `~/.claude/logs/ticket-agent-actions.jsonl` with the ticket's labels before (so it is
  reversible), cap at 30 changes per pass, and never touch a `pinned` ticket:
  1. **prioritize** - `priority:p0..p3` from what the ticket unblocks (leverage), project due dates (hard
     outranks soft), bug/breaking, age (capped). Leaves a priority a person set; updates one it set itself.
  2. **triage** - untriaged tickets to `ready-for-agent` / `ready-for-human` / `needs-info` plus bug or
     enhancement, deterministically (sections + acceptance criteria present; no model, no tokens). Skips
     PRDs and claimed tickets. Comments carry the triage AI disclaimer.
  3. **stale_claims** - releases `claimed:*` untouched for 2 days when no PR/branch/rescue ref is in flight
     for it; `held` protects.
  4. **refeed** - a denied or gate-failed ticket (`needs-reengagement`, which nothing used to read) goes back
     to `ready-for-agent` with a note; after 2 re-queues it goes to `ready-for-human`. The planner prompt now
     also reads the ticket comments (`gh issue view --comments`), which is where the denial feedback lives.
     **`ready-for-agent` is never auto-cleared on tickets with `hold`/`held`/`pinned` labels** (they are on a person's say-so);
     the hold state is surfaced in the rework status and health checks when present alongside queue states.
  5. **project_tag** - a ticket that clearly belongs to another project gets a `project:` label; unclear ones
     are listed for Gil in Health. Acts from the start, never removes a label a person set.
  6. **revisit** - examines tickets with the `hold` label for a `Revisit by: YYYY-MM-DD [— condition]`
     comment (trailing content on the line after the date is the optional condition) and moves them back to
     `needs-triage` when the date has passed or the condition (if a `#N` ticket reference) has closed.
     Held tickets are grouped in the Backlog's "On hold" collapsible block with their revisit dates shown
     inline, or flagged as missing their revisit line.
- **Modes** (`config/ticket_agents.json`): `auto` = propose until `act_after` (2026-10-12), then act. In
  propose mode an agent lists what it would change and changes nothing; the review screen is Health ->
  Autonomous agents -> Ticket agents. **stale_claims and refeed are pinned to propose** until a person edits
  the config: releasing a claim can re-queue a ticket that was deliberately held (e.g. #115/#117 are
  effectively done by the Activity-tab work and want closing, not releasing), and refeed would open a second
  PR beside the denied one.
- **Dispatcher** (`ticket_pipeline._unclaimed_ready_tickets`): now skips tickets with an open blocker and
  `pinned` ones, and orders by priority then age (unscored counts as middle). It still only EXECUTES marvin's
  tickets: the executor works in marvin's checkout with marvin's test suites. Ready work in other projects is
  counted and shown in the run log ("Other projects ... no execution profile yet") instead of hidden. A
  per-project execution profile (clone path, test command, dev-env) is the open piece for clarity-captions.

### Per-project execution profiles (decided 2026-10-05)

The ticket executor (`sandbox_orchestration` + `run_ticket`) was written for marvin: marvin's checkout,
pytest + vitest, a dashboard screenshot as evidence. A **profile** (`config/projects/<repo>.json`, versioned
in this repo) tells it how to do the same job for another project, so a ready clarity-captions ticket can
flow ticket -> worktree -> implement -> verify -> PR like a marvin one. marvin keeps its built-in path
untouched (it is the "legacy profile"); only repos with a profile file use the profile path.

- **Profile fields**: `repo`, `base_branch`, `clone_hints` (the real clone is found through the project
  catalog's newest local path first), `machines` (eligible device ids), `dispatch` (`"off"` | `"on"`; **starts
  off**: a profile does nothing until a person turns it on), `env` (e.g. `DEVELOPER_DIR` = the first existing
  Xcode, so `swift test` works without `sudo xcode-select`), `executor` (extra allowed tools and context notes
  for the headless model), `verify` (tiers), `evidence`.
- **Verify tiers**: each has `command`, `cwd`, `requires` (capabilities such as `swift`, `xcode`, `xcodegen`),
  a `parser` (`swift-test`, `xcodebuild`, `exit-code`), and `required`. A required tier whose tools are missing
  on the executing machine is an **environment problem, not a ticket failure**: the claim is released, no
  strike is counted and the failure breaker is not fed. An optional tier that cannot run is skipped and said so
  in the PR ("not verified: ...") - verification is never silently weaker than it looks.
- **clarity-captions** (measured on mac-mini 2026-10-05): required tier = `swift test` in
  `Packages/CaptionCore` (XCTest, needs full Xcode via `DEVELOPER_DIR`; 61 tests, ~31s warm / ~83s cold).
  Optional tier = Spike app build, which needs `xcodegen`, the 241MB speaker model
  (`scripts/fetch-diarizer-models.sh`) and a signing team, so it is off until those exist. The project's own
  rule (ADR 0010, ticket #17: "the at-the-bottom decision is pure logic with unit tests") puts decisions in
  `CaptionCore`, which is what makes `swift test` a meaningful gate. Evidence: dev-environment screenshot is
  `N/A` (no simulator capture yet).
- **Verified 2026-10-05 on mac-mini against the real clone**: `project_profile.py selftest
  G-Eskayo/clarity-captions` makes a real worktree from `origin/main`, runs the real baseline (`swift test`,
  60 passed + 1 skipped, 0 failed, ~31s) and prints the PR body the pipeline would raise (Metrics Comparison,
  Test Results with a "not verified: Spike app build" note, Dev Evidence N/A), then removes the worktree and
  branch. No model call, no GitHub write. The pipeline's own token has push access to the repo.
- **Found while building it**: `gh issue view owner/repo#17` is rejected ("invalid issue format"); the planner
  prompt now gives the working `gh issue view 17 --repo owner/repo` (marvin's planner had been recovering from
  that error on its own). The failure breaker is now scoped per project (one project's broken toolchain pauses
  only that project's dispatch; a success or a manual clear resets accordingly).
- **Turning it on**: set `"dispatch": "on"` in `config/projects/clarity-captions.json`. From the next hourly
  scan the best ready clarity-captions ticket competes with marvin's by priority then age, is claimed, and runs
  on a machine in `machines` (mac-mini-1) as `run_ticket.py G-Eskayo/clarity-captions#N`. Nothing else changes.
- **Profiles for killer-sudoku and finance-os (2026-10-05)**, both `dispatch: off`, both
  `merge_from_dashboard: true`, both `clone_mode: "pipeline"`. New profile capabilities they needed:
  `clone_mode: "pipeline"` = a dedicated clone under `~/.agents-pipeline-clones/<name>` made with `gh repo clone`
  (cloning killer-sudoku from GitHub took 0.7s; the same repo from the iCloud-synced `~/Documents` copy hung for
  minutes, and a person's working copy should not be the pipeline's base anyway); `setup` steps (run once per
  fresh worktree, skipped when their `creates` path exists; a failed step is an error, a missing tool is
  EnvMissing; a gitignored model a build needs comes from `lib/model_cache.py link`: one copy per machine under
  `~/.agents-pipeline-cache/models/<project>/<name>/<key>`, keyed by a hash of the fetch script and manifest,
  fetched once under a lock, checked by file sizes on every run and linked into the worktree, #1114); a `vitest` parser; `executor.denied_tools` (finance-os forbids reading
  `~/Library/Application Support/FinanceOS` and `~/Documents/Money-and-Admin`). killer-sudoku: `swift test` at the
  repo root (102 tests, Swift Testing, 13s). finance-os: SETUP.md's two-step install (`npm install
  --ignore-scripts`, then Electron's binary, then `@electron/rebuild -f -w better-sqlite3`, because Node 25/26
  cannot build better-sqlite3), plus a fallback that unzips the cached Electron by hand because Electron's own
  installer silently fails to unpack under Node 26; then `npm test` (20 vitest tests, ~10s). finance-os `main`
  has no `test` script yet (it arrives with PRs #7-#10), so verification works on the PR branches
  (`selftest G-Eskayo/finance-os feature/bills-ipc`). killer-sudoku's 8 open tickets were all implemented on
  main by commits that said "(issue #N)" but never closed the tickets; closed 2026-10-05 with the commit named
  in each comment. finance-os's tickets are NOT stale (4 real open PRs, stacked).
- **Turning dispatch on**: Health -> Autonomous agents -> "Projects MARVIN can work on by itself": per project a
  Turn on / Turn off button (a native confirmation when turning on) and a "Test setup" button that runs the whole
  path short of the model and GitHub. It edits only the `"dispatch"` value in `config/projects/<name>.json`.
- **Header working indicator**: was invisible when idle and only knew about dispatch-system tasks. Now always
  shown: what is running on this machine (the dispatched task plus every agent whose run log says it is mid-run,
  with its current step and elapsed time, "+N more"), or "Idle - last: <agent> (<summary>) <ago>". Click goes to
  the agents list. Updates on the 'agents' trigger, with a 10s poll as backstop.
- **First live run (2026-10-05)**: with clarity-captions dispatch on, ticket #21 (third-party notices) went
  claim -> plan -> implement -> verify -> **PR #28** in about 5 minutes: `NOTICE.md`, an About & Credits screen,
  a tested `ThirdPartyNotice` type, an ADR amendment; `swift test` 60 -> 63 passing, 0 failing; the PR says the
  app build was not verified. Two bugs found by running it for real, both mine: (1) the first claim in a project
  that never had a `claimed:<machine>` label failed ("not found"); claims and the ticket agents' labels now
  create a missing label on first use. (2) Two tickets ran at once on one machine: asking for a specific
  machine skips the busy check for the local machine, and the single shared dispatch-state flag is cleared by
  whichever overlapping run finishes first. "Busy" now also means a live `run_ticket` process exists
  (`ticket_pipeline._local_busy`). Also: my own tests were writing realistic ticket numbers into the real
  ticket-stages folder; stage logs are now isolated for the whole suite.
- **MR Review <-> boards, one to one (2026-10-05)**: `relations_service.parity()` pairs every open PR with the
  ticket it closes and that ticket's board column, and checks each ticket filed under "In review" has an open
  PR. MR Review shows it: each card says "closes #N <title>" with the board status (In review / sent back / no
  card / filed elsewhere) and clicking opens the ticket on its board; a summary line says "Matches the boards" or
  lists exactly what disagrees. The board's In-review column says "N waiting in MR Review" and links there; a
  "Waiting on you" strip across all projects (in review, ready-for-human) sits above the project tabs. A denied PR
  stays open but its ticket is now filed under Blocked as "Sent back from review", and MR Review shows the same
  PR as "sent back", so both views say the same thing about it.
- **Cross-project identity**: stage records and the failure breaker were keyed by bare ticket number, so
  clarity-captions #7 and marvin #7 would have collided. `gh pr create`/`gh issue comment` now pass `--repo`
  explicitly instead of relying on the process's directory.
- **Stage log keys (#216, 2026-10-07)**: every stage file, marvin's included, is `<owner>__<repo>-<n>.json`,
  lowercased (`g-eskayo__marvin-158.json`). `__` because the owner itself has a hyphen, so the key can be read
  back into a repo. Replaces `<n>.json` (marvin) and `<repo>-<n>.json` (owner dropped). Readers fall back to the
  old `<n>.json` for marvin only; the next write of that ticket moves it. `lib/migrate_ticket_stages.py` moves the
  rest (dry run by default, `--apply` to move). The mobile backend was reading `~/.claude/ticket-stages`, which
  nothing writes; it now reads the shared folder.
- **Merge refusals are recorded, as refusals (#215, 2026-10-07)**: every refused Approve (wrong order, wrong
  base, sent back, CI still running, project not set up, GitHub refusing without a conflict) goes into
  `pipeline-failures.jsonl` as `kind: "refusal"`, `sig: merge:<CODE>`, with `pr_url`, `project`, `ticket` and `stage`,
  and into the ticket's stage log as a failed `merging` stage (`refused <CODE>: …`). Dashboard-side checks record
  through `approve_guard.js`, webhook-side ones through `refusal_log.js`. **Refusal, not failure**: the circuit breaker
  counts only `kind: "failure"`, and three order refusals in two hours are the review screen working, not a broken
  environment; recording them as failures would pause the pipeline. Merge failures now carry `project`, so the
  breaker no longer counts another project's failures as marvin's. Webhook error lines start with an ISO time and the
  PR URL.
- **After a merge, check; at Approve, retest only on overlap (ADR 0061, 2026-10-09; replaced #225's rebase-all)**:
  when a PR merges, the webhook (`post_merge_rebase.js` `checkOpenPrs`) moves PRs stacked on it onto the base, then
  conflict-checks every other open PR with `git merge-tree` (no checkout, tests or pushes); results go to
  `~/.claude/logs/pr-rebase-status.json` (`GET /rebase-status`, MR Review on either machine) and a conflict onto the
  ticket's stage log. At Approve, a PR behind main is rebased and retested only when main changed a file the PR also
  changes (`sharedFiles`), **or when main changed a rule since the split** (a test or guard file, `RULE_FILE`; Gil
  2026-10-26, after PR #572 merged directly past a test the split added and turned main red); otherwise it merges
  directly, and main-health (which re-runs the suite on every main move and refuses merges while main is red) catches
  the rare cross-file break. Unknown overlap = retest. MR Review's refresh is
  the safety net for a missed stack move (`stack_retarget.js`). The pipeline scan still runs after the checks.
- **A conflict gets the cheap fix before any rebuild (2026-10-09, #314)**: the hourly scan used to send every
  conflicting PR's ticket back for a full agent rebuild. Now `conflict_repair.py` first rebases it in a scratch worktree,
  resolving only safe conflicts (`generated_paths.resolve_rebase`: generated files, changes main already has, and spots
  where both sides only ADDED lines, kept main-first), runs the merge gate's tests and pushes with
  `--force-with-lease`; the PR gets a comment saying what was resolved. A genuine conflict (an existing line changed on
  both sides) is handed to a small, isolated model call (`utility-call` launch kind, receiving own ticket's title and
  acceptance criteria, conflict hunks only, `Read`/`Edit` tools in a scratch copy of conflicted files, no repo access)
  before falling back to flag/send-back. Model verification ensures only conflicted files exist, no markers remain, and
  unchanged lines stay identical. If verification passes, the repair continues to tests and push as normal. Cost of any
  model call is recorded. A real conflict on a hand-made PR (not `pipeline/`) that model cannot fix is flagged on the
  PR once per commit and never sent for an agent rebuild; on a pipeline PR it is sent back as before, naming the files.
  Two repairs per scan; a commit that failed a repair isn't retried. The Approve gate's resolver gained the same
  both-added rule.
- **Approving and denying from MR Review (2026-10-05)**: the merge gate now reads the profile too. A project's
  PRs get Approve/Deny only if its profile says `"merge_from_dashboard": true`; the webhook enforces that
  itself (not just the screen) and refuses others with `NO_MERGE_PROFILE`. **Deny** needs no profile: the repo
  comes from the PR URL (it used to be hardcoded to marvin for the ticket comment, claim release, label and
  close). **Approve** is `gh pr merge` as before, but when the PR is behind its base branch the gate fetches and
  rebases in the PROJECT's clone against the profile's `base_branch`, then re-runs the profile's required
  checks in that scratch worktree through `project_profile.py verify` (the same measuring code the pipeline
  uses, one implementation); a failure goes back to the ticket as structured feedback (a failing XCTest is
  named). Stage records go to the project's own timeline. marvin-only steps (rebuilding the dashboard app)
  are skipped. If the machine hosting the webhook lacks a tool the required checks need, approve refuses with
  `ENV_MISSING` and does NOT send the ticket back for rework (the ticket did nothing wrong).
  **Verified 2026-10-05 for real**: a branch behind `main` in a local stand-in for GitHub went through the gate's
  own `rebaseAndRetest` in a scratch worktree of a clarity-captions clone, which called the real `verify`
  (real `swift test`, clean, 30s) and pushed the rebased branch; a deliberately broken XCTest came back as
  `GATE_TESTS_FAILED` naming `CaptionCoreTests.ThemeTests/testDarkAndLightBackgroundsAreTold`. The live webhook
  refuses a project with no profile (`NO_MERGE_PROFILE`) and lets an opted-in one through to the merge step.
  Not exercised: a real approve of a real PR (it would merge it). clarity-captions is opted in
  (`merge_from_dashboard: true`) independently of `dispatch`, which is still off.
- **Playbooks (#613, 2026-10-22; design `docs/plans/project-playbooks-2026-10-22.md`)**: one way of working per project type, written once so new work inherits it instead of rediscovering it. `config/playbooks/<type>.md` is for people and agents, `<type>.json` for code: stages, proof per stage, owner gates, the machine per stage, ship checklist, known traps and `variants`. A profile names one (`"playbook": "ios-app"`, optionally `"playbook_variant": "macos"`, which drops the device check, TestFlight and after-ship stages); `project_profile._validate` refuses an unknown playbook or variant, so a broken one drops out of dispatch and `selftest` says why. The executor's notes are the project's own notes followed by a section generated from the playbook (`executor_notes`, idempotent: a pasted copy is replaced, never doubled), so the profile's free text can't contradict it; anything the playbook doesn't fit is overridden in the profile. `selftest` also refuses dispatch on with `machines: []`. Onboarding sets the playbook from the detected stack (`profile_fragment` in `xcodegen-app` = ios-app, `swift-package` = ios-app/macos). First users: clarity-captions, marvin-mobile (now runs on mac-mini-1), nourished (dispatch off; no tests yet) and killer-sudoku (macos). The pipeline still runs a whole ticket on one machine: a stage's machine is guidance, not routing.

## Dashboard app — Portfolio tab (2026-10-02/03)

The portfolio site (`G-Eskayo/portfolio-website-updater`, WordPress + Avada) had visible inconsistency
across project pages (measured 2026-10-02: footer cards differing in height and overlapping their heading,
6 GitHub-link wordings / 4 looks, 17 projects sharing 12 thumbnails). Root cause: pages were hand-built,
so nothing enforced parity. The goal is not a nicer tab; it is **plug-and-play site building**: when a new
project is finished, MARVIN can create its page and update the site from a set of rules, with an LLM
involved only where judgment is needed (writing the words, picking a theme) and everything else deterministic.

**Environments.** The **dev site** (localhost:8080) is the pre-production copy of what customers will see:
the place to build and break things. **Production** is what customers see; promotion is Gil's manual act
(a push touching `deploy/` auto-deploys it, so nothing here pushes the portfolio repo). Everything MARVIN builds
writes to dev only.

**Where the repo lives (since 2026-10-08, #192).** `~/Developer/portfolio-website-updater` on each Mac, outside
iCloud. It used to be in iCloud-synced `~/Documents/Projects`, which made it ONE folder shared by both Macs; on the
mini, background jobs blocked forever opening it and then even an ssh shell got `Interrupted system call`. Now each
Mac has its own copy (both made from the same state: same commit, same uncommitted changes), and iCloud no longer
keeps them in step. The dev site's WordPress files are separate (`~/portfolio-dev` on the mini). Code finds the repo
through `project_catalog.portfolio_repo_path()`, never a hard-coded path.

### Language

- **Element**: one individual kind of thing that appears on the website, defined once: the project card, each
  of the three canonical buttons, the category sidebar, the site header, the page title bar, the Other
  Projects section, the footer, the section heading, each page layout (project, hub, All Projects, content).
  Instances of an element on pages are placements of it, never copies.
- **Element library**: the set of all elements, each with its generalized markup (content replaced by
  placeholders), where its look comes from (which CSS), the rules for using it, and the pages that use it.
  Shown in the dashboard's **Templates** tab exactly as it renders on the dev site, so it is the place to copy
  from. **Built once, by capture**: Gil approved the dev site's look, so each element is captured from the live dev
  site (markup + computed look) and generalized, instead of being re-derived from our own files. After that
  the library is edited deliberately, not re-captured.
- **Site rules**: the machine-readable statement of what a new project or page requires (URL shape, manifest
  fields, which elements in which order, which button where, image requirements). Rules, not prose, so a
  program can apply and check them. Today partly in `templates/design-rules.json` and the generators.
- **Project spec**: the small structured input for a new project (title, category, slug, subtitle, card
  description, body, stack, optional GitHub repo / download file, optional theme). The only thing an LLM
  needs to write.
- **Add-project pipeline**: the automation that turns a project spec into a finished dev-site change by
  applying the site rules and the element library, then checks it with the evaluation.

### Add-project pipeline (target)

1. Validate the spec against the site rules (`plan_new_project`, exists).
2. Render the project page from the project-page layout and its elements (renderer, exists).
3. **Create the page on the dev site** under its category (missing: the generators only update pages that
   already exist).
4. **Append the manifest entry** (missing: this was a copy-by-hand step in the old wizard).
5. Generate the image, let the person choose, apply it (variants, choose, delete, apply, exist).
6. Regenerate the category hub, All Projects and the sidebars from the manifest (exists); the Other Projects
   footer needs nothing, it reads the manifest.
7. Run the evaluation on the new page and the pages it touched (exists).
8. Report: what changed on dev, the manifest diff to review, and what the evaluation found.

Entry points: a dashboard action and a command-line script MARVIN calls (same code). The old interactive "New
project" form was removed from the dashboard on request (templates are a reference, not forms) and **was not
replaced by this automated path**: that gap is what this section closes.

### Components of the tab (as built)

- **Templates** = the element library (read-only reference, live previews, markup to copy, pages using it).
  Today these previews are re-renders of our template files inside a simulated page; the target is the
  captured element itself.
- **Site inventory** = descriptive: what is on the dev site today, crawled live (re-crawled when stale).
- **Guide & rules**, **Evaluation** (deterministic Playwright checks, no tokens), **Images** (generated art
  keyed to slug and theme; every variant kept; choose, delete, apply to dev).
- **Generated hero image**: deterministic art keyed to the project's slug and a chosen theme (a diagram of what
  the project is); existing images are colour inspiration only, never the key photo; uniqueness checked by a
  perceptual hash.

### Task list

1. **Done for the project card (2026-10-03):** captured from the live dev site (`lib/portfolio_elements.py` →
   `templates/elements/project-card.json`): 72 placements on 22 pages, 1 look, 1 geometry, 0 deviations; shown in
   Templates with its look, provenance (which CSS rule sets what), usage and a "verify" button. The capture found and
   fixed two real deviations (legacy per-page CSS overriding the card's padding and min-height; hand-built cards on
   `/distributed-llm-inference/`, now filled by the footer script via `data-category` on the mount).
2. **Done for the card:** parity check (`lib/portfolio_parity.py`): renders the element exactly as the dashboard
   previews it and compares look, geometry and font loading with the captured element. Fails on the old broken preview.
3. **Done for the card:** the evaluator compares every placement (also pages outside the manifest) with the captured
   element: markup, look per part, geometry (`element-markup/look/geometry`), instead of fixed numbers.
4. **Done (2026-10-05):** site rules in one module, `lib/portfolio_rules.py` (categories and hub slugs, required spec
   fields, slug shape, action-button order, image sizes and uniqueness distance, plus the evaluation's thresholds), with
   Gil's overrides in `templates/design-rules.json`. The pipeline, template renderer, apply step, image generator and
   evaluation all read it; tests fail if a consumer grows its own copy. The Guide & rules tab shows the effective rules.
5. **Done:** add-project pipeline (`lib/portfolio_add_project.py`, dashboard "Add project" tab): spec in → unique image,
   page created under its hub, manifest entry appended, hub/All Projects/sidebars regenerated, evaluation run. Proven end
   to end on the dev site with a throwaway project (then removed).
6. **Done for generated pages (2026-10-05):** the hub, All Projects and category-section layouts exist only in
   `templates/*.html`; the generators fill them through `bin/_card.py`, the renderer through `portfolio_templates.py`, and a
   test asserts both produce identical pages. The 9 legacy WP Coder project pages are still hand-built (their cards, GitHub
   links, header and footer already conform; their layout does not).
7. **Done for buttons, header, title bar, sidebar, Other Projects section, footer (2026-10-05):** captured from the live
   dev site into the library (generalized in the page by placeholder rules; per-page state such as the current menu item
   removed; each part records only the properties the element sets; fonts compared by the family drawn). All seven
   dashboard previews match the live site (parity), and the evaluator checks every element wherever it appears:
   100 page/viewport combinations, 0 findings. Capturing them also surfaced and fixed the last legacy GitHub links
   (Anomaly Detection's `href=" https..."` with a stray space, SkineeDipping's WP Coder block). The GitHub rule is now:
   the page has the canonical button; further plain links into the repo are references. Page layouts (project, hub, All
   Projects, content) are still to capture. The download button has no live placement yet (library entry from its template).
8. **Page layouts captured (2026-10-05):** `lib/portfolio_layouts.py` reduces each page's frame to a structure-only skeleton
   (zones in order; embedded elements as tokens; the authored body as one zone; the action row optional) and compares it
   with the template's. Result: hub 3/3 and All Projects 1/1 follow their layouts; project pages 6/17 (the five modern ones
   plus the pilot below); the other 11 are the migration queue, each with its reason, shown as a "legacy layout" badge in
   Site inventory and in the layout's Templates entry.
9. **Legacy migration, pilot done (2026-10-05):** `lib/portfolio_migrate.py` rebuilds a WP Coder "sandwich" page from the
   project-page template: reads hero, title, subtitle, body and the repo link, saves the original (page + WP Coder blocks)
   to `~/.claude/outbox/migrations/<slug>/`, rebuilds, re-wraps the sidebar; `--plan` writes nothing, `--rollback` restores.
   A missing Stack line is reported, never invented. Pilot: Anomaly Detection (rollback and re-migration both exercised).
10. **Legacy migration, batch done (2026-10-05):** 15 of 17 project pages are now built from the layout (5 modern + 10 migrated) (the stacks were taken
   from each page's own text). Guards added: a rebuild that would lose any of the author's words is refused (it stopped two
   pages), the first backup is never overwritten, hard-wrapped text is tidied (WordPress had turned it into mid-sentence
   line breaks), and a leftover "Project Website:" label goes with its link. **Two pages left on purpose:** Helicopter
   Crutches (a long design-process write-up with image/text rows outside the card) and SkineeDipping (a multi-section
   technical write-up). They are a different page type: they need either their sections folded into the card or a second
   "long-form project page" layout in the library: a design decision, not something to automate.
11. **Done (2026-10-08):** style catalog and prompt builder (`lib/portfolio_styles.py`, `portfolio/image-styles.json`): data file of eight art styles and eight moods, with module functions to load, look up, and build image generation prompts from a project's public description. Task 1 of the image-maker initiative.

### Long-form project page (decided and built 2026-10-05)

Gil wants more of his projects to be long form: room for diagrams, detail and showing as well as telling. A second project
layout, alongside the short **project page**, built from the same elements (hero, title card, subtitle, Stack line, action
row, Other Projects footer) plus a stack of **sections** after the title card.

- **Layout zones**: hero -> title card (title, pink subtitle, a short LEAD summary, Stack line, action row) -> N sections ->
  Other Projects. A page's layout is chosen by what it needs: short pages stay on the project page.
- **Section**: a centred heading and a body of free-form content, optionally built from the section parts below. Sections are
  the repeating zone; any number.
- **Section parts** (each a library template, so each is copied, not hand-made): **figure** (a full-width image or diagram
  with a caption), **figure row** (image and text side by side, either way round), **callout** (a highlighted note), plus the
  existing paragraph, list and code styles. Diagrams are images (PNG/SVG) or inline SVG.
- **Style** lives in its own stylesheet (`deploy/longform/longform.css`, versioned by mtime like the card's), never inline.
- **Pipeline**: the add-project spec can carry `layout: "long-form"` and `sections`; legacy long pages migrate with
  `portfolio_migrate.py --layout long-form`, which keeps every block of the original (the content-loss guard applies) and
  only standardizes the frame around it. Capture and conformance treat a project page as following EITHER project layout.
- **Built**: `templates/longform-page.html` + parts (section, figure, figure row, callout) in the Templates tab with live
  specimens (a sample diagram included); `deploy/longform/longform.css` + `enqueue-longform.php`; layout capture with a
  `{section}` zone; `portfolio_migrate.py --layout long-form` (keeps every block of a one-block legacy page; the content-loss
  guard applies); the add-project pipeline and the dashboard's Add project tab accept `layout: long-form`, a lead and sections
  (`## Heading` starts a section). Helicopter Crutches and SkineeDipping are migrated: all 17 project pages now follow a
  layout (15 short, 2 long-form).
- **More projects converted (2026-10-05):** `lib/portfolio_longform.py` turns a short project page into a long-form one by
  making each bold heading ("Key Contributions:", "Skills Demonstrated:", "Links:", or a heading tag) its own section;
  lead, title, subtitle, hero, Stack line and buttons carry over; nothing is dropped (guard) and `--rollback` restores. Eight
  pages converted: Anomaly Detection, Regression & Classification, Resume Selector, Random Number, Pipeline, MITRE, Mancala,
  Marketplace Agent (10 long-form pages in all). Left alone, with reasons: Algorithms and Bug Bounty (headings repeat: the
  blocks need grouping by hand) and the five modern pages (Marvin, Paper Dive, Resume Tailor, Killer Sudoku, Clarity
  Captions: short by design, no section structure; they become long-form when they get new content, not by restructuring).

### Element pipeline and the card text box (2026-10-05)

- **One text-box size**: every project card's text box is 300 x 244 px (never within 14px of its photo's borders; narrower only where the photo is) wherever it appears (hub, All Projects, Other
  Projects footer), with the title in a fixed two-line band, the description centred in the space below and Discover pinned
  to the bottom, all on one centre line. 280 is the narrowest desktop column (the hub beside its sidebar at 1100px).
- **Pipeline** (`lib/portfolio_sync_dev.py`, shown and runnable in the Templates tab): repo `deploy/` files -> the dev
  site's own copy (only files that differ) -> regenerate hub/All Projects/sidebars -> capture every element and layout ->
  dashboard-preview parity for every element -> evaluation. Result in `~/.claude/portfolio/pipeline-status.json`.
  Cause it closes: nothing copied `deploy/` to the dev site, and the stylesheet carried a constant `?ver=1.0`, so an edited
  card looked right in one place and stale in another. The version is now the file's mtime, and the dashboard never caches
  dev-site responses.

## Citation-graph knowledge base (built 2026-07; ran once, 2026-07-13)

Status, corrected 2026-10-26 (marvin#699):
- `skills/paper-dive/scripts/paper_graph.py` is built and filled `paper-knowledge` once: 129 papers, 16 seeds, all
  hop-1 `reference` edges.
- A seed that Semantic Scholar doesn't index can only get references, never citations.
- The continuity checker judges both directions, with the earlier paper's claim first:
  - **citation**: the other paper cites the seed, so it's the later work.
  - **reference**: the seed cites it, so it's the earlier work.
- It exits with an error when it finds no pairs, rather than writing an empty report.
- Only the first edge that discovered a paper is stored ([[0009]]), so the collection is a tree, not a graph.

- **Seed paper**: the paper a citation-graph traversal starts from — all relevance scoring is
  similarity-to-seed, not similarity-to-parent-node.
- **Reference edge**: a backward link — a paper the current node cites. The primary-source
  backbone of the traversal.
- **Citation edge**: a forward link — a paper that cites the current node. Situational context
  (what got built on top of this), not primary substance.
- **Relevance floor**: the minimum embedding-similarity-to-seed a candidate paper must clear to be
  expanded at all. Shared across both edge types.
- **Result-intent bypass**: a citation Semantic Scholar tags as substantively engaging with the
  seed's findings (as opposed to a passing "background" mention) is pulled in regardless of its
  rank against the top-K cutoff — an imperfect but real safeguard against silently dropping
  rebuttals.
- **`paper-knowledge` collection**: the persistent ChromaDB collection storing every paper ever
  ingested via any citation-graph traversal, across all investigations — the visited-check that
  prevents re-fetching/re-embedding a paper already known queries this collection, not a
  per-traversal temporary set.

## Pre-dispatch "work already exists" guard (2026-10-05)

`lib/ticket_evidence.py` checks git/PR facts before `ticket_pipeline` dispatches: an open PR, a `pipeline/*` branch or a `refs/rescue/*` ref means **in-flight**; commits on the base branch mentioning `#N` means **looks-done**. Either one removes the ticket from dispatch (logged `skip repo#N`). Unreadable facts fall back to dispatching, so a gh hiccup never stalls the pipeline. The same evidence is shown on Activity cards (`ticket_evidence.py report <repo>` -> `getEvidence` in boards.js, cached 5 min): a chip, and a ready/backlog card's reason says work already exists. A commit that merely *mentions* #N can be a false positive (e.g. a baseline-metrics commit), so it is worded "commit mentions this", never "done".


## Device columns on Health ▸ Checks (2026-10-05, placed 2026-11-12)

`lib/device_status.py` gives one row per device in `marvin-network.json`: idle / busy (task) / unreachable. It reuses task_dispatch's readers, but a failed SSH read is *unreachable*, not idle (task_dispatch's own reader treats failure as idle, which is right for picking a machine and wrong for a status view). Shown at the top of Health ▸ Checks (`DeviceColumns.jsx`, cached 8s); this machine's column embeds `DispatchStatusBadge`. Closes #115 and #117.

## Chat helpers in Workshop ▸ Now (2026-10-22, #612; moved 2026-11-12)

Helpers a person's chat starts with the Agent tool showed nowhere ("where is the investigation running?"). Now each one is a
run log in the jobs folder (`lib/chat_helpers.py`, `~/.claude/logs/jobs/helper-<agent id>.json`, the `job_events` format plus
a `helper` block: chat request, session, machine, transcript, links). The writers are Claude Code hooks (interactive sessions only,
in `marvin_hooks.HOOKS`, 5 s cap there and 3 s inside the script): SubagentStart creates it, PostToolUse `Agent` names it
(`description`), PreToolUse `SubagentHandback` holds the report, SubagentStop ends it (done with a one-line summary and the
tickets/PRs its report names, derived from the text; failed if there is no result). Hooks are used, not transcript scans: they are
the event. No per-tool heartbeat (it would cost a process on every tool call in every chat): a helper killed mid-run is
"stopped unexpectedly" once its own transcript has been quiet 15 min, decided when the log is read. Newest 30 kept per Mac
(~2 KB each); a running one is never pruned. Workshop ▸ Now lists them with the parallel toggle controls; they are not counted 
among Health's agents. The other Mac's come from its webhook server's `GET /helpers` (the `/sessions` channel, #331), read 
through a 10 s cache with a 30 s backstop, since that Mac has no push channel. Gil applies the hooks on each Mac with `marvin_hooks.py install`.

## Project goals on the boards and in Activity (2026-10-26, #625's progress strip)

- Every project profile (`instance/config/projects/<repo>.json`, ADR 0071) carries `goal`, `signals` ([{name, better:
  up|down}]), optional `status` (active | parked | done (handed off) | archived) and `goal_set`, set by Gil 2026-10-26.
- **Board top**: "Goal: …" under the project name, then one chip per signal ("name ↑/↓  —"). No project goal → its
  status (Parked / Done / Archived) instead. **Activity ▸ Projects**: one row per active project (name, first clause of
  the goal with the full goal as tooltip, signals as "name —", and moving / stuck); parked, done and archived collapse
  into "N parked or done". Tapping a row opens that board.
- **Moving** = that repo's PRs merged in the last 7 days (the Merged view's saved list plus the merge server's own
  record, deduped by URL). **Stuck** = open `hold` tickets + needs-you tickets (the boards' overview) + looping tickets
  (planned 3+ times in 24 h, from the local stage logs); "held" when every stuck ticket is on hold. Signals are not
  measured yet: every value is "—", "not measured yet".
- Cost: profiles read once at load and again only on a profile file change (the `goals` file trigger), O(projects).
  The rows are built from memory and local files only, no GitHub call (`electron/main/project_progress.js`).
  A missing instance dir (public engine install) shows nothing.

## Safety reviews on Health (approved 2026-10-26, ADR 0015's missing review step)

- **Where**: Health ▸ Safety reviews (N), a view beside Checks / Autonomous agents / Project readiness. The approved
  path was "Vitals ▸ Needs a decision ▸ Safety reviews"; neither Vitals nor a "Needs a decision" area is built yet, so
  this is the smallest entry point, and moves there when they are.
- **One card at a time**, every entry (Gil chose to review all of them: no sampling, no archiving): source · date,
  risk and limit (score, tau), "Why held" when the entry has a flagged reason, an excerpt, "Show full item".
  **Fine, let it through** = approve, **Fix it** = modify with a note, **Block** = deny. "N of total" counts this
  session's answers into the total. No undo: an answer is recorded as a calibration label at once and the entry
  leaves the file, so undoing it would need a second writer for both.
- **One parser, one writer**: `process_quarantine_reviews.py` (`list`, `answer`). An entry is found by a hash of its
  header and text (never its position), in the file as it is at write time, under a lock, written by temp file +
  rename. `verify.quarantine()` appends through the same lock. An answered entry's own lines go but its trailing
  divider stays, so two Macs answering adjacent entries merge in git without a conflict (tested).
- **Untrusted text, rendered readable**: entries are model output, rendered as markdown (Gil, 2026-10-26) with the
  Docs styles and `issueBody.safeUrl`, stricter than Docs: raw HTML shows as escaped text, no image loads, only
  http(s)/mailto links (opened outside the app). The excerpt is cut at a line end, never inside a code fence. A
  "modify" note is one line of data, kept with the label in `calibration.jsonl`.
- **No polling**: read on open and on the `quarantine` file trigger (`triggerHub.watchFiles`, as for goals).
- **One calibration, tau per loop** (decided 2026-10-26): answers from any Mac are recorded on the primary host
  (`shared_labels.py`; the registry's macOS desktop, as the dashboard's webhook default) through its webhook
  (`POST /safety/label`), queued in a local outbox while it is away and delivered on the next run, de-duplicated by
  entry hash. Tau is per loop from 20 labels, else the global tau (all loops, from 20), else 0.3, never below 0.3,
  and the whole map is recomputed on every label (#599). Other Macs cache the primary's map (`GET /safety/taus`).

## Box memory review (proposed 2026-10-30, ADR 0082, marvin#912)

- **Box item**: one change a Claude session on mac-mini-2012 made to memory or handoffs: a new memory, an edit, a
  delete, a handoff (new or edited), a handoff delete, or one MEMORY.md index line added or removed. Untrusted data,
  identified by a hash of its kind, name, starting hash and content (`lib/box_memory_export.py` makes them on the box).
- **Box outbox**: `~/.claude/box-outbox/` on the box, outside the synced tree. Items are captured there before the
  mirror resets an edit away, and pruned once the mirror brings the same content back (or after 30 days).
- **Pull**: the primary Mac runs the export on the box over ssh and reads stdout; the box never pushes (ADR 0069).
- **Trust layer**: kind × risk (`memory-new.high` = a new feedback/user memory). Its own streak of clean approvals in
  `~/.claude/box-memory/trust-ramp.json` (the ADR 0064 ramp code, separate file). Open after N; some layers never open.
  **Clean approval** = Gil's Fine on an item that was not flagged. Flag, Block, Fix it or revert reset it.
- **Held item**: shown as a `box_memory` card in Health ▸ Safety reviews (Fine applies, Block drops, Fix it drops with
  a note). **Auto-passed item**: applied without a card because its layer is open; still in the audit log.
- **Collision**: the Mac's file no longer matches what the box started from. Always held.
- **Revert**: `box_memory_review.py revert <audit id>` restores what an apply replaced, if untouched since.

## Merge order and the sent-back loop (2026-10-05)

- **Order:** ~~a PR waits on every OLDER open PR in its repo that shares a changed file; Approve is disabled with the reason.~~ Replaced 2026-10-30 by the **merge queue** (below, marvin#231): Approve is no longer refused for order; the queue decides each PR's turn.
- **Merge state survives navigation:** `merge_ops.js` holds each PR's merging / re-engaged / error state in the main process.
- **Sent-back loop (closed, Gil chose the in-place option):** a `needs-reengagement` ticket is re-dispatched even though its first attempt's PR/branch/rescue ref exist (the existing-work guard exempts those, but not commits already on the base branch). The executor rebuilds `pipeline/<ref>` from the current main, `mr_raiser` pushes with `--force-with-lease` (pipeline branches only; the old work is kept under `refs/rescue/`), and an already-open PR is updated and commented instead of duplicated. Opening the PR clears `needs-reengagement`. After 3 claims a ticket is left for a person (`MAX_REENGAGE_ATTEMPTS`).

## Merge queue (decided with Gil 2026-10-30, marvin#231)

- **Merge queue**: one per repo, kept by the merge server, so the desktop and the phone approve into the same one.
  Approving a PR puts it in the queue instead of merging it on the spot; the queue merges its PRs one at a time, each
  rebased onto the main of its turn and retested, with no further clicks. Approving a PR already queued keeps its place;
  new commits on a queued PR keep its place too, and the new commit is what gets tested. A PR that fails leaves the
  queue with its reason; one that conflicts stays queued while MARVIN resolves the conflict.
- **Merge order**: the queue's order, worked out by MARVIN, never listed by the owner. A stacked PR goes after the PR it
  is built on; then the order approved. While main is red, only a PR that fixes main goes.
- **Auto-restack** (marvin#1680, `dashboard/webhook-server/restack.js`): a stacked PR (its base is another open PR's
  branch) follows that PR. On the GitHub change ping, each stacked PR whose base PR's head is not in its history is
  rebased onto that head and retested with the gate's tests, base first (a three-deep stack restacks the middle, then
  the top onto the middle's new head). A base whose history was rewritten is restacked `--onto` the head last seen in
  step, so its old commits are dropped, not replayed. A push to the base mid-restack starts it over, and nothing is
  pushed unless it contains the base's live head. A conflict goes to conflict repair (`conflict_repair.py restack`,
  code-only); one it cannot fix goes on the ticket's timeline. Low disk: it waits for the next ping. A base closed
  without merging closes the PRs stacked on it, with the reason, and sends their tickets back (claim off,
  `needs-reengagement`). A merged base is still the post-merge step's (it moves the stacked PRs onto main).
- **Main-red fix**: a PR that closes the ticket saying main is red (or an incident ticket). It jumps the queue; every
  other PR waits for it.
- **Queue line**: the one line under a PR's title in MR Review saying where it stands: its place ("queued · 2nd · starts
  after #971") or what it waits for ("waits for #936 (it's built on it)", "main is red · waits for #986", "checks
  failing: …", "conflicts with main after #970 · MARVIN is fixing it"). A PR's own blockers are said before what it
  waits for, since they need doing whatever merges first. Written so the next-step view (#860) can read it.
- **Answers not built yet**: the owner answered a PR's Decisions, but no reply says they were acted on and no work
  commit came after them (merging main in doesn't count). It is MARVIN's move: the PR never merges like that, and
  approving it asks for the follow-up at once.
- **Answers as built** (owner, 2026-11-02, PR #987): answers that only pick the option the PR says it built, with no Note
  and no written answer, need no more work and no reply: the PR can merge. A question that marks no built option only
  counts when its first option, marked Recommended, is the one picked.
- **Queue line, once**: the line is left out when the card's headline already says the same thing.
- **One card, both states** (owner, 2026-11-02): a queued PR's card reads "Approved: in the merge queue" with its queue
  line; when its turn comes the same card becomes the merge pipeline (the stage strip), on every Mac, whichever device
  approved it, and a Mac that opens mid-merge catches up to where the merge is.
- **GitHub CI is the one judge of main (2026-12-02, marvin#1094):** "While main is red, only a PR that fixes main goes"
  now means GitHub's check-run status on main's current head is authoritative. The local `main_health.py` suite run
  (nightly and on-demand, display-only) does not hold merges. See ADR 0061, ADR 0064, ADR 0078.
- **Red tickets: label main-red only (2026-12-04, marvin#1546):** `isRedTicket` and `is_red_ticket` now count only the
  `main-red` label — removed the bug+p0+title path (`bug` + `priority:p0` + "Main red" in title). The title-based
  detection let a priority bump on ticket #1094 itself hold all 20 open PRs for ~17h on 2026-12-03; the fix removes
  that path rather than scoping it narrower. Only the merge gate and auto-merge now check red-ticket status; the
  automated CI job (`lib/main_red.py`) creates the tickets with the label. Hand-filed tickets must also use the label.
- **One re-run before red (2026-12-11, marvin#1658):** a failed first attempt of CI on main opens no ticket;
  `.github/workflows/main-rerun.yml` re-runs its failed jobs once, only while that commit is still main's head. The
  second attempt decides: red again opens the main-red ticket as before; a pass files "Flaky on main: <check>" (labels
  `flaky`, `flaky:<check>`, p2: never main-red, so it holds nothing); a re-run cancelled while its commit is still the
  head counts as red. While the re-run is in flight the queue waits with "main: re-running a failed check". Why: on
  2026-12-10 an apt mirror hiccup failed "Python tests" before any test ran, and every PR waited ~22 h on a main that
  was never broken. CI's setup installs apt packages through `.github/apt-install.sh` (retries, says it was apt).

## clarity-captions app-build check is now required (2026-10-05)

The profile's `spike-app` tier (xcodegen + `xcodebuild` for the iOS Simulator SDK, signing off) is enabled and **required**, so both the pipeline's verification and the dashboard merge gate fail a PR that breaks the app build, not just CaptionCore's `swift test`. Selftest on main: build ok, 85 tests, about 3.5 min. Needs `xcodegen` (Homebrew, installed on the mini) and the 234 MB Sortformer model, which the `diarizer-model` setup step links into each worktree, and the 484 MB Parakeet Ultra model (`asr-model`), both through `lib/model_cache.py` (fetched once per machine, refetched if the cached copy is incomplete; #1114). Build output goes to a shared `DerivedData` in that cache dir. Only `mac-mini-1` has these; a machine without them releases the claim without a strike.

## Base-branch rule (2026-10-05, from finance-os #8)

`gh pr merge` merges into whatever the PR *targets*. finance-os #8 targeted `feature/bills-table`, so it showed MERGED while `ipc/bills.js` never reached main; #9 and #10 target the same side branch and now conflict with it. Rules, enforced in the webhook (`assertTargetsBase` in `merge.js`, refusal `WRONG_BASE`, not sent back for rework) and mirrored in the dashboard (`baseProblem` in `pr_order.js`: the button is disabled, and it names the parent PR when the side branch is another open PR's head). Open: finance-os needs a human decision on how to land `feature/bills-table`; its tracked `graphify-out/` files and `package-lock.json` change in every PR, which is what makes unrelated PRs conflict.

## Generated files stop causing conflicts (2026-10-05)

A profile can declare `"generated": [{"path", "unless"?, "regenerate"?}]` (`lib/generated_paths.py`). One implementation, two uses: (1) the pipeline leaves those paths out of its commit (`mr_raiser._leave_out_generated`), except that a lockfile is kept when `package.json` changed in the same change (`unless`); (2) the merge gate, when a rebase conflicts ONLY in generated files, takes main's copy, runs `regenerate` if given, and continues (`rebaseAndRetest`'s resolver). A conflict in real code still fails the gate, and the files stay tracked. finance-os declares `graphify-out` and `package-lock.json`. Not covered: a post-merge job to refresh them on main (they go stale between refreshes).

**Already-on-main conflicts (2026-10-05).** `generated_paths.resolve_rebase` also resolves a non-generated conflicted file when main already contains the PR's change to it (the commit, reverse-applied to main's copy with context ignored, goes through, and every added line is present in main's copy), and drops a commit that becomes empty. It is deliberately strict: finance-os #9/#10 did NOT qualify for `package.json`, because they added `vitest ^4.1.11` while main deliberately pins `^2.1.9`. That is a judgement call, so the gate refuses and says which files, and a person decides. Resolution applied by hand for those two: take main's `package.json`, regenerate the lockfile, run the project's tests, push with a lease on the starting SHA. After it, #9 touches 2 files and #10 four, none shared, so they can merge in either order.

## Conflicts are caught before anyone clicks Approve, and the "boards disagree" alarm re-checks (2026-10-05)

- **Auto send-back:** each pipeline scan runs `_requeue_conflicted_prs` over the board repos: an open PR that GitHub reports CONFLICTING gets its ticket labelled `needs-reengagement` with a comment saying why, and the sent-back loop rebuilds it on the current main (same PR, force-with-lease). Tickets already sent back, `pinned` or `held` are skipped. This fixes the pattern behind clarity #48 and finance-os #9/#10: parallel PRs that all touch a hotspot file (ContentView.swift) and conflict once the first lands.
- **MR Review:** a CONFLICTING PR shows the reason and its Approve button is disabled; "nothing to do here", it is already being reworked.
- **Parity alarm:** the board files a ticket under In review from its pipeline stage log (`verifying`/`gate`/`merging`) even before the PR exists, while the PR list comes from a cached GitHub read. Those two can briefly disagree ("filed under In review but has no open PR"). `parity()` now re-reads with fresh data before reporting and shows only what persists.

## Merge queue of one, and machine failures are not code failures (2026-10-05, from clarity #49)

- **Cause of #49:** all app builds shared one `DerivedData` folder (I did that to save disk), so a pipeline build and the merge gate's build collided ("database is locked"), and the failure was filed as "Regression/quality" and the ticket sent back. Fixed: each build gets its own temp build folder (profile command), deleted afterwards.
- **Serial merges per repo** (`inRepoQueue` in `merge.js`): one `mergePr` at a time per repo, in the order asked, failures don't block those behind, different repos run in parallel. Removes the "base branch was modified" races and gate-vs-gate collisions. `BASE_MOVED` is now a retryable classification.
- **`GATE_INFRA`** (database locked, no space, lost network, ...) refuses without sending the ticket back; the PR can simply be approved again. Real test failures still send a PR back.
- **A GATE_INFRA refusal names its cause** (2026-10-28, after Approve on #600 and #739 was refused with a generic line while the Mac mini had 1.6 GB free): `failure.js` `infraCause` turns each GATE_INFRA signature into one plain sentence ("The Mac mini's disk is nearly full (1.6 GB free, the check needs 5.0 GB)"), with the machine's label derived from its device id. That sentence is the refusal's message (dashboard, MR Review, the webhook log, the refusal record) and the gate stage's detail after the code, which the stage strip shows as the **cause** ahead of the code's generic remediation. The code stays GATE_INFRA.
- **First aid before a disk refusal**: when the gate's disk check (`MIN_GATE_FREE_BYTES`) fails, it runs the registered first-aid step `disk-clear-rebuildable` (`purpose_metrics.FIRST_AID`, which calls `cleanup_sweep.clear_rebuildable`: the sweep's own aerial-video keep-newest and `disk_trim`'s allowlisted caches, nothing else, single flight with the daily sweep) once per approve, measures again, and goes on if there is room now. The refusal says first aid ran and what it freed. The same step runs when the health check (already scheduled) reports a measured yellow/red `disk:space` for a Mac, at most once an hour per Mac (`health_checks.react_to_low_disk`): a trigger on an existing measurement, not a new loop.
- **Disk triggers** (marvin#765, `lib/disk_triggers.py`): cleanup hangs on the events that use the space, not only the daily sweep. **Pre-flight**: `helper-tab` (and so every lane line) checks free space before a helper starts; below the gate's floor (5 GB, same as #690) it runs the reclaim once (first aid's trims, merged PRs' worktrees, the download cache's cap), then starts or refuses in plain words. **After a merge**: the merge server's default after-merge step starts the pipeline scan and `disk_triggers.py after-merge`, which runs the first-aid step `disk-clean-merged-worktrees` on every Mac: worktrees of merged PRs, found through each clone's `git worktree list` (so `~/Developer/<repo>-<n>` too), are removed with their Xcode DerivedData; uncommitted or untracked work, a process inside, or commits the merged PR lacks keep it. **Download cache** (`lib/download_cache.py`, `~/.cache/marvin-downloads`, `$MARVIN_DOWNLOAD_CACHE` in every helper): capped (`config/disk_triggers.json`), least recently used first, never a pinned entry (`pin NAME --pid`) or one still being written; enforced after each fetch, when a helper ends, and in the reclaim. **Aerial videos**: a `WatchPaths` job (`com.marvin.aerial-watch`) trims the moment the folder grows, behind `aerial_watch_trim` (off until the owner chooses item 1). Every trigger logs to `~/.claude/logs/disk-triggers.jsonl`; Health `disk:activity@<mac>` shows what work wrote since the last check and what the triggers freed, yellow when work was refused for space.
- **Memory guard** (marvin#845, `lib/memory_guard.py`): no new heavy work while the kernel's memory pressure (`kern.memorystatus_vm_pressure_level`) is at warn or critical, and **nothing is ever stopped to make room**. It checks in `helper-tab` (so every lane line), the ticket pipeline before it claims, `task_dispatch` for work it runs on this Mac, and the merge gate before a rebase + retest (`MEMORY_PRESSURE`, action retry). A refusal says it in plain words ("The Mac mini's memory is under pressure, so #N waits"), tells the owner once, and queues the same launch in `~/.claude/memory-guard/queue/` (oldest first, one per key). **Resuming** is event-driven, one item per trigger: a helper's, a dispatched task's or a merge's end runs `kick`; a check at normal with work queued starts the watcher; the watcher holds a `DISPATCH_SOURCE_TYPE_MEMORYPRESSURE` source, but measured live on the Mini (2026-10-30) macOS sent a small listener no note at all, so it also watches the queue directory and ends once the queue is empty. Health `memory:pressure@<mac>` shows the level, what waits and what was refused and resumed in 24 h (the phone reads the same Health status). Log: `~/.claude/logs/memory-guard.jsonl`.
- **Failure families seen in `pipeline-failures.jsonl` on 2026-10-05:** base moved/conflicts (NOT_MERGEABLE x8, REBASE_CONFLICT x7, UNKNOWN "base branch was modified" x3), executor timeouts (claude-timeout x7), finance-os test runs producing no output (x9), gate test failures (x2). Prior art: GitHub's merge queue is NOT available on personal-account repos; bors-ng / Zuul (serialise, test on the latest base) and Renovate (recreate conflicted PRs from the new base) are the models this pipeline now imitates.

## Timeouts, empty finance-os runs, and the merge popup (2026-10-05)

- **claude-timeout (8 of 41 planning calls):** not random. Planning calls that finish take 85-298s, many at 255-298s, against a 300s wall, so about 1 in 5 died for being slow. `PLAN_TIMEOUT_S` is now 900. Other long steps already had 900.
- **finance-os "produced no result" (14 records, all `npm error Missing script: "test"`):** finance-os main had no `test` script, so the required unit-test tier could not run at all (these were gate runs on #7 and #10 before #8 landed the script). None of the three repos has GitHub Actions; the dispatch gate and the merge gate ARE the CI. A missing test script is now reported as "this project has no test command yet" and, at the merge gate, refuses WITHOUT sending the PR back (`GATE_INFRA`).
- **Merge popup:** the native "Merge PR #N?" dialog is now opt-in (`confirmMerge` in the app's `prefs.json`, default off). The Approve & Merge click is the decision; duplicate starts are refused, and the gate retests. Deny/Drop still confirm.

## CI on GitHub (2026-10-06)

None of the repos had CI; the pipeline's dispatch gate and the merge gate were the only checks. Added `.github/workflows/ci.yml` to three repos (PRs: clarity-captions #57, finance-os #12, marvin #138), all green on their first real run:
- **clarity-captions** (public, free): `macos-26`; `swift test` (140 tests, 2 skipped) and the app build for the iOS Simulator (xcodegen, cached 240 MB speaker model).
- **finance-os** (private, uses monthly minutes): ubuntu, Node 20; Electron + better-sqlite3 rebuild, `npm test`.
- **marvin** (public, free): ubuntu, Node 20; dashboard vitest only (561 tests, matches local). The Python suite is NOT in CI: it needs a pinned requirements file and some tests read machine-local state.
Pushing workflow files needed `gh auth refresh -h github.com -s workflow` (the gh token had no `workflow` scope). Copies of the workflows are in `~/.claude/outbox/ci-workflows/`. Minor: GitHub warns the v4 actions run on Node 20 (deprecated); bump them when v5 is the norm.

## Python stack template for project onboarding (2026-10-07)

Added `config/onboarding/python/` stack template (ADR 0036, ticket #144). Detects Python projects from `**/*.py` glob, priority 30 (lowest, so it's a fallback after Swift/xcode/Node). During inspection, checks:
- `requirements_pinned`: all dependencies in `requirements.txt` must have `==`; if only `pyproject.toml` exists, a lock file (`poetry.lock` or `uv.lock`) counts as pinned.
- `tests_read_machine_local`: scans `test_*.py`, `*_test.py`, and `conftest.py` files for `Path.home()`, `expanduser()`, `~/.claude`, or `os.environ["HOME"]` — any match flags the project.

During planning, if either condition is unmet, `plan()` marks CI as `needs-human` with both problems named in the reason. If both are clean and no workflow exists yet, CI state is `missing` and the template can be applied. If a pytest workflow already exists, CI is `ok`. The template generates `.github/workflows/ci.yml` with ubuntu-latest and pinned Python 3.11, running `pytest`. Marvin's own repo would hit the machine-local flag (tests read `~/.claude`) and unpinned flag (no `requirements.txt`), keeping its Python suite out of CI until both are fixed — matching the 2026-10-06 decision.

## Node + pnpm + Turbo stack template for project onboarding (2026-10-07)

Added `config/onboarding/node-pnpm-turbo/` stack template for monorepos using pnpm and Turbo (ticket #227, ADR 0036). Detects via `file_any` rule (`pnpm-workspace.yaml` or `turbo.json`), priority 15 (before `node-electron`'s 20 since workspace/turbo markers are stronger signals than a `package.json` content scan). During inspection, checks `tools_installed` now includes `pnpm` (extended the tools list). During planning, uses a generalized `family: "node"` field in the stack profile — both `node-pnpm-turbo` and the existing `node-electron` declare `family: "node"`, so a data-driven check (`matched_stack.get("family") == "node"`) replaced the hardcoded `elif detected_stack == "node-electron"` branch, allowing a third Node stack later without a code change. CI marker detection checks for `pnpm test`, `pnpm run test`, `turbo run test`, or `turbo test` in the workflow. The template generates `.github/workflows/ci.yml` with ubuntu-latest, Node 20, `corepack enable` (to pin pnpm version from `packageManager` in package.json), `pnpm install --frozen-lockfile`, and `pnpm test`. Generated candidates: `node_modules`, `pnpm-lock.yaml`, `.turbo/`. **Unblocks G-Eskayo/nourished planning** (depends on nourished#1 adding a root test script per AC1).

## GitHub CI is now part of the merge decision (2026-10-06)

- **Merge gate:** before the local rebase/retest, `assertChecksGreen` (`webhook-server/ci_status.js`) reads the PR's `statusCheckRollup`. Failing checks (`CI_FAILED`) send the PR back with the check names; checks still running (`CI_PENDING`) refuse without sending it back; a check marked cancelled before any runner picked it up does not block (marvin#1117 fixed auto-rebuild, #1021 fixed classification so it passes through); a repo with no CI (`none`) is unaffected; a metadata hiccup does not block.
- **MR Review:** each PR shows "GitHub checks passed / failed / still running"; Approve is disabled for failing and pending.
- **Auto send-back:** the pipeline scan (`_requeue_conflicted_prs`) also sends back a PR whose checks genuinely FAILED, naming them. Cancelled / timed-out / still-running checks never trigger a rebuild (the runner's fault, not the code's). The 3-attempt cap still applies.

## Project onboarding (proposed, 2026-10-06)

Design for turning a repo into a fully wired project from one command: **docs/adr/0036-project-onboarding.md** (status: proposed, awaiting Gil's decisions D1-D4). Not the portfolio "add-project pipeline" (ADR 0034).

## GitHub request budget (2026-10-06)

One account, one hourly allowance of 5,000 GraphQL points, shared by the pipeline, the merge gate, and **the dashboard app on every machine** (the Mini and the MacBook each run their own). It ran out three times on 2026-10-05/06.
- **Cause:** local file triggers (pipeline stage logs, saved docs) cleared the GitHub data caches, so each write refetched all 12 registered projects, and the PR-list cache lived only 45s. About 5,000-10,000 points an hour.
- **Fix:** only GitHub-sourced triggers (`refetchesGithub`: change-watcher and webhook pings) clear the caches; board data and the open-PR list live 5 minutes; local changes re-derive columns from cached GitHub data. Measured afterwards over 4 minutes with both apps and the pipeline running: ~1,235/hour.
- **Visible:** Health check `github:budget` (yellow under 20%, red under 5%, red "exhausted" when the query itself is refused).
- **Gap:** each machine's app is installed separately (`dashboard/scripts/rebuild_and_install.sh`), and a merge only rebuilds the machine it ran on. The MacBook stayed on the old build until rebuilt by hand over ssh. Code reaches it through the 30-minute `code-sync-push`, so a change is not live on the other machine until synced AND reinstalled.

## A PR card says one thing (2026-10-06, from clarity #66)

- **Root cause:** after the merge gate rebases and pushes a PR, GitHub recomputes its mergeability and briefly answers UNKNOWN or a stale "not mergeable". The merge step read that as a real conflict, denied the PR and labelled its ticket `needs-reengagement`. Now a "not mergeable" refusal is checked against GitHub's own `mergeable` field (`mergeableNow`, waits out UNKNOWN): only CONFLICTING sends the PR back; otherwise it merges again, and if GitHub keeps refusing a PR it calls MERGEABLE the result is `MERGE_REFUSED` (approve again later), never a send-back.
- **Screen:** `src/lib/prState.js` (`describePrState`) ranks every condition and returns ONE headline, one explanation and only the buttons that make sense (sent back, conflict, checks failed, wrong base, waiting on an older PR, waiting on checks, error, ready). Unusable buttons are hidden, except when the PR is only waiting (then Approve shows disabled). Eight refusals left over from an earlier click are never shown on their own: `SENT_BACK`, `CI_PENDING`, `CI_FAILED`, `WRONG_BASE`, `NO_UI_EVIDENCE`, `IMAGES_UNPINNED`, `DECISIONS_PENDING`, `DECISIONS_UNSTRUCTURED`. `IMAGES_STALE` is deliberately shown as its own blocked state ("Images are older than the latest change") because the card cannot re-verify it without the gate's GitHub comparison; Approve stays enabled since the user can retry by re-pinning images in the PR body without pushing a new commit.
- **Way out of a wrong label:** "The rework is already in? Clear the sent-back label" (inline confirm) removes `needs-reengagement` from the PR's ticket (`clearSentBackLabel`), and refuses while the ticket is claimed (a rework is running).

## Parallel ticket dispatch (accepted, 2026-10-07; toggle moved to Workshop ▸ Now 2026-11-12)

Design for a dashboard toggle that lets several tickets run at once (per-task slot records instead of one shared busy flag, a scan that fills free slots, guard rails for disk/GitHub budget): **docs/adr/0052-parallel-ticket-dispatch-toggle.md** (status: accepted: across projects only, Mini 2 / MacBook 1, toggle now in Workshop ▸ Now, automatic guard rails). Today's real limit is one ticket per machine, baked in three places.

## A deadline covers launch work, not the whole backlog (2026-10-07)

Reviewing the ticket agents' first-pass proposals before they start acting on 2026-10-12 showed the clarity-captions hard deadline added +16 to EVERY ticket in the project, so nearly all 30 open ones would be labelled p0/p1, including post-launch work (Apple Watch, iPad, Mac, Android, two-way translation), and priority labels override dispatch order. Fix: a project's deadline can exclude buckets (`dueExcludes` in the shared catalog overrides; a ticket's bucket is its `[X]` title prefix). Gil's scope for the 2026-10-25 build: everything except bucket **V** (iPad, Mac, Watch, Android, two-way translation). `score_ticket` gives excluded buckets no deadline weight; dispatch and the prioritize agent use the same function. Still open: the triage agent's first live pass would post about 38 "missing a 'What to build' section" comments on old tickets (capped at 30 changes per hourly pass), and `refeed` overlaps the automatic conflict send-back.

## Per-command timeout + process-group kill (2026-10-07, from #190)

Every test command, setup step, and profile-driven verification tier now has an individual timeout (1200s default for verification, 1800s for setup; each tier can override via its profile), and timeouts actually kill the process group so children cannot survive. Previously: no per-command timeout in the pipeline at all (a test run could hang forever, found live as 5 hours on #148), and the merge gate's 40-minute outer timeout only abandoned the promise, leaving the subprocess running. Also adds a distinct timeout marker (not counted as a failure strike, like machine-env failures) so a timeout comment appears in the ticket thread for visibility.
- **Pipeline side:** `evidence_capture.capture_test_results()` uses `Popen + timeout + killpg` to spawn tests with a new process group; raises `TestTimedOut` on exceed, which both marvin's own `measure()` and project profiles' `Measurer` catch and propagate. `run_ticket.py` catches `TestTimedOut` and records it as a machine problem (release claim, post comment, no strike, no breaker entry), same way as `EnvMissing`.
- **Gate side (JS):** new `execWithGroupTimeout` helper wraps commands with `spawn(..., detached)` and `process.kill(-pid)`, rejecting with a message that says "did not finish within N min" (matching the existing `GATE_INFRA` regex in `failure.js` so no regex change needed). Wired into both the pytest/vitest runners (marvin's own gate) and passed through to `project_profile.py verify` (other projects' gates).

## Network-down detection (2026-12-07)

Network failures (offline machine, unreachable GitHub, Anthropic API down) used to look identical to test timeouts or model failures but with slow, cryptic "connection refused" stack traces. Now they're detected early and separately: `lib/network_reachability.py` has a bounded poll (`ready()`) that checks TLS-layer reachability to github.com and api.anthropic.com before any ticket work starts. If the network isn't ready within 60s, a preflight check returns `network_down: True` (like `env_missing`, `timed_out`, `model_unavailable`). Mid-build network failures are also caught and classified. `run_ticket.py` releases the claim with a backoff (retrying is pointless if the network is down), posts a `NETWORK_MARKER` comment for visibility, and the cross-ticket breaker counts it (so a network outage pauses dispatch only once, like `model_unavailable`). Helper tabs also check the network before starting (`helper_tab.network_ok()`), gated by `HELPER_TAB_SKIP_NETWORK_CHECK=1`.

## Hardening after the red-main incident (2026-10-07)

What went wrong: a figure test with a quote-style bug turned main red; nothing said so; the merge gate denied a good PR (#173) for it; three gate attempts hung with no result; and a PR could show "Merging…" forever. What now prevents a repeat:
- **Main is watched:** `lib/main_health.py` runs the whole Python suite on a clean checkout of origin/main whenever it moves (started in the background by each pipeline scan) and records it; Health check `main:green` is red, naming the failing tests, until it is fixed. It runs everything, including tests that read other repos.
- **A PR is not judged on another repo's data:** the gate runs pytest with `MARVIN_MERGE_GATE=1`, which leaves out tests that read the portfolio repo (`readable_guard.exclude_portfolio_tests`); they run in the main check instead.
- **The gate is bounded:** a gate that doesn't finish in 40 minutes is cut off and refused as `GATE_INFRA` ("did not finish in time"), never sent back; a merge stuck "Merging…" expires into an error after 45 minutes. Per-command timeouts now kill the actual subprocesses, not just abandon the promise (fixed #190).
- **If main is red anyway:** the gate compares the PR's failing tests with main and refuses `MAIN_RED` instead of denying the PR (earlier fix).
- **clarity-captions' gate clone** is now a dedicated clone outside iCloud (`clone_mode: pipeline`, `~/.agents-pipeline-clones/clarity-captions`); selftest from it: 230 tests, app build ok. Still open: ticket #192 moves the portfolio repo itself out of iCloud ~/Documents (the root of the launchd read hang).

## GitHub outages during a merge (2026-10-07)

A GitHub 5xx (`remote: Internal Server Error`, HTTP 500, 503) is classified `GITHUB_OUTAGE` (retryable, never sends a ticket back). The gate's rebase push is retried with backoff so a finished retest is not thrown away, and the PR card says "GitHub is having an outage" (`github-outage` in `prState.js`) with Approve still available. Found when clarity-captions "Implement clarity-captions#8" (Transcript scrollback and retention) failed its merge during a real incident.

## MARVIN context and launch kinds (in design, 2026-10-08; tickets #291, #274, #276)

- **MARVIN context**: the layers that make a Claude session *MARVIN* rather than plain Claude: **Rules**
  (the global CLAUDE.md and its routing table), **North stars** (`docs/north-stars.md`),
  **Memory**, **Lexicon**, **Skills**, the **Session report** (the session-start checklist output) and
  **Hooks** (telemetry and safety). Not the same as "the MARVIN repo" (`~/.agents`, the code) or "a MARVIN
  session" (one conversation).
- **Launch kind**: the category a model run belongs to (e.g. interactive session, ticket planner, ticket
  executor, background job, mobile Chat). Every launch kind **declares which layers of MARVIN context it
  gets**, in one place, and code delivers them, never the folder a run happens to start in and never a
  prompt claiming something unchecked. "MARVIN is used everywhere" means every launch kind has a
  deliberate set of layers.
- **The six launch kinds** (decided 2026-10-08): **Interactive** (Gil working with MARVIN, on any surface),
  **Ticket planner** (decides how to tackle a ticket),
  **Ticket executor** (changes code in a worktree), **Background analyst** (thinks about MARVIN itself and
  proposes work: digests, reviews, auto-fix, ticket promotion), **Utility call** (one small text job:
  notification text, handoff writing) and **Judge** (checks another run's output, e.g. the safety
  monitor). A **subagent** belongs to its parent's launch kind.
- **Judge is kept apart on purpose**: a checker must not share the context of what it checks, so it isn't
  biased toward agreeing with MARVIN ("grounded, not agreeable").
- **Not every task is a launch**: deterministic code (the four ticket agents: triage, prioritize, stale
  claims, refeed) is MARVIN involvement with no model at all, and is preferred when it does the job.
- **New work declares its kind**: anything new that calls a model must say which launch kind it is (or
  propose a new kind); there is no undeclared way to start a model run.
- **Surface**: where Gil talks to an Interactive session: the terminal, the **MARVIN button** on the
  desktop dashboard (opens a pre-configured MARVIN session in WezTerm, #228), or the phone's **MARVIN tab**
  (the Thread). A surface changes presentation only (phone-friendly replies, links into the app), never
  which layers of MARVIN context the session gets. So the phone is not a lesser MARVIN. "Mobile Chat" is a
  surface, not a launch kind.
- **Interactive is the top level**: the most adaptive launch kind, the one that can bring in the others.

- **Delegate, never switch** (decided 2026-10-08): Interactive brings in another launch kind by *starting
  a run of that kind* ("judge this", "dispatch #276", "run the digest now"). The new run gets exactly its
  kind's declared layers and its result comes back. A session never changes its own kind mid-conversation:
  context can't be un-seen, so a Judge must start clean.
- **Layers per launch kind** (decided 2026-10-08):
  - **Interactive**: everything (Rules, North stars, full Memory, Lexicon, Skills, Session report, all Hooks).
  - **Ticket planner**: Rules + the project's notes, North stars, **full Memory** (it decides how a ticket
    is tackled, and a missed rule sends the whole ticket the wrong way), Lexicon, Skills, all Hooks. No
    Session report.
  - **Ticket executor**: Rules + project notes, North stars only *through the plan's north-star fit*, the
    work-rules slice, Lexicon (tickets are written in its terms), Skills, all Hooks. No Session report.
  - **Background analyst**: everything except the Session report: full Memory, because its job is
    reasoning about MARVIN as a whole.
  - **Utility call**: only the output rules (e.g. never a bare ticket number) and telemetry Hooks.
  - **Judge**: only its rubric and the evidence, plus telemetry Hooks. Not even the global Rules, so it isn't
    biased toward MARVIN's own conventions.
- **Hooks declare their launch kinds** (decided 2026-10-08): safety and telemetry hooks (the merge guard,
  skill activity) run for every kind; session upkeep (sync, the session report, self-review, handoff prompts,
  auto-route) runs only for Interactive. "All Hooks" in a kind's layers means every hook declared for it. A
  session with no launch-kind marker is Interactive: a person started it by hand.
- **One memory**: every session, wherever it starts, reads and writes the main MARVIN memory.
- **Full Memory** means the memory index plus reading notes on demand, not every note's full text: the
  session sees that every rule exists and opens the ones that matter.
- **Work-rules slice**: the Memory rules that change how work gets done (robust over quick, never a bare
  ticket number, test-first, composability, investigate before fixing). Only the Ticket executor uses it.
  It is **derived, not hand-picked**: notes carry a `work-rule` tag, and a probe fails if a tagged rule
  doesn't reach the executor.
- **Scaffolding** (Gil, 2026-10-08): the connecting layer that makes MARVIN's parts work as one system.
  The common failure found that day was parts that were built but not connected, with connections
  assumed rather than checked. Two pieces are the center of the design:
  - **MARVIN launcher**: the *only* way to start a model run. The caller names its launch kind; the
    launcher assembles that kind's layers, sets the folder and permissions, checks them before spending
    tokens, and records the run for Metrics and Health. Anything new goes through it.
  - **Output contract**: every producer (analyst, health check, digest, job) declares where its output
    goes and who acts on it. Output nobody consumes in time becomes a Health finding, not a silent pile.
- **North stars** live in `docs/north-stars.md` (moved there 2026-10-08 from the roadmap): three north stars
  (minimise tokens / maximise capability and quality; MARVIN becomes the OS of Gil's own phone; MARVIN raises the human experience), the
  guiding principles (compounding leverage, research efficiency, composability, **verified, not
  assumed**) and the design philosophy (Watts check, Colton check, elegant sufficiency). It is the single
  source every launch kind with the North-stars layer receives. **Third north star** (added 2026-10-08):
  MARVIN raises the human experience. It's a partner that makes its user (and, in the hope, anyone who uses it)
  more capable, present and balanced, never more passive. It is the *why*, next to the *how* (minimise
  tokens) and the *where* (phone OS).
- **North-star fit**: a short section on a ticket or plan saying what it reuses before adding anything
  new, why it's the simplest sufficient approach, where it saves (or spends) tokens, and what it does for
  the phone-OS direction. Written when a ticket is **created** and again by the Ticket planner.
- **Foundation** (ticket label): scaffolding other work will build on, even before anything is formally
  "blocked by" it. Choosing stays deterministic: the ticket score weighs `foundation` strongly next to
  "unblocks N", with the reason shown on the card, and no model runs in the dispatch loop. Hard deadlines
  (ADR 0047) keep their strong weight.
- **Fit checks** (review time, decided 2026-10-08): every PR shows its north-star fit next to deterministic
  facts code can measure (new files added, lines added vs. removed, tests added, tokens the ticket cost),
  each marked ✅ or ⚠️ against the claim. A **Judge** run (clean, no MARVIN context) reads the plan's fit and
  the diff **only when a fit check flags something**.
- **Purpose metric**: when a ticket's purpose is measurable (faster, fewer tokens, fewer failures), the
  ticket states the metric, its baseline, the target and how it's measured. "Done" then means the purpose
  was reached, not just that the code merged.
- **Outcome check**: the measurement of a purpose metric. It runs **at PR time** when the effect shows in
  the worktree (test speed, bench tokens), or **after merge, on a schedule** when it only shows in live use
  (e.g. #277: refusals over a week). A missed target is flagged, never silently passed.
- **Every fix gets an outcome check** (Gil, 2026-10-26): a `bug` ticket carries a purpose metric or, when nothing
  numeric fits, a **recurrence check**: a named probe (registered code in `lib/purpose_metrics.py` `PROBES`, never
  ticket text) that counts the fixed symptom in a log that already exists, and passes when it hasn't come back. A
  symptom that came back is a missed purpose. The PR's fit check warns when a fix has neither (a warning, not yet a
  block). This replaced one-off "did the fix hold" scripts such as `verify_digest_fix.py`.
- **Solved stays solved** (Gil, 2026-10-26; `lib/incident_ladder.py`): a fixed incident's ticket carries an
  **incident record**: its Recurrence check, `## Root causes`, `## Fixed by`, `## Watch` and `## First aid`, plus the
  `watch` label. A watched incident is re-measured **every day** after its check date (over the time since its last
  recorded state), and when its probe trips it climbs the **incident ladder**, each rung only if the one before didn't
  clear it: **first aid** (registered steps in `purpose_metrics.FIRST_AID`, never ticket text; idempotent, delete
  nothing not proven redundant), **reopen with evidence** (`regression` label, the probe value, scrubbed log lines,
  which first aid ran), **diagnose and fix** (the ticket queued for the pipeline with a brief that requires a
  regression test failing on the current code first; at most one per incident per day) and, last, **you** (one
  notification saying what's waiting). The ticket's trusted comments are the record: only a change of state is posted,
  so a second Mac or run posts nothing. Gil hears by a brief line and a phone notification when MARVIN fixed a
  regression itself and when it couldn't. Measures: `regression-recurrences-30d`, `regression-self-fix-rate`,
  `regression-hours-to-fixed-30d` (from the ladder's log until marvin.db, #621, lands). **Fixed without Gil** counts
  any fix MARVIN made (Gil, 2026-10-27): first aid, its own code clearing the symptom, or a rung-3 pipeline PR merged
  since the recurrence, whether it merged itself or with Gil's Approve. The fit check suggests (⚠️,
  not a block) `## Watch` and `## First aid` on a `bug` ticket with a Recurrence check.
- **Rung-3 auto-merge** (ADR 0064 amendment, 2026-10-26): a rung-3 fix PR for a known incident's regression may
  merge itself even in core areas (not the merge gate or auto-merge itself), with a failing-first regression test,
  the mutation check, a green main and passing checks, one per incident per day, and an automatic revert if the probe
  still trips after merge. Shadow mode first (`lib/auto_merge_regression.py`); on only when Gil says yes.
- **Missed purpose** (decided 2026-10-08): when an outcome check misses its target, MARVIN always writes a
  **diagnosis** (a Background analyst run, full Memory) as a ticket comment: what it was meant to do, what
  happened (numbers), why it fell short (evidence) and the options (iterate with a drafted follow-up,
  accept, adjust the target, revert), each with its cost and the north star it serves. **Gil decides**
  anything hard to reverse or where the diagnosis is unsure. MARVIN proceeds alone only on the obvious,
  reversible next step, and says so on the ticket.
- **MARVIN button is the primary surface** (decided 2026-10-08): the normal way Gil starts a session (right
  machine, environment, folder and worktree). A **bare `claude`** anywhere is still full Interactive MARVIN,
  as a safety net for when the button isn't available (dashboard down, SSH, cloud, a new machine).
- **Launch-kind marker**: the launcher marks each run it starts with its launch kind. MARVIN's hooks run at
  user level everywhere and read the marker: **no marker means Interactive** (full layers); a marker
  means that kind's declared layers. Automated runs can only get *less* than Interactive, and only by
  declaring so.
- **Output contracts for today's analysts** (decided 2026-10-08): the backlog (suggestions, quarantine,
  improvement queue) gets one MARVIN triage pass: promote to a ticket, merge into one, or archive with a
  reason (moved, never deleted). Architecture review, audit and self-improve review feed **ticket
  promotion** (to be wired). Research digest attaches findings to the tickets or north stars they relate
  to. Auto-fix's output is its commits. The safety monitor's flags show on Health with their age. Any
  analyst whose output goes unconsumed for 30 days shows red on Health as a **cut candidate** (Gil decides).
- **Morning brief**: the daily digest's real purpose (Gil, 2026-10-08). It is for *Gil*, not a report about
  MARVIN: the research digest folds into it, and it's part of a wake-up routine that gets Gil into his day.
  Its consumer is Gil, delivered at the start of his day through MARVIN's single proactive-delivery path
  (ADR 0046: quiet hours end at sunrise).

## Seal Speak beta report ingest (built 2026-10-13, #407)

Design lives in clarity-captions (ADR 0023 sending, ADR 0024 receiving, `docs/beta/metrics-schema.md`).

- **Beta report**: a `seal-feedback-<build>-<date>.json` a TestFlight tester texts to Gil from Seal Speak. It holds
  measurements, a 1–10 rating and an optional note, never what anyone said.
- **`lib/seal_beta_ingest.py`**, launchd `com.marvin.seal-beta-ingest` (every 10 min, **Mac Mini only**). It reads only
  `seal-feedback-*.json` under `~/Library/Messages/Attachments`, dedupes by conversation `id`, and appends to the
  **private store** `~/.claude/seal-beta/` (`reports.jsonl`, `summary.json`, `status.json`). The store is mode 0700,
  ignored by the `~/.claude` sync, and never goes to a repo.
- **Grouped by device**: the summary is by device model (plain name, e.g. iPhone18,1 → "iPhone 17 Pro"; unknown ids
  shown raw), then by build, plus a by-build view.
- **Rating states**: *rated*, *skipped* (tester tapped Skip) and *unrated* (sent before the card showed); only rated
  ones move the median.
- **Low-sample**: under 30 lag samples or under 1 minute. These conversations are counted, but kept out of the
  lag/battery/rewrite/relabel medians.
- **Health** `seal:beta-ingest` (only where the plist is installed): red when Messages can't be read. Full Disk Access
  for the venv's real `python3.11` is reset by every Homebrew Python upgrade, so this fails loudly, never as "0
  reports".
- Next: #408 dashboard view (needs-info), #409 numbers-only public tickets, #410 TestFlight feed.

## Errors are never silent (built 2026-10-14, #422)

- **Error log**: one per Mac, `~/.claude/logs/errors.jsonl` (`lib/error_log.py` owns the format and reads it; the
  dashboard writes the same lines via `electron/main/error_log.js`). Bounded: 2,000 lines / 30 days. Plain causes are
  worked out when reading (`classify`), so writers only pass the raw text.
- **Writers**:
  - every dashboard IPC handler (`timing.js`) and the webhook's Approve/Deny failures
  - code-sync's failed pulls and pushes (anything `_log` writes as REFUSING / CONFLICT / commit failed / push failed)
  - failed `job_events` runs and hook errors
  - `rebuild_and_install.sh` (an ERR trap)
- **Health**: one "Recent errors" check per Mac (red while an error repeats within the hour) and a Recent errors list
  from both Macs. An unreachable Mac reads "can't read", never "no errors".
- **Sync stuck** is tracked per action (pull/push), and each Mac's entries are trusted only from its own sync-log copy.
- **Self-heal**: a `.git/index.lock` older than 10 minutes that no process holds is removed before pull/push, and
  logged as a fix (2026-10-13: a stale lock failed every Mini pull for 26 hours, silently).
- **MR Review** never shows an unread list as "0": "Couldn't reach GitHub for N projects (cause)" and "Open (?)".

## Endpoints and the brief (grilling 2026-10-15, in progress)

Shaping the morning brief so it can be spoken with and shown on any device Gil names (the Jarvis goal, part of the
MARVIN-as-OS north star).

- **Endpoint**: anything MARVIN can put content on or take input from: iPhone, Mac, the dashboard, a MARVIN Surface,
  a mirror, a speaker (e.g. a Sonos in the kitchen). Not the same as a **device** in the compute sense (a machine in
  `marvin-network.json` that runs work): a Mac is both, a mirror or a speaker is only an endpoint.
- **Abilities**: what an endpoint can do, from four: **show**, **touch**, **listen**, **speak**. MARVIN picks the
  endpoint by the abilities a request needs ("read me the brief in the kitchen" needs *speak*; "put the articles on the
  mirror" needs *show*). A new endpoint is a new entry with its abilities, not a new kind of thing.
- **MARVIN Surface**: Gil's planned touch display with a holographic look. It is a Surface in the existing sense
  (somewhere Gil interacts with MARVIN), with at least *show* and *touch*. A future **physical build**, after MARVIN
  gets good at CAD and engineering software; the design only has to leave room for it.
  Research pass 2026-10-21: `docs/research/marvin-surface-display-2026-10-21.md` (Gil's concept: transparent LCD
  in front of an edge-lit acrylic light guide on a gently curved sheet held by end legs; build ladder V1–V3).
- **Mirror**: a show-only endpoint (a screen behind two-way glass). Also a future physical build.
- **Content**: anything MARVIN can put on an endpoint when asked ("show or say X on Y"): the brief, one article, a
  ticket, a chart, the build status. The ability is general; the **brief is its first content**, and solid content
  comes before more endpoints (Gil, 2026-10-15).
- **Brief** (the morning brief, sharpened): modelled on the **President's Daily Brief**: a short, curated intelligence
  briefing for one reader, drawn from many feeds, each item with what happened, why it matters to Gil, and the source
  to open in full.
- **Feed**: a source the brief draws from (today: the research colony and the daily digest). Candidates Gil named:
  World Monitor (`koala73/worldmonitor`, open-source OSINT dashboard), a "God's Eye" repo and a "Pegasus" world-infosec
  repo (both still to be identified by Gil).
- **Brief sections** (decided 2026-10-15): **World & security** (world events plus infosec research: breaches,
  vulnerabilities, threat research), **Research** (AI and tech papers, repos and tools tied to Gil's projects),
  **Your day** (calendar, deadlines, weather) and **Your projects** (only what needs Gil: PRs, decisions, anything
  broken).
- **ADHD-first** (Gil's design constraint for the brief): short and manageable beats complete, and when spoken it is a
  conversation, not a read-out.
- **Five-item cap** (decided 2026-10-15): the brief holds **at most five items across all sections**, one sentence
  each, ranked by how much each matters to Gil today. A quiet day has fewer and nothing pads it. Everything else is
  **one ask away** ("what else?", "more on 3", "put 1 on the mirror"). Spoken, MARVIN gives the top three and waits.
- **Ranking** (decided 2026-10-15): day one, items rank by fit with Gil's projects, deadlines and north stars. After
  that MARVIN also **learns from what Gil does**: asking for more, opening an item or putting it on an endpoint
  counts up; skipping counts down a little; "less of this" counts down strongly. No interest form to maintain.
- **Held back** (decided 2026-10-15): the safety check judges **each brief item on its own**. A doubtful item is left
  out, the next-ranked item takes its slot, and the brief still arrives on time. Held-back items wait in a short list
  Gil can ask about ("what did you hold back?"), and his answers teach the checker. One doubtful item never holds the
  whole brief (the old whole-digest quarantine kept research out of every brief from 2026-10-08 on).
- **Delivery channels are experiments** (decided 2026-10-15): the brief goes out by **phone notification** (tapping
  opens it in the MARVIN app), at **session start on whichever Mac Gil starts on**, and by **email**, and MARVIN keeps
  trying new ways. Which channels Gil actually opens is measured the same way as item ranking, so channels nobody uses
  get dropped. This is a start to something meant to grow much bigger.
- **Brief owner** (decided 2026-10-15, revised 2026-10-22): the **Mac Mini** is now primary for all three outputs: daily digest (08:30 Mini, fallback 09:30 MacBook), research colony (09:00 Mini, fallback 10:00 MacBook), morning brief (09:15 Mini, fallback 10:15 MacBook). The fallback gate checks local clock and the primary's actual output file (read live over SSH); a secondary machine builds only if the primary hasn't by one hour after its usual time. This removes the duplicate work (ADR 0067). Retiring the cross-machine-merge LLM digest call is the open `retire-cross-machine-merge` Decision below; `cross_machine_merge.py`'s merge step is currently wired but runs zero LLM calls on a normal day (primary produces, fallback never builds).
- **Item layers** (decided 2026-10-15): every brief item carries three layers, all prepared when the brief is built:
  (1) **the line** (one sentence, what the brief shows or says), (2) **the summary** (what happened, why it matters to
  Gil, what he could do), (3) **the source** (the original article or paper, plus links to related tickets and
  projects). "More on 3" answers from layer 2 instantly; "put 3 on the Surface" shows layer 3.
- **Open in this design** (as of 2026-10-15): the voice conversation style (waits on the Voice surface); identifying
  the God's Eye and Pegasus feeds; how endpoints register and receive content (after the content is solid).

## Third node: mac-mini-2012 (in design, 2026-10-16)

- **mac-mini-2012**: the 2012 Mac Mini running Kali Linux, MARVIN's third known device and its first non-macOS
  one. Reached over Tailscale as `mac-mini-2012`, user `marvin`.
- **Three roles, all on this one box** (decided 2026-10-16): (a) **security/network-tools host**: Kali tools,
  Whonix, network/security work MARVIN hands it. (b1) **quarantine sandbox**: untrusted outside code (saved repos,
  unknown MCP servers, scripts) runs here and never on the Macs. (b2) **MARVIN test environment**: MARVIN's own
  changes get tested here, and it is where MARVIN gets its numbers. This keeps the original vision. The worktree
  pipeline on the Macs is how changes start, and this box adapts to it rather than replacing it.
- **Clean test context**: because (a)/(b1) run untrusted things and (b2) judges MARVIN's own code, (b2) runs kept
  apart from them on the box. How they're kept apart is still open.
- **Snapshot rollback**: the box's own undo. btrfs snapshots of the root filesystem, taken before every package
  change and on demand. They protect the box itself and are not a substitute for a VM or for code review.
- **The numbers** (decided 2026-10-16): what (b2) produces. (1) **marvin-bench A/B results** (does skill, prompt or
  profile X beat Y) and (2) **MARVIN test results** per ticket/PR (pass/fail, flaky tests, suite time). Later:
  (4) **security tool results** (scan findings). Speed numbers for model calls are not in scope here: models run
  elsewhere, so this box measures quality, not model speed.
- **Disposable VM** (decided 2026-10-16): how test runs are kept apart. Each (b1) or (b2) run gets a throwaway copy
  of a frozen **golden image**, runs, records its results, and is deleted. Two golden images: **marvin-test** (clean
  MARVIN, never touches untrusted code) and **quarantine** (bare Debian for untrusted code: no MARVIN, no sudo, its own
  SSH key, never handed a secret). The host OS itself is the
  trusted control layer, and untrusted code never runs on it directly. Roughly 2 test VMs at once with Whonix up.
  The quarantine VM's network is decided later. Until then it is **isolated**: no route out, and the only thing it can
  reach on the box is DHCP/DNS.
- **Work tags** (decided 2026-10-16): how dispatch knows which work a device may take. Each registry entry lists
  the tags it **accepts**: the Macs take `general` and `macos`, and mac-mini-2012 takes `security`, `quarantine`,
  `test` and `bench`. A job may name the tag it **needs**, and untagged work counts as `general`, so every job that
  exists today keeps running only on the Macs. If no device that accepts the tag is online, the job fails loudly
  and never falls back to a Mac, so untrusted code can't land on a Mac because the Kali box was down.
  **Exception (ADR 0069 amendment, 2026-10-30, #930):** `test` and `bench` work that times out on the box, loses
  the link mid-run, or finds no box available reruns once on the less busy Mac (a **fallback**, logged, at most 2 at
  once). `security` and `quarantine` never fall back.
- **Linux device identity** (settled from code 2026-10-16): same registry fields as the Macs, read from the
  firmware tables instead of macOS's `ioreg`, plus `os: linux`.
- **Pull-only node** (decided 2026-10-16, ADR 0069): mac-mini-2012 receives code sync and never sends it. Its
  only way to change MARVIN's code is a **gated branch**: a PR pushed from a disposable marvin-test VM with a
  credential handed in for that run, which then earns trust under ADR 0064's ramp. `main` is PR-only for everyone
  except the Macs' code sync. The box's only scheduled job is the **mirror** (pull-only code sync,
  every 10 minutes). Its health is checked from the Macs, which already reach every registered device; Mac-only checks
  skip it. Everything else arrives as dispatched work. Pull-only is tracked as an explicit `pull_only` registry property
  (not derived from accepted work tags), so a future contributor can't recouple the two concepts.
- **Bot PRs** (built 2026-10-16, ramp 2026-10-30, #952): PRs by MARVIN-bot-gil wait for Gil until the bot's own
  **author ramp** opens: 5 clean approvals in a row (`ramp_authors` in config/auto_merge.json, `trust_ramp.record_author`).
  A deny, revert or break resets it to 0; the project's ramp must also be open. Trust is by author only: the `from-box`
  label (#951) is information and changes no verdict.
- **Open in this design** (as of 2026-10-16): the box's GitHub identity; sudo scope; Claude Code sign-in on Linux.

## One "needs a person" state, bot comments don't reset strikes, one plan per run (2026-10-22, #605)

On 2026-10-22 #81, #218, #455, #459 and #563 were each planned 6-13 times (about $95 API-equivalent) with nothing landing.
- **Needs a person:** `ready-for-human` or `needs-info` (`ticket_policy.NEEDS_PERSON_LABELS`, `needs_person()`), whatever else the ticket still carries. The dispatcher, the auto send-back (no label, no comment, no paid repair) and refeed all skip it. Refeed at its cap adds `ready-for-human` and takes `ready-for-agent` and every claim off (it used to leave `ready-for-agent`, so #218 ran every ~15 min); a sent-back flag on a ticket already with a person is dropped quietly, so "It needs a person" is posted once. A person sends it back by swapping the label to `ready-for-agent`. Cost: an O(labels) set check per ticket on lists each scan already holds; no new calls.
- **Failure streak:** `run_ticket._trailing_streaks` skips every MARVIN comment (`ticket_policy.automated_comment`: the ticket agents' prefix, triage's disclaimer, the send-back and repair lines) as it already skipped model-unavailable ones. A person's comment, a passing run (`Verification passed`) or a hand-off to a person (a park or a loop guard, marked `<!-- marvin:handed-to-person -->` from now on; old texts still recognised) ends it. #81 failed 5 times before parking because the conflict lines reset it. Cost: O(comments x body length) over the one thread fetch the run already makes.
- **One plan per run:** in `_default_executor`, rounds 2-3 of one `execute_ticket` reuse round 1's design doc and task list (on disk in the worktree) and the executor gets the verdict, the metrics that did not improve and the must-fix findings; only a missing or empty task list plans again. Round 1 always plans, so a design doc merged into main is never taken for this run's. Saves up to two flagship planning calls (~$1.20 each) per failed run.

## Engine, instance, the default build and add-ons (ADR 0071, ADR 0072, decided 2026-10-25)

### Language

- **Engine**: the public MARVIN code anyone can download (`G-Eskayo/marvin`). It holds no person's or machine's
  names, data or state.
- **Instance**: one owner's private state for an engine: their plans, screenshots, tickets repo, accounts and
  feature choices. One engine, many instances.
- **Default build**: what a stranger gets from a fresh download of the engine with no help from Gil or MARVIN:
  the engine plus a new, empty instance, reaching a working MARVIN (dashboard, the MARVIN button, their own
  private repo, accounts connected). "Done" means a clean-install test passes in a fresh virtual machine.
- **Add-on**: a feature that is off in the default build until the owner turns it on, and then adds its own tab
  and setup walkthrough. Shows a "not set up" state when off. Two kinds (ADR 0072):
  - **Free add-on**: ships inside the public engine (for example paper-dive, Seal ingest).
  - **Paid add-on**: lives in its own private repo, never in the engine. Buying it gives the owner access, and the
    installer pulls it into their MARVIN (for example the portfolio). Some are one-time purchases, some are
    subscriptions.
- **Marketplace** (later): other people publish their own add-ons for MARVIN, free or paid. Not built.
_Avoid_: "plugin", "extension", "skill" for an add-on. A skill is one capability inside MARVIN; an add-on is what an
owner turns on or buys, and may hold several skills.

## The work loop as one system (ADR 0080, accepted 2026-10-28, marvin#737)

- **Work loop**: the path from an idea to shipped work: ticket, mock-up, the owner's answer, build, review, merge,
  ship. Every surface (pipeline, dashboard, Mobile, chats on either Mac) is a road into the same loop.
- **Invariant**: a rule about the loop that must always hold, numbered I1–I6 in ADR 0080 (current evidence, askable
  questions, answers acted on, a next step always, nothing stuck silently, one truth).
- **Choke point**: the one place every road to a state passes through, and the only place an invariant is
  implemented. Other code calls it and never repeats it. `bin/gh` is the choke point for writes to GitHub.
- **Next owner / next action**: who moves an open ticket or PR on (MARVIN or the owner) and what they do next.
  Derived from state by `next_step()`, never stored.
- **Loop test**: the end-to-end test that walks a fake ticket through the whole loop in a sandbox. "The loop works"
  means it passes.
- **Root fix**: a fix for a recurring problem that makes it an invariant at its choke point. A memory note or a prompt
  line is advice and doesn't count for a second occurrence.
_Avoid_: calling a fix to one surface (the dashboard, a session prompt) "fixed" when the same state can be reached
another way.

## Merges under memory pressure (built 2026-10-30, marvin#940)

- **Test slot**: a machine's one place to run tests (`lib/test_slot.py`). The merge gate, the after-merge full suite
  (main-health) and helpers' whole-suite or parallel runs take it one at a time; one test file never waits. Workers
  are sized to free memory, not cores.
- **Merges first**: a merge is marked on the machine from the Approve to its end. While one is marked or queued for
  memory, other test runs wait for it and new helpers are queued (memory guard); nothing running is stopped.
- **Waiting for memory**: an approval the merge Mac refused for memory and queued. It is kept (approval ledger outcome
  `waiting-memory`), runs there by itself when pressure drops, and its card says "Approved: waiting for memory on the
  Mac mini". Not a failure.
- **Backup merge machine**: a later machine in the merge list (the MacBook; the Linux box for MARVIN PRs, #945) that
  takes a merge when the Mini can't for memory, only if it says it is fit (awake, on power, at home, idle:
  `GET /merge-ready`) and only after the Mini dropped its queued copy (`POST /merge-forget`). The card names the Mac
  that merged and flags tests run on another OS.
_Avoid_: "failed" for an approval that waits for memory; "idle" meaning the owner is away (here it means the machine
runs no merge or test of its own and its memory is normal).

## Schema migrations (in design, built 2026-12-08)

One-time setup and schema changes are discovered, executed, and tracked via `lib/migration_runner.py`.

- **Discovery**: migrations live in `lib/migrations/0NNN_*.py`, loaded by filename order (not a package import).
  Each exports `ID`, `OS` (None or a set like `{"macos"}`), `SAFE` (bool), and an `execute(conn)` function.
- **Ledger**: each migration's status (applied, skipped, failed, pending) is recorded in the `migrations_applied` table
  of `~/.agents/var/marvin.db`. IDs are unique; executing a migration writes its result only once.
- **Execution**: `migration_runner run` applies all SAFE=True migrations; `run --allow <id>` queues SAFE=False ones for
  approval. A single `fcntl.flock` ensures one runner at a time. Stops on first failure, never continues. OS constraints
  are respected: a migration with `OS = {"macos"}` is recorded as 'skipped' on Linux, never attempted. Instance.json not
  existing is recorded as 'skipped', not 'failed'.
- **Integration**: runs automatically after every pull/mirror on the engine repo via `code_sync.py`, detached (a stalled
  migration never blocks sync). CLI: `migration_runner.py status` for Health, `migration_runner.py status --json` for
  machine-to-machine probes. Currently tracks: gh-gate install, history store schema setup, ticket stage name migration,
  and legacy add-on grant application.

## Cold store (built 2026-11-03, marvin#1081)

- **Cold store**: big folders nobody is using, kept on the **cold host** (`config/cold_store.json`, today
  mac-mini-2012) instead of a Mac. This is placement by role (storage plan section 5), not striping. `lib/cold_store.py`,
  `bin/marvin-cold`.
- **Parked**: a folder whose bytes live in the cold store. Its old path holds a **marker** instead (`PARKED.txt` for
  people, `.marvin-cold.json` for code). The parking Mac keeps the trusted manifest (`var/cold-store/<name>.json`).
  Bytes coming back from the 2012, which runs untrusted code, are checked against that manifest. Secret and state
  folders are never parked.
- **Ensure**: what a caller runs before it reads a folder that may be parked (`marvin-cold ensure PATH [--part SUB]`).
  When the data is here it returns at once with no network. When the folder is parked it fetches the data back
  (locked, space-checked, verified) and returns. A path inside a parked folder fetches only that part. This is the
  trigger: nothing polls.

- **Cold drive** (marvin#1437, storage plan step 3): MARVIN-Cold, the 6 TB USB drive on the Mini, the second
  target beside the cold host. `cold_store.Drive` packs an item as **one tar.zst** (zstd -3), reads it back and
  checks every file's sha256, and only then deletes the original (**copy → verify → delete**). Only the venv Python
  touches the drive (macOS refuses /bin/sh there). `marvin-cold drive move-worktrees | scrub | reconcile | restore`.
- **Cold offload** (marvin#1789, `marvin-cold drive offload [--dry-run]`, `lib/cold_offload.py`, also in the daily
  sweep): the disk users the worktree mover doesn't reach. **Hand-made worktrees** (an interactive session's
  `git worktree add` one level under ~/Developer) go through the same mover with the "done" rule and are removed
  even with no build output; a dirty one is kept, never backed up. Idle git-ignored **build output** (`.build`,
  `DerivedData`, `node_modules`) there is deleted (disposable). Idle shut-down **simulators** are erased only when the
  disk is short (costly). Results: `~/.claude/logs/offload-status.json`, the ledger's `offloaded_kb`, the Health card
  "Finished worktrees moved to the cold drive".
- **Location catalog**: one record per stored item saying where its real copy is (`lib/locations.py`): SQLite at
  `~/.claude/storage/locations.<device>.sqlite`, with the drive's own copy at `<drive>/.marvin/locations.sqlite`, so a
  lost catalog is rebuilt from the drive.
- **Leftovers**: what git ignores in a worktree (build output, node_modules, caches, downloaded models). It's the only
  part of a worktree that goes to the drive: code comes back from GitHub, and uncommitted edits never leave the SSD.
- **Build-cache temp roots** (marvin#1437, storage plan step 3): disposable temporary directories for pytest and builds
  (`pytest_basetemp`, `build_tmpdir`), created and managed via `lib/build_cache_root.temp_root()`. Each has
  `kind="temp"` and `replacement_cost="disposable"`. Recorded in the location catalog with `size_raw=None` (size filled
  in later by the cleanup sweep). When the cold drive is healthy ("green" or "yellow"), temp roots live there; when
  unreachable or unhealthy ("red"), fall back to local SSD. Temp roots are wrapped in unique session names on each use
  and cleaned up unconditionally on exit, so the build-cache directory itself may accumulate them until the next sweep.
- **Dev clones** (new, cleanup-sweep integration): idle developer clones in `~/Developer` can be moved to the cold drive
  via `move_dev_clones_to_cold()` in the daily cleanup sweep. A clone is marked for move if it has: no linked
  worktrees, no uncommitted/untracked work, no unpushed commits, and hasn't been accessed in 30+ days. Each moved clone
  gets `kind="clone"` and `replacement_cost="disposable"` in the location catalog. When a project profile needs a moved
  clone, `resolve_clone(..., ensure=True)` calls `Drive.ensure()` to restore it. The moved clone's marker is a
  `.marvin-cold.json` file at the original path, containing the item's id and drive location for restoration on demand.
- **Configured caches** (new): system caches (npm, pip, Homebrew, etc.) can be configured in `config/cold_store.json`
  under a `"caches"` key (list of `{"name", "path", "source_of_truth"}`). The cleanup sweep calls `move_caches_to_cold()`
  to pack configured caches as `kind="cache"` items, with `replacement_cost="costly"` (they may be large and slow to
  rebuild). Like dev clones, caches get a marker file and can be restored on-demand via `Drive.ensure()`. Caches not in
  use and not currently being rebuilt are eligible for cold storage.

## Stamped copies (marvin#1223, decided with Gil 2026-11-09)

- **Stamp**: the flat envelope every per-Mac file carries on its own JSON object, copied from the github feed:
  `host` (registry id), `hardware_uuid` (survives a rename), `generated_at`, `alive_at` (the producer saying "still
  current"), `tolerance_s`. Flat, so a reader that predates it keeps working on the other Mac mid-rollout. On
  `health-status.json`, `ticket-agent-proposals.json`, `dispatch-state.json` and `boards/registry.json`.
- **Copy**: what `lib/stamped.py` / `dashboard/electron/main/stamped.js` return: the value plus host, age (this Mac's
  clock, from the newer of generated_at/alive_at, never negative) and **stale** (age past `tolerance_s`; exactly at it
  is not). No stamp is **legacy** (dated by its own generated_at or mtime); no file is **missing**. Every reader goes
  through the helper; a grep test fails on a raw read.
- **Producer**: the Mac that made a copy. A non-producing Mac shows the producer's live copy, labelled "<Mac>, as of
  N min ago" (Gil's decision); a stale copy is never shown as current. The board registry is derived on read: a repo
  whose profile is `archived` is left out by `list_boards()`, so a Mac that doesn't scan agrees with the one that does.
- **GitHub feed copy** (marvin#1466): `github-feed.json` is also served over `GET /copy/github-feed` (copy_route.js).
  A full Mac that isn't the producer (the laptop) reads its open PRs and boards from it (`createRemoteFeedSource`,
  `github_reads.js`): no PR or board list call of its own while the feed is fresh (5 min), one direct `gh` read per repo
  when it is stale or the Mini unreachable, said as such on screen. Memory and the feed are compared by time, newer
  wins, so a `fresh` read after a merge or a local write is never undone by an older feed copy. Writes are unchanged.
  The primary host's own Electron dashboard also reads `github-feed.json` locally (the same file its webhook-server
  writes, marvin#1463) before falling back to a direct `gh` read (5 min stale threshold). The pull-only box still reads
  its local copy (10 min stale threshold).
- **Shared GitHub state, Python readers** (marvin#1499): `ticket_queue.py` and `rework_status.py` read open issues,
  open PRs, and merged PRs from the same `github-feed.json` (`lib/shared_github_state.py`), not GitHub. The feed carries
  three feed kinds: `"open issues"`, `"open PRs"`, and `"merged PRs"`. A standby whose copy is stale fetches the
  producer's file over ssh once (`brief_fallback.read_remote`; the HTTP copy route caps at 2 MiB) and keeps it as a
  mirror. When nothing fresh answers (producer offline, repo not in the feed), one direct read per (repo, list) under a
  flock, logged to `~/.claude/logs/shared-state-reads.jsonl` and written back for 3 min (merged PRs 10 min); a failure
  is written back for 60 s so the callers behind it don't retry. Unreadable raises `SharedStateError` (a `GhListError`):
  the queue lists it under `unreadable`, never as empty. The hourly scan's own dispatch still reads GitHub directly.

## Loops (ADR 0083, marvin#1123, 2026-11-04)

- **Loop**: a feedback cycle that works only when all four steps run: **notice → act → verify → remember**. Each one
  is an entry in `config/loops.json`, read only by `lib/loops.py`.
- **Loop status**: derived, never stored. **Closed**: a full cycle within its limit. **Stalled**: no full cycle within
  `cycle_days`. **Broken**: its signal or its verify is red, or its job failed 3 runs in a row. **Not wired**: its
  action doesn't run or doesn't report yet.
- **Full cycle**: a passed run of the loop's action while its verify signal isn't red.
- **Alert path**: `mr_notification._fire`, the one way MARVIN tells Gil (desktop, dashboard, and the phone once #958
  lands). An alert fires on a change to bad, then once a day while it stays bad, and once when it clears.
- **Inbox**: one JSON file per item per pile (`lib/inbox.py`), replacing the separate markdown piles one at a time.

## Data freshness: handed-forward claims (decided with Gil 2026-11-09; plan `instance/docs/plans/data-freshness-2026-11-09.md`)

- **Parked choice** (`lib/parked.py`, marvin#1222): a choice waiting on Gil. Its one home is a ticket with a Decisions
  block; everywhere else names it: `"parked": {"<id>": {"decision": "owner/repo#N", "review_by": "YYYY-MM-DD",
  "condition": "#N closes"}}` in config (`config/parked.json` for parks with no file of their own), or
  `open_question` + `review_by` in memory front matter (ticket_policy's revisit grammar). It may sit **7 days** (Gil,
  2026-11-09). When review_by passes or its condition closes, the hourly scan puts the decision ticket in Needs you,
  once, and Health row `parked:overdue` names it. The commit check refuses "until Gil decides" text in `config/` or
  `instance/config/` without a park (`MARVIN_PARKED_OK` overrides, logged); the memory lint flags "ask Gil" with no
  `open_question`. Open loops were folded into tickets with "Revisit by:" and `open_loops.py` removed.
- **Cache**: anything MARVIN hands forward without deriving it at read time (a handoff, a memory note, a plan, a
  config value, another Mac's file). A cache is shown only with its source and age, and is re-checked before it's
  relayed as current. "Derive, don't store" carried past the dashboard.
- **Handoff stamp**: a handoff's front matter `as_of` (its last real activity), `machine`, `session`, `source`
  (`skill` or `rebuilt`). The skill's write hook stamps a live handoff with now; the transcript rebuild stamps the last
  message's time, so a handoff rebuilt today from a Nov 3 session reads as Nov 3. Handoffs are ranked and dated by
  `as_of`; one without it falls back to mtime and is labelled **undated**.
- **Superseded answer** (`lib/supersession.py`, marvin#1226, extends ticket 652): when Gil answers Decisions on a PR,
  the follow-up `owner_decisions` files lists every earlier answer to the same question in CONTEXT, docs, instance
  plans and memory: by decision id (agrees, differs, "same id, different question", or "history (kept)") and by docs
  citing the same ticket. The PR acting on the decisions amends each with an "Amendment (date)" note or keeps it,
  explicitly. Lists only; meaning still needs judgment, so nothing is auto-edited.
- **Resume check** (`lib/resume_check.py`, marvin#1221): at SessionStart and on a cross-machine resume prompt, the
  handoff's ticket and PR refs (read by `relations.js extractRefs` through `refs_cli.mjs`, no second parser) are
  checked in one GraphQL call with a 5 s budget. An item **changed since** if it was closed, reopened or merged after
  `as_of`, or a ticket's closing PR merged after it. Shown as Gil decided: each changed item listed inline under
  "N of M changed since, treat as history", and an urgent step naming one is struck. GitHub unreachable means "as of
  <date>, unverified", never silent. Each run is a row in `~/.agents/var/resume-checks.jsonl`.
- **Memory claims** (`memory_lint.check_claims`, health row `memory:claims`, marvin#1225): once a day, a project or
  reference note whose line says "OPEN", "QUEUED", "URGENT" or "awaiting" has **that line's** refs checked with the
  resume check's checker (a ref elsewhere in the note, like the PR that found a problem, isn't the claim; a bare `#N`
  belongs to the one repo its line names). Every ref closed: yellow with an `invalid_at` suggestion, and the
  MEMORY.md index line gains "(closed <date>)". Feedback and user notes are rules and never flagged on a closed
  ticket alone. A note is never edited; a day GitHub couldn't be read is yellow and retried, never green.
- **Stale relay** (`lib/stale_relay.py`, health row `freshness:stale-relay`, probe `stale-relay-leaked`, marvin#1224):
  per Mac per week, **caught** = distinct (handoff, item) pairs the resume check found changed; **leaked** = question-log
  entries with `kind: stale` plus Gil's own short interactive replies saying a relayed claim was already done or old.
  A week with no sessions is **unknown**, never 0. Target: leaked 0 two weeks running.

## Model tiers (in design, grilling with Gil 2026-11-11, marvin#46)

- **Capability tier**: how capable a model is, independent of which vendor or which job. MARVIN's tiers, highest
  first: **frontier** (Opus, Fable), **workhorse** (Sonnet), **fast** (Haiku), **local** (Ollama models on MARVIN's own
  machines), **on-device** (Apple's Foundation Models on the phone or Mac). A tier is not a model: when a new model
  ships it joins a tier, and nothing that names the tier changes.
- **Job**: a kind of work MARVIN hands a model (chat, builder, reviewer, scan, summarizer, voice, embedding). A job
  is not a tier. Each job names the **lowest tier it may run on**, and what it gets at each tier it allows.
- **Default tier**: the tier a job's runs start on. It moves down only when the bench shows the job passing
  reliably on the lower tier, never on a hunch.
- **Tier escalation**: a failed run's retry moves up one tier (fast → workhorse → frontier), never below the job's
  floor. Escalation is triggered by a recorded failure, never by guessing how hard a task looks from its wording.
- **Tier layer set**: what a job gets on a given tier. Lower tiers get fewer context layers and more structure (a
  step list, a worked example, a strict output format the result is checked against). Frontier gets the full
  context and loose instructions. A job's default tier moves down together with that tier's layer set, never alone.
- **Front desk**: the local model Gil talks to first. It gathers context and either handles the work itself or
  writes a **brief** for a paid tier. A paid model gets the brief, never the raw conversation. The front desk
  never acts on code, a repo or GitHub by itself: for those it only drafts the brief.
- **Brief**: what the front desk hands up: the task, the context it gathered, and the acceptance check the
  result is judged by.
- **Hand-off**: the front desk sending a brief to a paid tier. It happens when the work's job has a floor above
  local (always), when a local attempt has a recorded failure (tier escalation), or when Gil says "send this up".
  Gil's "keep it local" holds it back.
- **Front-desk gate**: the measured bar the front desk must clear before it replaces the terminal chat, over
  2 weeks of real Mobile use: at least 90% of hand-offs acted on without the paid model asking for missing
  context, Gil overriding a local answer ("send this up") under 10% of the time, and paid tokens per finished
  task down at least 30% against the baseline. Clearing it is the first goal of the tier work.
- **Reinvested savings**: tokens saved on the front desk may buy a higher frontier model for tasks, but only
  while the bench shows that model meets edge cases and acceptance criteria measurably better. If it doesn't,
  the choice is reconsidered.

## Model-release watch (#1656/#1657, built 2026-12-10)

- **Purpose**: Daily monitor of trusted HuggingFace model authors for new releases and updates.
  Deterministic (no model calls), one HTTP search per author, one tree fetch per candidate model.
  Alerts Gil once per new model, once if an existing model is updated.
- **Config location**: `instance/config/model-watch/watchlist.json` (trusted authors, include/exclude filters,
  parameter counts for bits-per-weight fallback, format preferences) and `instance/config/model-watch/machines.json`
  (memory facts for each registered machine, used to report fit).
- **State location**: `~/.agents/var/model-watch/models.json` per machine (what has been told, tracks new vs updated).
- **Scripts**: `skills/research-colony/scripts/model_watch.py` (run daily as part of `run_colony.py`; can be run
  standalone with `model_watch.py run` or `model_watch.py show`).
- **Alert path**: The standard notification path (`lib/notify.py`), one tell per run (not per model).

## Peer care: machine watchdog (designed #768/#769, built 2026-10-21 marvin#847, closes #763)

The two always-home machines watch each other over Tailscale. No polling: four **no-polling triggers**
wake the watcher on demand.

- **tailscale-offline** (`watch-ipn`): the IPN bus reader sees a watched peer go offline.
- **code-sync**: the end of each existing code-sync run probes watched peers (no new clock).
- **back** (`expect-back`): a restarted machine's boot says "I'm back" and the watcher waits once, bounded, for it.
- **manual** (`check <peer>`): `peer_care.py check <peer>` on demand.

Each trigger runs one **probe** (~15 s, bounded), then **classify** names the state, then at most one rung of that
state's **fix ladder**. The ladder has six states:

- **healthy**: Tailscale + SSH key + services ok (or nothing to check). No action.
- **service**: Tailscale + SSH key but services are failing (webhook not answering). Fix: restart the webhook service.
- **network**: on the home LAN but Tailscale is down. Fix: restart Tailscale over the LAN.
- **asleep**: off the network (ARP doesn't answer). Fix: magic packet if Ethernet is on; otherwise tell the owner.
- **locked**: at the FileVault unlock screen (password-only sshd). Fix: unlock remotely (if `marvin-peer-unlock` installed) or tell the owner.
- **hung**: NIC answers but the OS doesn't (port 22 closed, ARP yes). Fix: power cycle via smart plug (if configured) or tell the owner.
- **unknown**: can't see the peer clearly. Fix: tell the owner.

Each incident gets at most **3 attempts** (the owner's budget), then the owner is told once. A per-peer **lock**
stops concurrent triggers from acting at once. The attempt is **counted before the fix runs**, so a crash can't
dodge the budget; every step goes to `job_events` as `peer-care-<peer>`.

Fixes switch on without code change as the owner's pieces arrive: Wake-on-LAN once the peer's Ethernet is active,
remote unlock once `~/.agents/bin/marvin-peer-unlock-setup <peer> <user@host>` runs (one-line setup on the unlocking
machine), power cycle once a smart plug is listed in `config/peer_care.json` under `smart_plugs.<peer>`.

**Nightly reset**: every configured machine restarts at a fixed slot (e.g., 00:30 for the Mac mini), with a 05:00 deadline. The reset waits and rechecks every 15 minutes while the owner is using the Mac (idle less than 15 minutes), or while a helper/build/test is running, or while the watcher is unreachable. Once the owner is idle, it sends a 5-minute desktop notice, then restarts. It **skips** if still waiting at the deadline, or on power < 1 h (MacBook only, since the Mini is always powered), or if a code-sync is in progress (detected via the same `code_sync.py` lock). Its own restart is `sudo -n /usr/local/libexec/marvin-authrestart`, a root-only script installed by `marvin-reset-setup`. The script reads the FileVault password from the System keychain (where only root can read it) and pipes it straight to `fdesetup authrestart -inputplist` via stdin—never in argv, env, or a file. It runs only under supervision: a go token written by nightly_reset.py right after all guards pass must be fresh (less than 60s old), so a stray call does nothing.

**Owner's remaining physical steps** (code complete, not needing new code):

1. **Ethernet for the Mac mini**: the wake fix requires Ethernet (Wi-Fi alone can't do reliable WoL). Bring the Mini's
   Ethernet connection online; once active it appears in the probe as `ethernet_active=True`.
2. **2012 online**: the 2012 must be on and running as the Mini's watcher. Bring it back online.
3. **Smart plug for the Mac mini**: buy and install a smart plug on the Mini's power outlet, then add it to
   `config/peer_care.json` under `smart_plugs.mac-mini-1`, e.g. `{"off": "http://plug/off", "on": "http://plug/on"}`.
   This wires up the power-cycle fix for hung state.
4. **Nightly reset setup on each Mac**: on the Mini and MacBook (both have reset slots in config), run `sudo
   ~/.agents/bin/marvin-reset-setup` once. It installs the authrestart script, adds a sudoers rule, and stores your
   FileVault password in the System keychain. The nightly reset then has the credentials it needs.
5. **Remote unlock setup (if unlocking peers over SSH)**: on the watcher (the 2012 or any Mac that can unlock a peer),
   run `sudo ~/.agents/bin/marvin-peer-unlock-setup <peer> <user@address>` once per peer (e.g., `sudo
   ~/.agents/bin/marvin-peer-unlock-setup <peer> <user>@<lan-ip>`). It installs the unlock script, adds
   a sudoers rule, and stores the peer's FileVault password in the System keychain. The locked fix then has what it
   needs to send the unlock command.

## Ticket dispatch: finishing tier and WIP cap (ADR 0086, 2026-12-03)

The ticket pipeline prioritizes completing in-progress work over starting new work, with a cap on how much work can be finishing at once.

- **Finishing tier**: Tickets already invested in (open to review, sent back for rework, or pending findings review) are ordered ahead of new work at the same priority. Three states:
  - **Review-findings**: work complete, findings on ticket, branch open for review
  - **Needs-reengagement**: sent back for a rebuild on current main
  - **Findings-pending**: findings submitted, PR draft stage
- **WIP cap**: An upper limit (default 5) on how many finishing tickets can be in progress at once. When exceeded, only critical work is dispatched: main-red (merge-blocking), owner-decisions (merge-queue waits on them), bugs (ADR 0054 tier), and finishing tickets themselves (exempt by definition). New work waits until some finishing tickets complete.
- **Stale spec check**: before dispatching a ticket whose spec hasn't been updated in 30+ days, a Judge (Haiku, no tools) checks whether a newer ticket has superseded its goal. A superseded verdict hands the ticket to a person; a stale spec that isn't superseded proceeds to dispatch.
