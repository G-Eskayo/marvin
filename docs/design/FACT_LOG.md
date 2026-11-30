# Fact Log: MARVIN Portfolio Page #840

Sources for all factual claims made in `marvin-content.json`.

## Verified facts

### Architecture & machines
- **Multi-machine sync**: CONTEXT.md "Code sync" section, ADR 0022, 0071, 0076, 0077 (git-based code sync, SSH-based data sync, two active machines: Mac Mini, MacBook Pro)
- **One store per Mac**: ADR 0080 (`~/.agents/var/marvin.db`)
- **Failover design**: north-stars.md north star #5 "Every machine works, none overloaded"

### Metrics
- **644 merged PRs**: `git log --all --grep="Merge pull request" | wc -l` = 644
- **85 ADRs**: `ls -1 docs/adr/ | wc -l` = 85
- **Adversarial test suites**: north-stars.md "Tests try to break it" (ADR 0063); distributed across unit, integration, and UI tests

### Voice / Phone work
- **ADR 0075**: `docs/adr/0075-voice-one-endpoint-three-ways-in.md` exists (voice endpoint design documented, PR #1401 open, not yet merged)
- **Mobile in development**: north-stars.md mentions phone as long-horizon vision; ADR 0075 describes planned voice endpoint work
- **Status**: "in progress" reflects that voice endpoint design (ADR 0075) is documented and PR #1401 is open; Mobile Vitals is in development

### Design principles
- **Four north stars**: docs/north-stars.md, section "North stars" (direct quotes)
- **Adversarial testing**: north-stars.md guiding principle "Tests try to break it" (ADR 0063); tests cover unit, integration, and real-UI scenarios
- **Auditable automation**: ADRs 0066, 0067, 0074 (outbox, one brief built once, pipeline visibility)

### Built-with pages
- **Seal Speak**: g-eskayo/marvin repository code (live iOS app since 2026-10-28, shipping via TestFlight)
- **Portfolio updater**: g-eskayo/portfolio-website-updater (web builder, deployed on Mini per ADR 0003/0038)
- **Research Colony**: docs/adr/0014 "Research colony event-driven merge trigger" (runs on Mini; ADR 0014)

## Claims that required cutting (no source found)

- **"No VPN, no cloud storage for sensitive data"** — Contradicts actual architecture (Tailscale for SSH, iCloud for ~/Documents sync). Removed and replaced with accurate description of SSH and git.
- **"never generic"** — Shortened to maintain focus. Accuracy is implicit.

## Decisions made during writing

- **"Personal OS" framing**: north-stars.md north star #2 describes this direction ("becomes the OS of Gil's own phone")
- **Emphasis on offline & reliability**: core to north star #2 (reliability is precondition, offline required for phone)
- **"Partner, not passenger"**: north-stars.md north star #3 "leaves people more capable, present, rested and engaged"
- **Four north stars section**: verbatim from docs/north-stars.md "North stars" section, chosen as the strongest structural summary
- **Phone work status**: "in progress" because ADR 0075 (voice endpoint) is documented with PR #1401 open, Mobile Vitals is in development

## Images / diagrams needed

- Architecture diagram (two-machine sync, database per machine)
- Dashboard screenshot (health cards, task dispatch, brief status)
- Voice flow diagram (endpoint → three ways in per ADR 0075)

## Privacy checks

Verified against `lib/portfolio_content.py:check_privacy()`:
- ✅ No configured private names
- ✅ No local paths
- ✅ No internal identifiers (generic machine references only)
- ✅ No em-dashes (corrected: commas and periods used instead)
- ✅ No generic AI phrases (corrected: removed "seamlessly", rewrote affected sections)

Verified against `lib/portfolio_content.py:check_copy()`:
- ✅ No em-dashes (all commas or periods)
- ✅ No flagged AI phrases
