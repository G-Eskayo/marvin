# Changelog

- Daily hub: day planner that proposes a realistic plan (hard/soft time and tasks) ([#1859](https://github.com/G-Eskayo/marvin/pull/1859))

- Daily hub: read-only calendar duplicate check ([#1858](https://github.com/G-Eskayo/marvin/pull/1858))

- Merge gate waits for itself: rerunning one flaky test freezes every test run on the machine ([#1854](https://github.com/G-Eskayo/marvin/pull/1854))

- Approved PRs stuck on a conflict are never repaired, while the dashboard says MARVIN is fixing them ([#1850](https://github.com/G-Eskayo/marvin/pull/1850))

- Rules check: a hand-resolved merge is blamed for lines main already had ([#1848](https://github.com/G-Eskayo/marvin/pull/1848))

- Act on owner decisions on PR #1735 ([#1781](https://github.com/G-Eskayo/marvin/pull/1781))

- helper-tab and MARVIN's WezTerm setup work on Linux, proven on the box (mac-mini-2012) ([#1669](https://github.com/G-Eskayo/marvin/pull/1669))

- Decisions ticked on GitHub move the ticket like the dashboard's Submit does (needs-info → ready-for-agent, plus the record comment) ([#1536](https://github.com/G-Eskayo/marvin/pull/1536))

- Setup steps that each machine records as done (a migrations runner) ([#1641](https://github.com/G-Eskayo/marvin/pull/1641))

- Main red: re-run failed checks once before blocking; a pass on re-run is a flaky test, not red main ([#1720](https://github.com/G-Eskayo/marvin/pull/1720))

- Voice: talk to the open MARVIN chat through the Dot, with the terminal as the display ([#1835](https://github.com/G-Eskayo/marvin/pull/1835))

- Voice: the Dot speaks at the first sentence, in a fast local voice ([#1822](https://github.com/G-Eskayo/marvin/pull/1822))

- Voice: instant answers for time, date, timers and weather, with no model ([#1817](https://github.com/G-Eskayo/marvin/pull/1817))

- Echo Dot: its three programs start on their own after a restart ([#1815](https://github.com/G-Eskayo/marvin/pull/1815))

- marvin-satellite: press the Dot's button, talk, and MARVIN answers from the Dot ([#1812](https://github.com/G-Eskayo/marvin/pull/1812))

- marvin-mail-draft: open a ready-to-send email in Apple Mail from Gmail or iCloud (never sends) ([#1806](https://github.com/G-Eskayo/marvin/pull/1806))

- Build and test temp folders never use the cold drive: temp_root() always writes to the Mini's internal disk ([#1802](https://github.com/G-Eskayo/marvin/pull/1802))

- Mini: memory pressure fills the disk with swap (Docker's 8 GB VM + Ollama's 5 GB model on 16 GB) ([#1790](https://github.com/G-Eskayo/marvin/pull/1790))

- Cold drive: also move hand-made worktrees, build output, idle simulators and Ollama models off the Mini's internal disk ([#1791](https://github.com/G-Eskayo/marvin/pull/1791))

- Pipeline skips tickets that an open PR merely mentions (Seal Speak looked stuck) ([#1800](https://github.com/G-Eskayo/marvin/pull/1800))

- Approve on a code PR with a decision-aid page took the mock-up path and failed on a missing label ([#1797](https://github.com/G-Eskayo/marvin/pull/1797))

- Act on owner decisions on PR #1790 ([#1795](https://github.com/G-Eskayo/marvin/pull/1795))

- Main is red at 21b58fe: fix forward ([#1794](https://github.com/G-Eskayo/marvin/pull/1794))

- Workshop lists page 10 at a time with a <<< segments 3/5 >>> pager on top (MARVIN style) ([#1768](https://github.com/G-Eskayo/marvin/pull/1768))

- Failure containment: no network or DNS is a machine state that builds and helpers wait out, not a ticket failure ([#1637](https://github.com/G-Eskayo/marvin/pull/1637))

- Clickable tickets, PRs and file paths, and quick select that knows MARVIN's ids ([#1586](https://github.com/G-Eskayo/marvin/pull/1586))

- Ticket queue finishes before it starts: a finishing tier, oldest first within a tier, and a cap on unfinished work ([#1549](https://github.com/G-Eskayo/marvin/pull/1549))

- CI: the macOS Python job is cancelled after 15 min without ever getting a runner ([#1638](https://github.com/G-Eskayo/marvin/pull/1638))

- Stamped copies part 3: Health shows each copy's source and age (layout B) ([#1605](https://github.com/G-Eskayo/marvin/pull/1605))

- Dashboard Storage view: what's on MARVIN-Cold, where it came from, restore and pin ([#1611](https://github.com/G-Eskayo/marvin/pull/1611))

- Local suite red on main: portfolio parity test fails whenever the dev site was restyled after the capture (7 cases, Mini only) ([#1701](https://github.com/G-Eskayo/marvin/pull/1701))

- Auto-restack: when a base PR gets new commits, its stacked PRs rebase onto it ([#1699](https://github.com/G-Eskayo/marvin/pull/1699))

- MARVIN commands in the WezTerm command palette ([#1589](https://github.com/G-Eskayo/marvin/pull/1589))

- Auto-merge mode: one source of truth on the Mini, not a stale copy per Mac ([#1728](https://github.com/G-Eskayo/marvin/pull/1728))

- A command catalog, and a check that `--help` never runs the command ([#1560](https://github.com/G-Eskayo/marvin/pull/1560))

- MR Review opens instantly: saved list first, list served from memory ([#1741](https://github.com/G-Eskayo/marvin/pull/1741))

- Approve on a draft mock-up PR starts the build on the same PR instead of merging ([#1666](https://github.com/G-Eskayo/marvin/pull/1666))

- Workshop screenshot script: render the Now view from sample data for PR evidence ([#1730](https://github.com/G-Eskayo/marvin/pull/1730))

- Auto-merge executor + safety brake: one at a time after main-health, pause on red, one auto-revert (ADR 0064) ([#1726](https://github.com/G-Eskayo/marvin/pull/1726))

- Dispatch: an unreachable Mac reads as idle, and dark-wake scans log false hook errors ([#1727](https://github.com/G-Eskayo/marvin/pull/1727))

- Safety monitor never loosens: 91 'Fine' answers leave every threshold at the floor ([#1716](https://github.com/G-Eskayo/marvin/pull/1716))

- Workshop: a ticket or PR visibly moves when it changes section (mock-ups first) ([#1673](https://github.com/G-Eskayo/marvin/pull/1673))

- Vitals foundation: every check carries its reason, fix, confidence, age and reporting Mac ([#1653](https://github.com/G-Eskayo/marvin/pull/1653))

- Vitals: measure Independence per kind of work, with the quality and latency bars ([#1649](https://github.com/G-Eskayo/marvin/pull/1649))

- Docs tab uses the install's GitHub owner instead of hard-coded G-Eskayo ([#1633](https://github.com/G-Eskayo/marvin/pull/1633))

- Honest status for held tickets: say "On hold", and no ticket can be held and ready at once ([#1627](https://github.com/G-Eskayo/marvin/pull/1627))

- Box builds use the API credit when the plan is limited (as Mac builds do) ([#1624](https://github.com/G-Eskayo/marvin/pull/1624))

- Workshop carry-over 4: pipeline controls move to the Workshop, stale MR Review wording goes ([#1619](https://github.com/G-Eskayo/marvin/pull/1619))

- Workshop carry-over 1: Now banners (fetch error, corrections, auto-merge, health, parity) and the panel checklist test ([#1618](https://github.com/G-Eskayo/marvin/pull/1618))

- Workshop carry-over 3: item page links (Decisions, parent PRD, Docs, Board) and deep links ([#1617](https://github.com/G-Eskayo/marvin/pull/1617))

- Evidence captures run the dashboard hidden: no window pops up over Gil's work ([#1612](https://github.com/G-Eskayo/marvin/pull/1612))

- Cold mover: idle Developer clones, parked worktrees and model caches move to MARVIN-Cold ([#1610](https://github.com/G-Eskayo/marvin/pull/1610))

- Merges survive a dropped connection or an app restart: follow the merge server's in-flight list ([#1562](https://github.com/G-Eskayo/marvin/pull/1562))

- Conflict repair: a test timeout is remembered as a permanent failure, and repair runs the full suite ([#1706](https://github.com/G-Eskayo/marvin/pull/1706))

- Use the 2012 box's build lane: find why it has never run, decide linux-ok automatically, two slots ([#1609](https://github.com/G-Eskayo/marvin/pull/1609))

- Main is red at b8cfe72: fix forward ([#1722](https://github.com/G-Eskayo/marvin/pull/1722))

- Vitals replaces Activity Monitor and TMOG: every process on every machine, live and recorded, with the menu bar meter ([#1597](https://github.com/G-Eskayo/marvin/pull/1597))

- Splits: helper progress beside its chat, a worktree shell, tests in a split ([#1590](https://github.com/G-Eskayo/marvin/pull/1590))

- Status line: Mac, ticket, chats waiting on you, health, plan usage, session time ([#1588](https://github.com/G-Eskayo/marvin/pull/1588))

- Readability keys: glass/solid toggle and crisp font sizes ([#1587](https://github.com/G-Eskayo/marvin/pull/1587))

- Vitals: failures with one cause fold into one row ([#1584](https://github.com/G-Eskayo/marvin/pull/1584))

- Merge gate waits for the required checks on the rebased commit before merging (blocks branch protection, part of #826) ([#1580](https://github.com/G-Eskayo/marvin/pull/1580))

- Real push from GitHub: webhooks to the dashboard (Tailscale Funnel), so changes arrive without asking ([#1572](https://github.com/G-Eskayo/marvin/pull/1572))

- disk_reclaim --dry-run prompts for each delete and crashes with no terminal ([#1537](https://github.com/G-Eskayo/marvin/pull/1537))

- A ticket's test run makes its Mac unreachable: run builds at low priority, size pytest -n to free cores ([#1533](https://github.com/G-Eskayo/marvin/pull/1533))

- Triage has been propose-only since 10-21: 562 proposals pile up unapplied, so untriaged tickets (e.g. portfolio #17) hide in Waiting ([#1707](https://github.com/G-Eskayo/marvin/pull/1707))

- A failed pipeline run keeps its claim: the dashboard says 'running' for hours and the ticket is never retried ([#1705](https://github.com/G-Eskayo/marvin/pull/1705))

- Shipped tickets come back: a hand-finished pipeline draft merges with "Part of", so its ticket reopens to the queue and is rebuilt ([#1703](https://github.com/G-Eskayo/marvin/pull/1703))

- Dashboard code style enforced on the files each PR changes ([#1697](https://github.com/G-Eskayo/marvin/pull/1697))

- Measure: open PRs that conflict with main, counted daily ([#1695](https://github.com/G-Eskayo/marvin/pull/1695))

- Footprint: a ticket's expected files, a PR's actual files, and one overlap check ([#1696](https://github.com/G-Eskayo/marvin/pull/1696))

- Tests overwrite the real session-start report (~/.agents/var/session-start-report.md) on every suite run ([#1693](https://github.com/G-Eskayo/marvin/pull/1693))

- Health turns red when conflict repair keeps failing ([#1691](https://github.com/G-Eskayo/marvin/pull/1691))

- Voice endpoint: words in, a spoken reply out, in the Thread; actions confirmed on the phone (ADR 0075) ([#1401](https://github.com/G-Eskayo/marvin/pull/1401))

- Conflict repair can't edit: the model runs in dontAsk without Edit allowed, so every review-held draft stalls ([#1672](https://github.com/G-Eskayo/marvin/pull/1672))

- New chat reuses an existing WezTerm window instead of opening a new one ([#1668](https://github.com/G-Eskayo/marvin/pull/1668))

- Merge gate: a check with a result but a stale 'in progress' status holds the whole queue ([#1651](https://github.com/G-Eskayo/marvin/pull/1651))

- Session start shows today's brief on whichever Mac Gil starts on ([#1648](https://github.com/G-Eskayo/marvin/pull/1648))

- Pausing a Mac for dispatch must not flip its dashboard to pull-only (and 0 slots should mean paused) ([#1614](https://github.com/G-Eskayo/marvin/pull/1614))

- Disk ledger: break down the 70% 'other' so recurring disk pressure has a visible cause ([#1578](https://github.com/G-Eskayo/marvin/pull/1578))

- Dashboard scrollbars: hidden at rest, square amber on hover (terminal style) ([#1613](https://github.com/G-Eskayo/marvin/pull/1613))

- Workshop carry-over 5: Approve / Deny on a PR row without opening it, as in MR Review ([#1642](https://github.com/G-Eskayo/marvin/pull/1642))

- Accounts card: false greens, a false red, a blind MacBook view and missing accounts (audit 2026-11-30) ([#1575](https://github.com/G-Eskayo/marvin/pull/1575))

- Support: the request link loads GitHub inside the app window, with no way back ([#1559](https://github.com/G-Eskayo/marvin/pull/1559))

- test_helper_tab env tests fail inside WezTerm (tab rename counted as a launch) and dump GH_TOKEN on failure ([#1639](https://github.com/G-Eskayo/marvin/pull/1639))

- Research reaches the brief again: match the digest's bullet format, use the merged or Mini digest, and stop calling a quarantined placeholder 'ready' ([#1646](https://github.com/G-Eskayo/marvin/pull/1646))

- Merge queue: a PR held for memory pressure drops out of the queue instead of starting when memory frees ([#1636](https://github.com/G-Eskayo/marvin/pull/1636))

- iCloud mail sorter stuck since 12-04: TypeError retried silently as a lost connection ([#1634](https://github.com/G-Eskayo/marvin/pull/1634))

- Plan-limited mark expires at the 5-hour reset, not only by age ([#1625](https://github.com/G-Eskayo/marvin/pull/1625))

- GitHub calls, part 4: the dashboard refreshes on webhooks and reads the shared state ([#1615](https://github.com/G-Eskayo/marvin/pull/1615))

- Workshop: "MARVIN is on it" only when something is; parked PRs are the owner's move, the rest Stuck with the reason ([#1600](https://github.com/G-Eskayo/marvin/pull/1600))

- Build vitest runs sized to free memory: an unsized run panicked the Mac mini (2026-12-07) ([#1630](https://github.com/G-Eskayo/marvin/pull/1630))

- Main is red at 4fda164: fix forward ([#1626](https://github.com/G-Eskayo/marvin/pull/1626))

- Exam mode: one command quiets a Mac for a proctored test (Tailscale off, MARVIN paused) and puts it back ([#1621](https://github.com/G-Eskayo/marvin/pull/1621))

- Improvement sweep: stop re-queuing the same findings (line-number drift) ([#1566](https://github.com/G-Eskayo/marvin/pull/1566))

- Merge gate: a ticket's title and labels alone must not hold every merge ([#1567](https://github.com/G-Eskayo/marvin/pull/1567))

- Merge server restart loop: PR 1528 interrupted 446 times at the test stage ([#1577](https://github.com/G-Eskayo/marvin/pull/1577))

- helper-tab: a Claude session launched from inside another one saves no transcript (inherits CLAUDE_CODE_CHILD_SESSION) ([#1561](https://github.com/G-Eskayo/marvin/pull/1561))

- Dashboard is slow across the board: measure, then fix the slowest calls ([#1557](https://github.com/G-Eskayo/marvin/pull/1557))

- GitHub calls, part 2: ETag conditional reads for repeated issue and PR lists ([#1554](https://github.com/G-Eskayo/marvin/pull/1554))

- Build temp and caches live on MARVIN-Cold, not the Mini's SSD ([#1545](https://github.com/G-Eskayo/marvin/pull/1545))

- Note zoom-out's manual-only invocation in CLAUDE.md's routing table, matching its own `disable-model-invocation`… ([#1540](https://github.com/G-Eskayo/marvin/pull/1540))

- Expand CLAUDE.md's setup-matt-pocock-skills routing row to match the skill's own documented trigger list ([#1538](https://github.com/G-Eskayo/marvin/pull/1538))

- UI evidence capture returns a blank frame and calls it a live screenshot ([#1530](https://github.com/G-Eskayo/marvin/pull/1530))

- Nightly sweep and low-disk check retire straggler worktrees with the finished policy ([#1531](https://github.com/G-Eskayo/marvin/pull/1531))

- Workshop and Review keep the last good data when GitHub is paused, and the laptop reads the Mini's feed ([#1532](https://github.com/G-Eskayo/marvin/pull/1532))

- Box builds: a settle that hits GitHub's cooldown leaves the ticket claimed forever; dashboard hides VM builds ([#1517](https://github.com/G-Eskayo/marvin/pull/1517))

- Review-blocked builds become a draft PR with the findings, not thrown away ([#1516](https://github.com/G-Eskayo/marvin/pull/1516))

- GitHub calls, part 1: measure calls per caller and give each a budget in the gh gate ([#1507](https://github.com/G-Eskayo/marvin/pull/1507))

- Main is red at fd7aa56: fix forward ([#1496](https://github.com/G-Eskayo/marvin/pull/1496))

- Finished runs move their worktree off the Mac: backup to GitHub, output to MARVIN-Cold, worktree removed ([#1483](https://github.com/G-Eskayo/marvin/pull/1483))

- PR images 404 on pipeline branches: the '#' in the branch name isn't encoded in the image URL ([#1478](https://github.com/G-Eskayo/marvin/pull/1478))

- Dispatch settings: a partial 'set' wipes every field it doesn't name ([#1477](https://github.com/G-Eskayo/marvin/pull/1477))

- Parallel dispatch: the laptop's second slot never fills (remote counted as 0, busy flag blocks) ([#1475](https://github.com/G-Eskayo/marvin/pull/1475))

- Pipeline: research tickets get their own lane, one at a time, next to builds ([#1472](https://github.com/G-Eskayo/marvin/pull/1472))

- Cold store: park can re-park a folder whose parts were fetched back, so ensure → job �� park frees the disk again ([#1469](https://github.com/G-Eskayo/marvin/pull/1469))

- Ticket view loads a cross-project ticket from the board's repo instead of its own ([#1451](https://github.com/G-Eskayo/marvin/pull/1451))

- Deny with feedback sends at once: no confirmation popup after Submit ([#1461](https://github.com/G-Eskayo/marvin/pull/1461))

- Build verify uses the required check's own test timeout (1800s), not a 1200s default ([#1453](https://github.com/G-Eskayo/marvin/pull/1453))

- Nightly sweep thins local Time Machine snapshots once a drive backup exists ([#1454](https://github.com/G-Eskayo/marvin/pull/1454))

- Fix seed issue-tracker templates teaching unsafe `--body "..."` shell command substitution ([#1450](https://github.com/G-Eskayo/marvin/pull/1450))

- Lexicon skill: replace its hand-kept Sections list with "read the headings" and fix "Giles" ([#1447](https://github.com/G-Eskayo/marvin/pull/1447))

- index/SKILL.md: explain that calls: [self-improve] is for its retrieve.py and rebuild-manifest.py scripts ([#1448](https://github.com/G-Eskayo/marvin/pull/1448))

- Circuit breaker: code review rejecting three tickets is not a broken environment ([#1434](https://github.com/G-Eskayo/marvin/pull/1434))

- Disk ledger: record the cold drive daily (used, free, connected) beside the internal disk ([#1426](https://github.com/G-Eskayo/marvin/pull/1426))

- Box builds: the linux-ok label beats Mac words in the ticket text ([#1428](https://github.com/G-Eskayo/marvin/pull/1428))

- Disk first aid: one broken worktree stopped every cache trim on the Mini, and it still said ok ([#1430](https://github.com/G-Eskayo/marvin/pull/1430))

- Pipeline: a scan that can't start anything is 'blocked', and two in a row alert the owner ([#1432](https://github.com/G-Eskayo/marvin/pull/1432))

- Health card: is the cold drive connected and usable, and how much space is free ([#1424](https://github.com/G-Eskayo/marvin/pull/1424))

- Mail sorter: iCloud account, real IMAP MOVE, one job per account (part of #1357) ([#1412](https://github.com/G-Eskayo/marvin/pull/1412))

- The two Macs look after each other: notice the other is down, fix it or call the owner, and a safe daily reset ([#1413](https://github.com/G-Eskayo/marvin/pull/1413))

- Finish the local model investigation: can one model do every paper-dive job? (14b/7b removed 2026-10-21) ([#1408](https://github.com/G-Eskayo/marvin/pull/1408))

- Mail sorter: retry loop on a refused command, & in folder names not encoded (part of #1357) ([#1410](https://github.com/G-Eskayo/marvin/pull/1410))

- Mail sorter slice 1: Gmail IDLE, watch list alerts and rule sorting (part of #1357) ([#1407](https://github.com/G-Eskayo/marvin/pull/1407))

- Review gate: real time and space complexity regressions are must-fix, not notes ([#1343](https://github.com/G-Eskayo/marvin/pull/1343))

- A rebuild after a merge restarts the merge server mid-merge and the interrupted merge is never resumed ([#1264](https://github.com/G-Eskayo/marvin/pull/1264))

- Extract diagnose/SKILL.md's growing gotcha log to a separate reference file ([#1349](https://github.com/G-Eskayo/marvin/pull/1349))

- MARVIN's README rewritten for lay readers, and the audience ladder (READMEs → portfolio → LinkedIn) written into the README criteria ([#1342](https://github.com/G-Eskayo/marvin/pull/1342))

- Architecture review: check for a symlink before calling a commands/ file a duplicate ([#1344](https://github.com/G-Eskayo/marvin/pull/1344))

- Trim handoff/SKILL.md's now-redundant manual "check handoffs on resume" instructions ([#1350](https://github.com/G-Eskayo/marvin/pull/1350))

- Model registry names qwen2.5:14b and 7b, which aren't installed on either Mac: audit callers, make config match reality, health check ([#1385](https://github.com/G-Eskayo/marvin/pull/1385))

- Portfolio inventory captured 8 of 40+ pages (page_id URLs stopped redirecting) and the element capture then overwrote the library with 0 placements ([#1398](https://github.com/G-Eskayo/marvin/pull/1398))

- Implement or correct qa-agent's promised cosine-similarity dedup check ([#1371](https://github.com/G-Eskayo/marvin/pull/1371))

- Replace audit/SKILL.md's hardcoded Session Start step numbers with descriptive references ([#1381](https://github.com/G-Eskayo/marvin/pull/1381))

- test_stale_relay week test fails after 2026-11-16 12:00 UTC: the question log is stamped with the real clock ([#1346](https://github.com/G-Eskayo/marvin/pull/1346))

- Fix self-contradicting write-target instruction in inbox-mode reviewer prompt ([#1336](https://github.com/G-Eskayo/marvin/pull/1336))

- Research colony reads the owner's research newsletters ([#1356](https://github.com/G-Eskayo/marvin/pull/1356))

- Leave gitignored caches (__pycache__, .pytest_cache, *.pyc) out of the background reviewer's chunk file lists ([#1358](https://github.com/G-Eskayo/marvin/pull/1358))

- Pass run_colony.py's already-computed correlated-items list into research_digest.py instead of re-querying ChromaDB… ([#1359](https://github.com/G-Eskayo/marvin/pull/1359))

- Update route/SKILL.md to describe the embedding classifier that's now the actual default, not the superseded… ([#1360](https://github.com/G-Eskayo/marvin/pull/1360))

- Trim historical rationale from caveman/SKILL.md's frontmatter description ([#1361](https://github.com/G-Eskayo/marvin/pull/1361))

- Cut index/SKILL.md's stale Examples section and correct its "unified index for all skills AND knowledge files" claim ([#1362](https://github.com/G-Eskayo/marvin/pull/1362))

- Incident 2026-10-22..26: the Macs drifted apart (sync stuck 4 days); fixed, watched by a recurrence check ([#1363](https://github.com/G-Eskayo/marvin/pull/1363))

- Collapse cross_machine_merge.py's two identical ChromaDB sync functions into one parameterized helper ([#1364](https://github.com/G-Eskayo/marvin/pull/1364))

- Flaky test: test_du_runs_at_low_priority fails only in the parallel run ([#1365](https://github.com/G-Eskayo/marvin/pull/1365))

- Fix duplicate section numbers and colliding FR-IDs in resume-tailor's requirements.md ([#1366](https://github.com/G-Eskayo/marvin/pull/1366))

- Split write-a-skill/SKILL.md (129 lines) under its own 100-line rule ([#1367](https://github.com/G-Eskayo/marvin/pull/1367))

- Point diagnose/SKILL.md at retrospective.md so past sessions' lessons get read ([#1368](https://github.com/G-Eskayo/marvin/pull/1368))

- A main-red fix that says Part of instead of Closes stalls the queue silently: warn at PR time and say why the queue is held ([#1369](https://github.com/G-Eskayo/marvin/pull/1369))

- Remove improve-codebase-architecture/SKILL.md's unused calls: [zoom-out] ([#1378](https://github.com/G-Eskayo/marvin/pull/1378))

- Share one ollama_chat() and one extract_core_claim() across paper-dive's synthesis scripts ([#1370](https://github.com/G-Eskayo/marvin/pull/1370))

- Add a Type: HITL/AFK field to to-tasklist's persisted task template ([#1372](https://github.com/G-Eskayo/marvin/pull/1372))

- Drop improve-codebase-architecture/SKILL.md's inline glossary, which repeats LANGUAGE.md and gets loaded twice ([#1373](https://github.com/G-Eskayo/marvin/pull/1373))

- Update resume-tailor's design.md stale "Draft" status and open-items checklist to reflect completed implementation ([#1375](https://github.com/G-Eskayo/marvin/pull/1375))

- qa_scan.py's store_entries() loads every id in qa-knowledge on each scan just to dedup a few hundred candidates ([#1374](https://github.com/G-Eskayo/marvin/pull/1374))

- Add pipeline-logic to architecture-review's documented Impact values so its sort rank is usable ([#1376](https://github.com/G-Eskayo/marvin/pull/1376))

- grill-with-docs/SKILL.md: say when a resolved term also goes to the shared lexicon ([#1377](https://github.com/G-Eskayo/marvin/pull/1377))

- Remove route.py's dead print_table() function, superseded by print_table_proper() ([#1379](https://github.com/G-Eskayo/marvin/pull/1379))

- Wire tdd/SKILL.md's dangling `calls: [diagnose]` frontmatter into the body (or remove it) ([#1380](https://github.com/G-Eskayo/marvin/pull/1380))

- Reconcile prototype/SKILL.md's "No tests" rule with the always-on tdd default, and say how a validated prototype… ([#1382](https://github.com/G-Eskayo/marvin/pull/1382))

- Specify which triage label (if any) to-prd's published PRD issue should receive ([#1383](https://github.com/G-Eskayo/marvin/pull/1383))

- Consolidate the priority-ranking pattern between improvement_sweep.py and sort_suggestions.py ([#1384](https://github.com/G-Eskayo/marvin/pull/1384))

- Remove the non-functional `calls: [to-issues]` frontmatter field from to-tasklist ([#1386](https://github.com/G-Eskayo/marvin/pull/1386))

- Bring back proposals dismissed until a linked ticket closes ([#1387](https://github.com/G-Eskayo/marvin/pull/1387))

- readme skill loads project profiles and review questions twice per run — dedupe criteria.md against TEMPLATES.md/SKILL.md ([#1388](https://github.com/G-Eskayo/marvin/pull/1388))

- Trim academic_search.py JSON output to cut 5-9k tokens/call to ~2-3k ([#1389](https://github.com/G-Eskayo/marvin/pull/1389))

- tdd skill contradicts ADR 0063 "tests try to break it" standard enforced by the merge gate ([#1390](https://github.com/G-Eskayo/marvin/pull/1390))

- to-issues template hardcodes stale purpose-metric values instead of placeholders ([#1391](https://github.com/G-Eskayo/marvin/pull/1391))

- Test-pattern rule misclassifies lib/test_slot.py and lib/test_change_rule.py, letting merge-gate changes merge with no test ([#1393](https://github.com/G-Eskayo/marvin/pull/1393))

- to-prd: drop "which modules get tests" question and fix self-contradiction in interview rule ([#1394](https://github.com/G-Eskayo/marvin/pull/1394))

- Decisions answered after Approve can be lost when the PR merges first ([#1396](https://github.com/G-Eskayo/marvin/pull/1396))

- Dispatch: when the Mini is held for a merge, send the ticket to the laptop instead of waiting ([#1395](https://github.com/G-Eskayo/marvin/pull/1395))

- Drop the VERBOSITY (filler word) category from the improvement queue ([#1397](https://github.com/G-Eskayo/marvin/pull/1397))

- Skip SKILL.md's manual tag-matching replay when retrieve.py already returned tag-fallback results ([#1352](https://github.com/G-Eskayo/marvin/pull/1352))

- Main is red at 5faa676: fix forward ([#1351](https://github.com/G-Eskayo/marvin/pull/1351))

- Purpose probe pipeline-verify-timeouts: count timed-out verify runs per machine ([#1337](https://github.com/G-Eskayo/marvin/pull/1337))

- Ticket queue lists some tickets twice, and lists ready tickets that already have an open PR ([#1338](https://github.com/G-Eskayo/marvin/pull/1338))

- background_architecture_review tests leak into real ~/.claude once the suggestions pile exists ([#1335](https://github.com/G-Eskayo/marvin/pull/1335))

- Fix check_remote_session.py handoff selection: exclude non-handoff .md files and skip entries with no resume prompt ([#1334](https://github.com/G-Eskayo/marvin/pull/1334))

- Session banner counts command files, not skills: says 36, the repo has 33 ([#1333](https://github.com/G-Eskayo/marvin/pull/1333))

- Research colony silently exits 0 when all sources fail or claude call fails ([#1330](https://github.com/G-Eskayo/marvin/pull/1330))

- Fix non-additive diff skip and destructive quarantine revert in background_review.py ([#1329](https://github.com/G-Eskayo/marvin/pull/1329))

- source_monitor.py fetches arXiv over plain HTTP into an unattended digest prompt ([#1328](https://github.com/G-Eskayo/marvin/pull/1328))

- continuity_checker.py: say per seed why it found no pairs, and fix SKILL.md's seeds-json key ([#1327](https://github.com/G-Eskayo/marvin/pull/1327))

- qa-agent/SKILL.md's sub-agent snippet passes "~" paths to subprocess.run, which fails with FileNotFoundError ([#1326](https://github.com/G-Eskayo/marvin/pull/1326))

- task_dispatch.py: log the silent fallbacks in remote dispatch-state and load reads to hook_errors ([#1325](https://github.com/G-Eskayo/marvin/pull/1325))

- Write improve-codebase-architecture's HTML report to ~/.claude/outbox/ under a distinct name, not $TMPDIR as… ([#1324](https://github.com/G-Eskayo/marvin/pull/1324))

- paper-dive/SKILL.md: /pull-related promises contradicting papers and a scihub source the script never provides ([#1323](https://github.com/G-Eskayo/marvin/pull/1323))

- Digest merge saves a failed claude call as the day's merged digest on both Macs and never retries ([#1320](https://github.com/G-Eskayo/marvin/pull/1320))

- Main is red at 784971f: fix forward ([#1322](https://github.com/G-Eskayo/marvin/pull/1322))

- Have portfolio_longform.py --rollback save the page it overwrites, and drop portfolio-page/SKILL.md's hand-typed… ([#1311](https://github.com/G-Eskayo/marvin/pull/1311))

- sort_suggestions.py warns when a missing header merges two suggestions into one entry ([#1310](https://github.com/G-Eskayo/marvin/pull/1310))

- improvement_sweep.py's "marvin" project key shadows "marvin-bench", so the bench entry can never match ([#1313](https://github.com/G-Eskayo/marvin/pull/1313))

- fetch_related.py calls Semantic Scholar with no retry: a 429 silently empties `/pull-related`, and a network error… ([#1312](https://github.com/G-Eskayo/marvin/pull/1312))

- Dispatch skips parent PRDs, using the PRD test triage already uses ([#1309](https://github.com/G-Eskayo/marvin/pull/1309))

- academic_search.py silently reports failed sources as empty results, and unbounded S2 retries can stall past the Bash timeout ([#1307](https://github.com/G-Eskayo/marvin/pull/1307))

- Audit skill's suggestion-entry template omits the required Priority field and misstates the header format, so… ([#1303](https://github.com/G-Eskayo/marvin/pull/1303))

- Workshop: parked tickets (needs-info after failed builds) and held tickets show as Stuck instead of Yours / On hold ([#1297](https://github.com/G-Eskayo/marvin/pull/1297))

- Docs: "Where things are" shows a raw IPC error on a fresh install ([#1283](https://github.com/G-Eskayo/marvin/pull/1283))

- A sleeping or closed Mac shows as red "Unreachable" on Activity ([#1281](https://github.com/G-Eskayo/marvin/pull/1281))

- MR Review dot turns green ("Nothing awaiting review") when GitHub can't be reached ([#1280](https://github.com/G-Eskayo/marvin/pull/1280))

- Enabling an add-on can wipe instance.json ([#1279](https://github.com/G-Eskayo/marvin/pull/1279))

- Boot: derive its device lines and memory path from this install, and give a fresh install a first-run verdict ([#1278](https://github.com/G-Eskayo/marvin/pull/1278))

- research/SKILL.md links epistemic-framework.md relatively, so /research (read via the commands symlink) can't find it ([#1294](https://github.com/G-Eskayo/marvin/pull/1294))

- PRs without the evidence template lose their ticket: Deny and Drop don't touch it, details show "Not available" ([#1285](https://github.com/G-Eskayo/marvin/pull/1285))

- A gate refusal can vanish, leaving "Ready to merge" with Approve enabled ([#1288](https://github.com/G-Eskayo/marvin/pull/1288))

- "Send back for options" always fails with "Webhook call failed: 400" ([#1282](https://github.com/G-Eskayo/marvin/pull/1282))

- Merge gate: clarity-captions merges fail since #155 because the gate checkout lacks the Parakeet model ([#1277](https://github.com/G-Eskayo/marvin/pull/1277))

- Freshness: Parked choices: one grammar, one overdue check, refused at write time ([#1256](https://github.com/G-Eskayo/marvin/pull/1256))

- Decision: model-adaptive harness — what changes per model ([#1273](https://github.com/G-Eskayo/marvin/pull/1273))

- Freshness: Decision supersession (extend ticket 652): answered Decisions find and flag earlier answers to the same question ([#1257](https://github.com/G-Eskayo/marvin/pull/1257))

- Freshness: `stale-relay` probe: measure caught vs leaked stale claims ([#1246](https://github.com/G-Eskayo/marvin/pull/1246))

- Freshness: Memory claims checked: notes asserting open state about closed work get flagged daily ([#1244](https://github.com/G-Eskayo/marvin/pull/1244))

- Freshness: Stamped copies: one envelope and read helper, with standby Macs reading the producer ([#1247](https://github.com/G-Eskayo/marvin/pull/1247))

- Tests: test_cross_machine_merge downloads an embedding model in every CI run, and parallel runs corrupt it ([#1258](https://github.com/G-Eskayo/marvin/pull/1258))

- Freshness: Resume check: verify a handoff's ticket and PR claims before SessionStart surfaces it ([#1237](https://github.com/G-Eskayo/marvin/pull/1237))

- code_sync: concurrent runs race on one clone (MERGE_AUTOSTASH / HEAD lock), logged as CONFLICT ([#1189](https://github.com/G-Eskayo/marvin/pull/1189))

- Auto-sync swept 12 worktrees into main as gitlinks (again, after #430) ([#1191](https://github.com/G-Eskayo/marvin/pull/1191))

- Workshop: a "Part of #N" PR hides ticket #N completely (it should only fold in on "Closes #N") ([#1204](https://github.com/G-Eskayo/marvin/pull/1204))

- Main is red at 2b914e8: fix forward ([#1194](https://github.com/G-Eskayo/marvin/pull/1194))

- Box builds: Mac-side dispatch of Linux-safe tickets to a VM on mac-mini-2012 ([#981](https://github.com/G-Eskayo/marvin/pull/981))

- MARVIN shows what it's talking about: opens the document in a Docs sub-window and works on it with you ([#1032](https://github.com/G-Eskayo/marvin/pull/1032))

- Merge queue: a PR built on a squash-merged base conflicts on rebase and is held silently ([#1186](https://github.com/G-Eskayo/marvin/pull/1186))

- Main is red at 6adae14: fix forward ([#1187](https://github.com/G-Eskayo/marvin/pull/1187))

- Box builds: frozen marvin-build golden image and VM sweep ([#969](https://github.com/G-Eskayo/marvin/pull/969))

- auto_route_hook.py reads wrong payload key ("user_prompt" vs "prompt") — hook has never fired since 2026-08-13 ([#1118](https://github.com/G-Eskayo/marvin/pull/1118))

- Merge gate: mac-mini-2012 as a parallel, non-blocking extra test runner (never the verdict) ([#942](https://github.com/G-Eskayo/marvin/pull/942))

- SBIR desk 1: topic monitor that scores new SBIR/STTR topics against a product's capability profile ([#1178](https://github.com/G-Eskayo/marvin/pull/1178))

- Pipeline: a model run hitting its time limit ends the whole ticket run (3% of calls; #1156 and the decisions follow-ups parked) ([#1182](https://github.com/G-Eskayo/marvin/pull/1182))

- Box trial work: the five trial types runnable on mac-mini-2012, with its prerequisites and the retrieval question file handed in per run ([#941](https://github.com/G-Eskayo/marvin/pull/941))

- Main is red at cc83048: fix forward ([#1163](https://github.com/G-Eskayo/marvin/pull/1163))

- Pipeline verify: an unchanged reading passes when the build made a real change; an empty build says nothing changed ([#1159](https://github.com/G-Eskayo/marvin/pull/1159))

- Pipeline verify runs the whole Python suite on every marvin ticket and times out; run the affected tests, same set before and after ([#1153](https://github.com/G-Eskayo/marvin/pull/1153))

- Site ship step: the live link on each shipped ticket, and an alarm when a publish fails ([#1145](https://github.com/G-Eskayo/marvin/pull/1145))

- Dispatch wrapper: a SIGTERM that lands as bash starts the command waits for the command (seen on Linux CI under load) ([#1149](https://github.com/G-Eskayo/marvin/pull/1149))

- Pipeline and merge gate: Seal Speak worktrees get the app's models from one sha-checked cache per machine, so the app builds there ([#1119](https://github.com/G-Eskayo/marvin/pull/1119))

- Main is red at e46bda3: fix forward ([#1147](https://github.com/G-Eskayo/marvin/pull/1147))

- GitHub's Python tests run on Linux: start at once, and Mac-only tests skip there with a reason ([#1135](https://github.com/G-Eskayo/marvin/pull/1135))

- Pipeline verify timeout counts the wait for the test slot, so builds behind merges are parked without running a test ([#1120](https://github.com/G-Eskayo/marvin/pull/1120))

- Publish the MARVIN site to marvin.gileskayo.me on GitHub Pages from main ([#1126](https://github.com/G-Eskayo/marvin/pull/1126))

- Wire MR Review by project into the real tab (#767), with one set of project names everywhere ([#935](https://github.com/G-Eskayo/marvin/pull/935))

- Merge queue: a PR set aside as CI_PENDING comes back by itself when its checks finish ([#1109](https://github.com/G-Eskayo/marvin/pull/1109))

- Accounts: live checks, expiry warnings, one alert per change, and renewal for every MARVIN credential (backend for #640) ([#977](https://github.com/G-Eskayo/marvin/pull/977))

- Workshop: one item page for a ticket and its PRs ([#1053](https://github.com/G-Eskayo/marvin/pull/1053))

- Chat tabs restart onto a new Claude Code version on their own, by resume, only while idle on your turn ([#1096](https://github.com/G-Eskayo/marvin/pull/1096))

- Send into a chat, safely: dashboard only, idle only, never onto a permission prompt ([#1095](https://github.com/G-Eskayo/marvin/pull/1095))

- Chat list data for the dashboard: both Macs, the other Mac read-only, honest when WezTerm is down ([#1093](https://github.com/G-Eskayo/marvin/pull/1093))

- Main red: the gate progress test pins the check list from before the gate ran the secret scan ([#1104](https://github.com/G-Eskayo/marvin/pull/1104))

- Open session focuses the existing chat instead of opening a duplicate ([#1090](https://github.com/G-Eskayo/marvin/pull/1090))

- MARVIN's WezTerm config: synced, guarded, installed on both Macs, accessible palette ([#1092](https://github.com/G-Eskayo/marvin/pull/1092))

- Chat state hooks: working, waiting on you, your turn, done, without ever slowing a chat ([#1085](https://github.com/G-Eskayo/marvin/pull/1085))

- Chat records: each MARVIN chat tab recorded in the existing session store, with a read-only `marvin chats list` ([#1084](https://github.com/G-Eskayo/marvin/pull/1084))

- WezTerm wrapper: one place for every wezterm cli call, aimed at the right WezTerm when two run ([#1082](https://github.com/G-Eskayo/marvin/pull/1082))

- Contrast checker: every MARVIN colour pair measured against the accessibility rule ([#1091](https://github.com/G-Eskayo/marvin/pull/1091))

- Main red on the Mini: pipeline handover tests read live claims and runs ([#1089](https://github.com/G-Eskayo/marvin/pull/1089))

- Profile parity: one facts file and one check across the site, resume, GitHub, LinkedIn and the product sites ([#1039](https://github.com/G-Eskayo/marvin/pull/1039))

- Main red on the Mini: portfolio dev-site drift (brand redesign) fails main-health; outside-state checks should be named, not block merges ([#1049](https://github.com/G-Eskayo/marvin/pull/1049))

- Main red on the Mini: a marvin show test hard-codes the portfolio folder the catalog guard reserves ([#1048](https://github.com/G-Eskayo/marvin/pull/1048))

- Merge gate: a test the PR doesn't touch that fails once sends a good PR back, silently (#892) ([#968](https://github.com/G-Eskayo/marvin/pull/968))

- Main is red at f5b194d: fix forward ([#1008](https://github.com/G-Eskayo/marvin/pull/1008))

- Main red: two tests hard-code the Mac's home folder (after #911) ([#986](https://github.com/G-Eskayo/marvin/pull/986))

- Main red: the identity rule fails on two docstrings that name the owner (after #926 and #936) ([#980](https://github.com/G-Eskayo/marvin/pull/980))

- Portable scheduled jobs: launchd on the Macs, systemd timers on mac-mini-2012 (health-check, cleanup-sweep, usage-scan) ([#919](https://github.com/G-Eskayo/marvin/pull/919))

- Linux box: 55 test failures from Mac-only paths, BSD stat, missing pytest-timeout, gh on PATH ([#918](https://github.com/G-Eskayo/marvin/pull/918))

- Health never noticed mac-mini-2012's mirror failing for 4 days: read the box's sync state from the Mini ([#913](https://github.com/G-Eskayo/marvin/pull/913))

- The Mac mini can't see the other Macs: Tailscale lookup is app-only, and a probe that can't run reads as 'everyone offline' ([#890](https://github.com/G-Eskayo/marvin/pull/890))

- Disk keeps filling on the Mini: the cleanup can't reach GitHub over ssh, the merge gate leaks temp clones, pytest temp dirs pile up ([#880](https://github.com/G-Eskayo/marvin/pull/880))

- Docs tab: doc-relative image paths render broken, and new docs/plans files may not appear in a running app ([#885](https://github.com/G-Eskayo/marvin/pull/885))

- Build #769: nightly resets with guardrails, recovery between the M4 and 2012 minis, and a Health card ([#856](https://github.com/G-Eskayo/marvin/pull/856))

- MR Review: build the approved merge motion into the real dashboard (round 2 of #761) ([#855](https://github.com/G-Eskayo/marvin/pull/855))

- Live map: nothing moves unless something real happened; leaf nodes and links light from real activity ([#851](https://github.com/G-Eskayo/marvin/pull/851))

- Plan first, credit for overflow: builds bill the API credit only when a Mac's normal slots are busy (extra slots on the Mini) ([#850](https://github.com/G-Eskayo/marvin/pull/850))

- MR Review: blue sweep slide-out when an MR merges, and an Open | Merged split view ([#761](https://github.com/G-Eskayo/marvin/pull/761))

- bin/gh refuses Decisions the dashboard can't read (rule I2) ([#744](https://github.com/G-Eskayo/marvin/pull/744))

- Builders run on the plan's monthly API credit when the machine has an API key, and fall back to the plan when it runs out ([#776](https://github.com/G-Eskayo/marvin/pull/776))

- Screenshot gate blocks every MARVIN UI PR: images in marvin-instance are looked up in marvin (UI_EVIDENCE_UNCHECKED) ([#774](https://github.com/G-Eskayo/marvin/pull/774))

- Dashboard: opening an MR or doc jumps to the bottom of the page ([#759](https://github.com/G-Eskayo/marvin/pull/759))

- helper-tab: start helpers in labelled, grouped WezTerm tabs (not Terminal) ([#754](https://github.com/G-Eskayo/marvin/pull/754))

- Merge gate on a nearly full disk: name the cause instead of GATE_INFRA ([#745](https://github.com/G-Eskayo/marvin/pull/745))

- calibrate() returns lowest labeled score instead of risk-controlled max, and tau never recalculates after new labels ([#703](https://github.com/G-Eskayo/marvin/pull/703))

- Real titles on PRs: ticket title instead of "Implement …#n", repo name on onboarding PRs, repo shown in MR Review ([#590](https://github.com/G-Eskayo/marvin/pull/590))

- Pipeline stage strip on PR and ticket cards (GitLab-style), showing where it failed ([#368](https://github.com/G-Eskayo/marvin/pull/368))

- Support link: IT button, Support tab and counter (ADR 0073) ([#662](https://github.com/G-Eskayo/marvin/pull/662))

- Cleanup sweep: back up leftover worktree edits to a branch, then remove the folder (Mini disk full again) ([#630](https://github.com/G-Eskayo/marvin/pull/630))

- About 40% of headless pipeline model runs exit non-zero; classify the causes and fix the top ones ([#598](https://github.com/G-Eskayo/marvin/pull/598))

- Daily digest reads real inputs: the correct bench results path and a working reviewer-log split ([#601](https://github.com/G-Eskayo/marvin/pull/601))

- Docs search: one ranked list with kind tags, freshen clean local clones, index PDF text ([#618](https://github.com/G-Eskayo/marvin/pull/618))

- Docs search: a doc's own name doesn't find it, and long sections outrank it ([#610](https://github.com/G-Eskayo/marvin/pull/610))

- Profiles with dispatch on and no machines: assign the Mini, stop calling marvin unrunnable ([#617](https://github.com/G-Eskayo/marvin/pull/617))

- Project playbooks, slice 1: iOS app playbook, profile playbook field, three profile gaps ([#615](https://github.com/G-Eskayo/marvin/pull/615))

- Ticket pipeline: honour one needs-a-person state, stop bot comments resetting the failure streak, reuse the plan across review rounds ([#606](https://github.com/G-Eskayo/marvin/pull/606))

- Show chat helper agents in the Activity tab ([#614](https://github.com/G-Eskayo/marvin/pull/614))

- Owner decisions on a PR go unanswered: flag them, then file a follow-up ticket after N hours ([#608](https://github.com/G-Eskayo/marvin/pull/608))

- Change-detector fires on ETag churn: decide 'changed' from the newest issue's content, not the ETag ([#604](https://github.com/G-Eskayo/marvin/pull/604))

- Cleanup sweep leaves du processes hung on protected folders (TCC); add timeouts and single-flight ([#589](https://github.com/G-Eskayo/marvin/pull/589))

- Main is red on two portfolio tests (project-card parity, reference templates) ([#588](https://github.com/G-Eskayo/marvin/pull/588))

- Release dead ticket claims automatically, so the queue never freezes on a run that died ([#582](https://github.com/G-Eskayo/marvin/pull/582))

- Docs: fold the Files tab into Docs (chosen layout from #562) ([#579](https://github.com/G-Eskayo/marvin/pull/579))

- main-health runs pile up (3 full test suites at once) and starve the merge gate: single-flight lock + skip docs/log-only commits ([#576](https://github.com/G-Eskayo/marvin/pull/576))

- Docs tab: stop calling GitHub on every click for projects without a local clone ([#571](https://github.com/G-Eskayo/marvin/pull/571))

- MR Review: merge progress bar (stage by stage, pushed live), and fix merges that hang or time out ([#569](https://github.com/G-Eskayo/marvin/pull/569))

- Guard: fail the build when new code polls instead of using a trigger (Triggers over polling) ([#559](https://github.com/G-Eskayo/marvin/pull/559))

- MR Review: show GitHub checks progress (N of M done, what's running, last checked) with a per-check drill-down ([#557](https://github.com/G-Eskayo/marvin/pull/557))

- Proposals section in MR Review: big north-star ideas, plain-language cards, actions ([#542](https://github.com/G-Eskayo/marvin/pull/542))

- Signed dashboard builds crash after packaging (null publish 'channel'), so installs fall back to ad-hoc signing ([#541](https://github.com/G-Eskayo/marvin/pull/541))

- code_sync push fails to merge when sync-log.md (or any file) has uncommitted edits, e.g. after the Mac sleeps mid-run ([#452](https://github.com/G-Eskayo/marvin/pull/452))

- code_sync auto-commits onto whatever branch is checked out, sweeping other sessions' WIP into PR branches ([#445](https://github.com/G-Eskayo/marvin/pull/445))

- GitHub usage: replace the sawtooth allowance line with hourly low-point bars linked to calls-per-hour (24h/7d/30d) ([#418](https://github.com/G-Eskayo/marvin/pull/418))

- A healthy no-op push never clears an earlier push failure, so Health stays stuck (yellow, then red) after the problem is fixed ([#439](https://github.com/G-Eskayo/marvin/pull/439))

- Boot sequence: hover glow + click-through to the real check (summary lines and banner) ([#434](https://github.com/G-Eskayo/marvin/pull/434))

- MARVIN Metrics app icon: celestial-navigation M on pure black (R6) ([#437](https://github.com/G-Eskayo/marvin/pull/437))

- Dashboard: celestial-navigation boot sequence with a real health verdict (port of #428 v7) ([#432](https://github.com/G-Eskayo/marvin/pull/432))

- Memory-sync block is a hard stop at the top of the session-start report, with stuck duration and refusal count ([#429](https://github.com/G-Eskayo/marvin/pull/429))

- Errors are never silent: one bounded error log per Mac, Health 'Recent errors', shown where they happen ([#425](https://github.com/G-Eskayo/marvin/pull/425))

- Pipeline screenshots: capture by attaching over CDP (Playwright launch is broken), then unstick #358/#359/#368 ([#424](https://github.com/G-Eskayo/marvin/pull/424))

- Seal Speak beta report ingest job on the Mini, summarised by device and build ([#413](https://github.com/G-Eskayo/marvin/pull/413))

- MR Review: Open | Merged toggle with full merged history and refused approvals (read-only detail) ([#420](https://github.com/G-Eskayo/marvin/pull/420))

- code-sync auto-commits a builder's half-finished edits in ~/.agents and pushes them to both Macs ([#398](https://github.com/G-Eskayo/marvin/pull/398))

- Map shows no infrastructure, and onboarding PRs close no ticket ([#395](https://github.com/G-Eskayo/marvin/pull/395))

- [Ops] Dashboard: machine resources panel (disk, memory pressure and swap, CPU, GPU) for each Mac ([#364](https://github.com/G-Eskayo/marvin/pull/364))

- Holds come back: an 'On hold' group on the board, a 'Revisit by' line, and a revisit agent ([#362](https://github.com/G-Eskayo/marvin/pull/362))

- Map snapshot test deletes the real ~/.claude/logs and health ([#397](https://github.com/G-Eskayo/marvin/pull/397))

- Pipeline screenshots pop a JavaScript error dialog: capture copy collides with the dashboard's refresh port ([#389](https://github.com/G-Eskayo/marvin/pull/389))

- Pipeline scans overlap: a busy scan lock is ignored after 120 s ([#388](https://github.com/G-Eskayo/marvin/pull/388))

- Portfolio tab: Open dev site button focuses the existing Chrome tab ([#378](https://github.com/G-Eskayo/marvin/pull/378))

- A needs-you list ranked by how much each item unblocks ([#371](https://github.com/G-Eskayo/marvin/pull/371))

- Resolve rebase conflicts cheaply before rebuilding a ticket ([#363](https://github.com/G-Eskayo/marvin/pull/363))

- Sessions on both Macs see each other's work (share the working-on list) ([#372](https://github.com/G-Eskayo/marvin/pull/372))

- Mobile backend: board, overview and MR read endpoints the phone needs to mirror the dashboard ([#370](https://github.com/G-Eskayo/marvin/pull/370))

- Onboarding opens the CI + agent-docs pull request in each project's repo, once ([#367](https://github.com/G-Eskayo/marvin/pull/367))

- Task list derived from the design doc; execution phase works from it ([#365](https://github.com/G-Eskayo/marvin/pull/365))

- MARVIN button: a second press opens a new tab in the window it already opened ([#376](https://github.com/G-Eskayo/marvin/pull/376))

