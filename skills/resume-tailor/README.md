# Resume Tailor

A Claude Code skill that keeps your master resume in one place and generates tailored 1-page application packages (resume + cover letter) from any job description.

**Status:** in use since July 2026. It has produced tailored resumes for 12 real applications, and cover letters for some of them. Personal data never leaves your machine.

---

## What it does for you

- **Saves time:** one master resume, tailored PDFs in seconds (not hours re-editing)
- **Matches the job:** semantic matching finds your strongest experience for each description, ranked by relevance and how recent it is
- **Writes cover letters** that tell your story, not generic templates — the strongest experience becomes the opening paragraph
- **Guarantees one page:** your resume always fits, no matter how much content is strong (the render engine scales automatically)
- **Keeps everything private:** your master, every tailored output, and all your research lives only on your machine

---

## See it work

```bash
$ /tailor "https://example.com/jobs/senior-engineer"
Fetching job description...
Researching company...
Parsing job requirements...
Scoring your experience...
Generating tailored resume...
Rendering to PDF...
Writing cover letter...

✓ Application package ready
  research.md → company overview, tech stack, key contacts
  resume.pdf → 1 page, auto-scaled to 13pt–8.5pt
  cover-letter.pdf → cover letter with company research

$ ls -la ~/.claude/resume/tailored/example-company-2026-12-15/
resume.md         1.2 KB
resume.pdf        85 KB
cover-letter.md   2.1 KB
cover-letter.pdf  92 KB
research.md       3.8 KB
```

---

## How it works

1. **Fetches the job description** (URL or pasted text); handles JavaScript-rendered pages (Next.js sites like Dayforce)
2. **Researches the company**: mission, culture, tech stack, recent news, contacts
3. **Extracts semantic concepts** from the job description — ideas and responsibility types, not just keywords
4. **Scores your experience** on relevance (0–1) and recency (0–1), combined as `relevance × 0.7 + recency × 0.3`
5. **Curates by score**: required sections (Experience, Projects, Summary, Education) get the strongest matches; optional sections (Skills, Training, Achievements) only appear if genuinely strong
6. **Renders to PDF** with automatic column-fit scaling — your resume stays exactly one page while text size adjusts from 13pt down to 8.5pt as needed; works on dark backgrounds with system fonts
7. **Writes the cover letter** grounded in company research and your actual words — no "I am writing to apply for..." openers

Years-of-experience requirements in the job description are ignored entirely.

## Commands

| Command | What it does |
|---|---|
| `/tailor [url]` | Tailored 1-page resume from a job description URL or pasted text |
| `/tailor [url] --cover-letter` | Tailored resume + cover letter |
| `/add-to-master "..."` | Add a new experience, project, cert, or skill in natural language |
| `/merge-resume [path]` | Merge an uploaded resume file into your master (union rule — never deletes) |
| `/parse-transcript [path]` | Extract skills and domain knowledge from an academic transcript |

---

## Setup

### 1. Install system dependency (macOS)

The PDF renderer (WeasyPrint) needs Pango from Homebrew:

```bash
brew install pango
```

### 2. Install Python dependencies

```bash
~/.agents/venv/bin/pip install weasyprint markdown-it-py pdfminer.six python-docx requests beautifulsoup4
```

### 3. Create your master resume

```bash
mkdir -p ~/.claude/resume
```

Create `~/.claude/resume/master.md` with this frontmatter:

```yaml
---
name: Your Name
title: Your Default Title
email: you@example.com
phone: (000) 000-0000
location: City, State
linkedin: https://linkedin.com/in/yourhandle
github: https://github.com/YourHandle
portfolio: https://yoursite.com
citizenship: U.S. Citizen
---
```

Then add your full experience, projects, skills, education, certs, and achievements — no length limit. This is your single source of truth.

### 4. Wire the skill (Claude Code)

Add to your `~/.claude/CLAUDE.md` skill routing table:

```
| `resume-tailor` | `/tailor`, `/add-to-master`, `/merge-resume`, `/parse-transcript` |
```

---

## Technical details

**PDF rendering:** WeasyPrint with system fonts. The font-face issue: broken `@font-face` rules silently render all bold and italic as plain text — this is worked around with explicit system-font directives. The two-column header and consistent dividers are part of the HTML template.

**Automatic page-fit:** The renderer uses a bidirectional scaling mechanism: scale 13pt down to 8.5pt while monitoring content height; if it overflows one page, reduce by 0.25pt and retry. This keeps your resume exactly one page while keeping text legible.

**Job description parsing:** Job sites that render with JavaScript (Dayforce, Next.js-based boards) have job data embedded in the page HTML; they're parsed directly. Workday pages still require manual paste because they're heavily obfuscated.

**Scoring formula:** `relevance × 0.7 + recency × 0.3` means your most relevant experience wins, but recently-acquired skills that are less relevant still appear if they're strong enough.

---

## Output

Each application generates a complete package at `~/.claude/resume/tailored/[company]-[YYYY-MM-DD]/`:

```
research.md        — company, role, and contact research
resume.md          — tailored 1-page resume (Markdown)
resume.pdf         — tailored 1-page resume (PDF)
cover-letter.md    — tailored cover letter (Markdown, if requested)
cover-letter.pdf   — tailored cover letter (PDF, if requested)
```

---

## Privacy boundary

| Location | Public? | Personal data? |
|---|---|---|
| This repo (`~/.agents/skills/resume-tailor/`) | Yes | No |
| `~/.claude/resume/master.md` | No — local only | Yes |
| `~/.claude/resume/tailored/` | No — local only | Yes |

**Public code, private data:** This repository is a public skill with no hardcoded personal information. All personal data (your master resume, every tailored version, company research, and cover letters) lives only on your machine, in `~/.claude/resume/`. Scripts use `Path.home()` to locate files, so they work for every user independently. See [ADR 0071](../../docs/adr/0071-public-engine-private-instance.md) and [ADR 0072](../../docs/adr/0072-paid-add-ons-live-in-private-repos.md) for the design decision.

---

## Tech stack

| Component | Library |
|---|---|
| PDF rendering | [WeasyPrint](https://weasyprint.org/) |
| Markdown → HTML | [markdown-it-py](https://github.com/executablebooks/markdown-it-py) |
| PDF extraction | [pdfminer.six](https://github.com/pdfminer/pdfminer.six) |
| DOCX extraction | [python-docx](https://python-docx.readthedocs.io/) |
| URL fetching | [requests](https://docs.python-requests.org/) + [BeautifulSoup4](https://www.crummy.com/software/BeautifulSoup/) |
| Runtime | `~/.agents/venv/bin/python` (shared with [MARVIN](https://github.com/G-Eskayo/marvin)) |

---

## Contributing & License

This skill is part of [MARVIN](https://github.com/G-Eskayo/marvin). Contributions to the MARVIN project follow the standard GitHub flow; design decisions are documented in [`docs/adr/`](../../docs/adr/). Licensed under [Apache 2.0](../../LICENSE).

## Related

- **[MARVIN](https://github.com/G-Eskayo/marvin)** — Memory-Augmented AI Skill Layer for Claude Code. Resume Tailor is installed as a MARVIN skill and uses the shared venv.
