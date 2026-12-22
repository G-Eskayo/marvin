#!/usr/bin/env python3
"""The morning brief (marvin#306): one short start-of-day brief instead of two digests and a checklist.

North star 3 (raise the human experience): what needs a decision first, what happened overnight, today's deadlines
and top tickets, one idea from each digest, and a factual note when the night ran late. It coaches; it doesn't
nag. Built from what MARVIN already knows (Health, the launch log, the digests, GitHub over REST), so it costs no
model run: north star 1.

Written to ~/.claude/briefs/<day>.md (private, synced) after the digests, and shown by the session-start report.
Showing it marks it read (<day>.read), which is how the output contracts know the brief, and through it the
digests, were consumed.

Deadlines merge three sources: hand-built catalog overrides (legacy `due`/`dueHard` and new `milestones` list),
SBIR/STTR topics from the DoD monitor, and a future compliance/deadline stream. SBIR items use "target" labels
(pre-release, opens, Q&A ends, closes) rather than repo names, since they don't belong to a single project.

    morning_brief.py build   # write today's brief (scheduled after the digests)
    morning_brief.py show    # print it and mark it read
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import requests
except ImportError:
    requests = None

CLAUDE = Path.home() / ".claude"
_QUARANTINE_MARKER = "_Quarantined by safety-monitor"
BRIEFS = CLAUDE / "briefs"
HEALTH_STATUS = CLAUDE / "logs" / "health-status.json"
OVERRIDES = CLAUDE / "catalog" / "overrides.json"
REPOS = ("G-Eskayo/marvin", "G-Eskayo/clarity-captions", "G-Eskayo/marvin-mobile")
DEADLINE_HORIZON_DAYS = 45
LATE_HOUR = 23  # local time; a session still active after this counts as a late night


# ── sources (each is a small reader; gather() tolerates any of them failing) ──────────────────────────────────

def _gh(path: str):
    out = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise OSError(out.stderr.strip()[:200] or "gh failed")
    return json.loads(out.stdout)


def _open_prs() -> list[dict]:
    """Open PRs, one GraphQL call for all REPOS. A PR whose owner decisions are in and not yet acted on is marked
    waiting_on_marvin (marvin#607): it is MARVIN's move, so it is not listed under "Needs you"."""
    import owner_decisions
    now = datetime.now(timezone.utc)
    data = owner_decisions.fetch(REPOS)
    if data is None:
        raise OSError("gh failed")
    waiting = {(s["repo"], s["number"]): s for s in owner_decisions.statuses(data, now, owner_decisions.grace_hours())
               if not s["addressed_by"]}
    out = []
    for p in data["prs"]:
        s = waiting.get((p["repo"], p["number"]))
        out.append({"number": p["number"], "title": p["title"], "repo": p["repo"].split("/")[1],
                    "waiting_on_marvin": bool(s), "question": bool(s and s["question"])})
    return out


def _red_checks() -> list[dict]:
    import stamped
    copy = stamped.read(HEALTH_STATUS)
    if copy.missing:
        raise OSError(f"no readable {HEALTH_STATUS.name}")  # the caller's existing "couldn't read Health" path
    return [c for c in copy.value.get("checks", []) if c.get("severity") == "red"]


def _human_tickets() -> list[dict]:
    out = []
    for repo in REPOS:
        out += [{"number": i["number"], "title": i["title"], "repo": repo.split("/")[1]}
                for i in _gh(f"repos/{repo}/issues?labels=ready-for-human&state=open&per_page=50") if "pull_request" not in i]
    return out


def _launches(now: datetime) -> list[dict]:
    import marvin_launcher
    since = now - timedelta(days=1)
    out = []
    for line in (marvin_launcher.LAUNCH_LOG.read_text().splitlines() if marvin_launcher.LAUNCH_LOG.exists() else []):
        try:
            rec = json.loads(line)
            if datetime.fromisoformat(rec["at"]) >= since:
                out.append(rec)
        except (json.JSONDecodeError, KeyError, ValueError):
            continue
    return out


def _merged(now: datetime) -> list[dict]:
    since = now - timedelta(days=1)
    out = []
    for repo in REPOS:
        for p in _gh(f"repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=30"):
            if p.get("merged_at") and datetime.fromisoformat(p["merged_at"].replace("Z", "+00:00")) >= since:
                out.append({"number": p["number"], "title": p["title"], "repo": repo.split("/")[1]})
    return out


def _days_until(date: str, now: datetime) -> int:
    """Calendar days, as a person counts them: from Friday the 9th to the 25th is 16 days."""
    return (datetime.fromisoformat(date).date() - now.astimezone().date()).days


def _override_deadlines() -> list[dict]:
    """Catalog overrides: legacy due/dueHard plus new milestones list. Each malformed entry skipped individually."""
    try:
        data = json.loads(OVERRIDES.read_text()) if OVERRIDES.exists() else {}
    except (OSError, json.JSONDecodeError):
        return []
    out = []
    for project, o in data.items():
        if not isinstance(o, dict):
            continue
        if o.get("due"):
            try:
                datetime.fromisoformat(o["due"])
                out.append({"project": project, "date": o["due"], "hard": bool(o.get("dueHard")), "source": "override"})
            except (ValueError, TypeError, KeyError):
                continue
        milestones = o.get("milestones")
        if isinstance(milestones, list):
            for m in milestones:
                if not isinstance(m, dict):
                    continue
                try:
                    datetime.fromisoformat(m["date"])
                    out.append({"project": project, "date": m["date"], "hard": bool(m.get("hard")),
                               "milestone": m.get("name"), "source": "override"})
                except (ValueError, TypeError, KeyError):
                    continue
    return out


# sbir_monitor's date keys, as the brief says them. A key not listed here is shown as it is.
SBIR_LABELS = {"pre_release": "pre-release", "opens": "opens", "qa_ends": "Q&A ends", "closes": "closes"}


def _sbir_topic_deadlines() -> list[dict]:
    """SBIR/STTR topics from DoD monitor: one row per present date for each matched topic."""
    try:
        ENGINE = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(ENGINE / "skills" / "research-colony" / "scripts"))
        import sbir_monitor
        state = sbir_monitor.load_state()
    except Exception:
        return []

    out = []
    for tid, entry in state.items():
        if not isinstance(entry, dict) or not entry.get("matched") or not entry.get("listed"):
            continue
        rec = entry.get("record")
        if not isinstance(rec, dict):
            continue
        dates_dict = rec.get("dates")
        if not isinstance(dates_dict, dict):
            continue
        for key, date in dates_dict.items():
            if date:
                try:
                    datetime.fromisoformat(date)
                    out.append({"project": rec.get("code", "SBIR"), "date": date, "hard": key == "closes",
                               "milestone": SBIR_LABELS.get(key, key), "source": "sbir"})
                except (ValueError, TypeError):
                    continue
    return out


def _deadlines(now: datetime) -> list[dict]:
    """Merge override and SBIR deadlines, apply horizon filter."""
    all_deadlines = []
    try:
        all_deadlines.extend(_override_deadlines())
    except Exception:  # noqa: BLE001
        pass
    try:
        all_deadlines.extend(_sbir_topic_deadlines())
    except Exception:  # noqa: BLE001
        pass
    out = []
    for d in all_deadlines:
        days = _days_until(d["date"], now)
        if 0 <= days <= DEADLINE_HORIZON_DAYS:
            out.append(d)
    return sorted(out, key=lambda d: d["date"])


def _top_tickets() -> list[dict]:
    out = []
    for repo in REPOS:
        for label in ("priority:p0", "priority:p1"):
            out += [{"repo": repo.split("/")[1], "number": i["number"], "title": i["title"], "priority": label[-2:]}
                    for i in _gh(f"repos/{repo}/issues?labels={label}&state=open&per_page=20") if "pull_request" not in i]
    return sorted(out, key=lambda t: t["priority"])[:6]


def _is_mini() -> bool:
    """Check if running on the primary machine (Mini). Wraps scanner_role.is_primary(),
    catches any exception, returns False."""
    try:
        import scanner_role
        import machine_profile
        return scanner_role.is_primary(machine_profile.registry_id())
    except Exception:
        return False


def _read_text(path: Path) -> str | None:
    """Safe file read: returns file content, or None on missing/OSError/UnicodeDecodeError."""
    try:
        return path.read_text()
    except (OSError, UnicodeDecodeError):
        return None


def _digest_texts(dirpath: Path, day: str) -> list[str]:
    """Read digest files for the given day: appends local {day}-merged.md, then remote fallback
    (unless on Mini), then local {day}.md. Skips any text containing the quarantine marker.
    Returns non-None, non-empty strings only."""
    import brief_fallback
    result = []

    merged_path = dirpath / f"{day}-merged.md"
    merged_text = _read_text(merged_path)
    if merged_text and merged_text.strip() and _QUARANTINE_MARKER not in merged_text:
        result.append(merged_text)

    if not _is_mini():
        remote_path = brief_fallback._infer_remote_path(dirpath / f"{day}.md")
        remote_text = brief_fallback.read_remote(remote_path)
        if remote_text and remote_text.strip() and _QUARANTINE_MARKER not in remote_text:
            result.append(remote_text)

    local_path = dirpath / f"{day}.md"
    local_text = _read_text(local_path)
    if local_text and local_text.strip() and _QUARANTINE_MARKER not in local_text:
        result.append(local_text)

    return result


_ITEM_PREFIX_RE = re.compile(r"^(\s*[-*]|\s*\d+\.)\s+")
_BOLD_ITEM_RE = re.compile(r"^\s*\*\*(.+?)\*\*:?\s*")
_LOOKS_LIKE_ITEM_RE = re.compile(r"^(\s*[-*]|\s*\d+\.|\s*\*\*)")


def _first_item(paragraph: str) -> str | None:
    """Extract the first item from a paragraph, tolerating bullet/number prefixes and bold titles.
    Returns the item text without prefix but keeping bold title as plain text, or None if not an item."""
    if not paragraph or not _LOOKS_LIKE_ITEM_RE.match(paragraph):
        return None

    text = paragraph.strip()

    text = _ITEM_PREFIX_RE.sub("", text, count=1)

    m = _BOLD_ITEM_RE.match(text)
    if m:
        bold_title = m.group(1)
        rest = text[m.end():].strip()
        text = (bold_title + ": " + rest) if rest else bold_title

    return text if text else None


_RESEARCH_SECTIONS = ("Directly Relevant", "Lateral Finds", "Tools & Repos")


def _research_item(text: str) -> str | None:
    """Find the first research item in text, scanning each research section heading.
    Looks for items (bullet, number, or bold prefix) in lines/paragraphs under the section headings."""
    for section in _RESEARCH_SECTIONS:
        m = re.search(rf"^## {re.escape(section)}\s*$\n+(.+?)(?:\n## |\Z)", text, re.M | re.S)
        if not m:
            continue
        section_body = m.group(1)
        for paragraph in re.split(r"\n\n+", section_body):
            for line in paragraph.split("\n"):
                if item := _first_item(line):
                    return item
    return None


def _first_paragraph(path: Path, heading: str | None) -> str | None:
    if not path.exists():
        return None
    text = path.read_text()
    if heading:
        m = re.search(rf"^## {re.escape(heading)}\s*$\n+(.+?)(?:\n\n|\n##|\Z)", text, re.M | re.S)
    else:
        m = re.search(r"^\*\*(.+?)\*\*:?\s*(.+?)(?:\n\n|\Z)", text, re.M | re.S)
        return f"{m.group(1)}: {m.group(2).split('. ')[0].strip()}." if m else None
    return m.group(1).strip() if m else None


def _digest_idea(now: datetime) -> str | None:
    day = now.astimezone().strftime("%Y-%m-%d")
    for name in (f"{day}-merged.md", f"{day}.md"):
        idea = _first_paragraph(CLAUDE / "daily-digest" / name, "Compounding Move")
        if idea:
            return idea
    return None


def _research_idea(now: datetime) -> str | None:
    day = now.astimezone().strftime("%Y-%m-%d")
    for text in _digest_texts(CLAUDE / "research-digest", day):
        if item := _research_item(text):
            return item
    return None


def _late_night(now: datetime) -> str | None:
    """The latest time an interactive session was active last night, if it was after LATE_HOUR."""
    import tool_usage as tu
    local_now = now.astimezone()
    start = (local_now - timedelta(days=1)).replace(hour=LATE_HOUR, minute=0, second=0, microsecond=0)
    end = local_now.replace(hour=5, minute=0, second=0, microsecond=0)
    latest = None
    for f in tu.find_transcripts(tu.TRANSCRIPTS, window_days=1, now=now):
        for line in f.read_text(errors="ignore").splitlines()[-400:]:
            if '"entrypoint":"cli"' not in line.replace(" ", ""):
                continue
            m = re.search(r'"timestamp"\s*:\s*"([^"]+)"', line)
            when = tu._parse_ts(m.group(1)).astimezone() if m and tu._parse_ts(m.group(1)) else None
            if when and start <= when <= end and (latest is None or when > latest):
                latest = when
    return latest.strftime("%H:%M") if latest else None


def _auto_merge_report() -> str | None:
    """Auto-merge's shadow report line once it is ready (ADR 0064, #341), else None."""
    import auto_merge_shadow
    return auto_merge_shadow.report_line_anywhere()


def _regressions(now: datetime) -> list[dict]:
    """Solved problems that came back in the last day: fixed by MARVIN itself, or waiting on you (incident_ladder)."""
    import incident_ladder
    lines = incident_ladder.brief_lines(now=now)
    try:
        import auto_merge_regression  # what rung 3's auto-merge would have done, while it shadows
        shadow = auto_merge_regression.report()["line"]
    except Exception:  # noqa: BLE001 -- the ladder's own lines still show
        shadow = None
    return lines + ([{"kind": "needs-you", "line": shadow}] if shadow else [])


def _local_day_bounds(now: datetime) -> tuple[datetime, datetime]:
    """Local midnight today and tomorrow, each placed by the local zone's own rules (a DST day is 23 or 25 hours)."""
    day = now.astimezone().date()
    return (datetime.combine(day, datetime.min.time()).astimezone(),
            datetime.combine(day + timedelta(days=1), datetime.min.time()).astimezone())


def _osascript(cmd: list[str]) -> str:
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    if out.returncode != 0:
        raise OSError(out.stderr.strip()[:200] or "osascript failed")
    return out.stdout


def _titles(stdout: str) -> list[dict]:
    """Titles separated by ASCII 30 (titles can hold commas), capped at 10."""
    return [{"title": t.strip()} for t in stdout.strip().split("\x1e") if t.strip()][:10]


def _calendar_events(now: datetime) -> list[dict]:
    """Today's calendar events, earliest first, capped at 10.

    EventKit's date-range query expands recurring events into today's occurrences; Calendar's AppleScript `whose
    start date` only matches a series' first date, so it missed every standup and weekly 1:1. The script checks
    access and never asks for it: a headless Mac can't answer a prompt, so no grant is a named gap in the brief."""
    start, end = _local_day_bounds(now)
    script = f'''
ObjC.import("EventKit");
function run() {{
    const status = $.EKEventStore.authorizationStatusForEntityType(0);
    if (status !== 3) throw new Error("Calendar access not granted to osascript (status " + status + ")");
    const store = $.EKEventStore.alloc.init;
    const calendars = store.calendarsForEntityType(0);
    const predicate = store.predicateForEventsWithStartDateEndDateCalendars(
        $.NSDate.dateWithTimeIntervalSince1970({int(start.timestamp())}),
        $.NSDate.dateWithTimeIntervalSince1970({int(end.timestamp())}), calendars);
    const events = store.eventsMatchingPredicate(predicate).sortedArrayUsingSelector("compareStartDateWithEvent:");
    const titles = [];
    for (let i = 0; i < events.count; i++) {{
        const title = ObjC.unwrap(events.objectAtIndex(i).title);
        if (title) titles.push(title);
    }}
    return titles.join(String.fromCharCode(30));
}}
'''
    return _titles(_osascript(["osascript", "-l", "JavaScript", "-e", script]))


def _reminders(now: datetime) -> list[dict]:
    """Incomplete reminders due today, capped at 10. Reminders filters each list itself (one `whose` call per list):
    reading every reminder's due date one Apple Event at a time ran past the 10s timeout."""
    day = now.astimezone().date()
    script = f'''
tell application "Reminders"
    set today_date to current date
    set year of today_date to {day.year}
    set month of today_date to {day.month}
    set day of today_date to {day.day}
    set time of today_date to 0
    set tomorrow_date to today_date + 1 * days
    set reminder_list to {{}}
    repeat with l in lists
        try
            set reminder_list to reminder_list & (name of every reminder of l whose completed is false and due date ≥ today_date and due date < tomorrow_date)
        end try
    end repeat
    set AppleScript's text item delimiters to (ASCII character 30)
    set joined to reminder_list as text
    set AppleScript's text item delimiters to ""
    return joined
end tell
'''
    return _titles(_osascript(["osascript", "-e", script]))


def _weather(now: datetime) -> dict | None:
    """One-line weather summary from weather.gov. Returns None if unavailable."""
    if requests is None:
        raise OSError("requests not available")

    try:
        # Get user's location via IP geolocation (weather.gov points API)
        resp = requests.get("https://api.weather.gov/points/40.1672,-105.1019", timeout=5,
                           headers={"User-Agent": "MARVIN morning-brief"})
        if resp.status_code != 200:
            raise OSError(f"weather.gov failed: {resp.status_code}")

        data = resp.json()
        forecast_url = data.get("properties", {}).get("forecast")
        if not forecast_url:
            raise OSError("no forecast URL")

        resp = requests.get(forecast_url, timeout=5, headers={"User-Agent": "MARVIN morning-brief"})
        if resp.status_code != 200:
            raise OSError(f"forecast failed: {resp.status_code}")

        forecast_data = resp.json()
        periods = forecast_data.get("properties", {}).get("periods", [])
        if not periods:
            raise OSError("no periods in forecast")

        period = periods[0]
        summary = f"{period.get('shortForecast', 'unknown')}, {period.get('temperature', '?')}°"
        return {"summary": summary}
    except Exception as exc:
        raise OSError(f"weather query failed: {str(exc)[:100]}")


def _revisited(now: datetime) -> list[dict]:
    """Tickets returned from hold in the last day (revisit agent)."""
    import ticket_agents
    since = now - timedelta(days=1)
    out = []
    for line in (ticket_agents.AUDIT_PATH.read_text().splitlines() if ticket_agents.AUDIT_PATH.exists() else []):
        try:
            rec = json.loads(line)
            if (rec.get("agent") == "revisit" and rec.get("op") == "remove_label" and rec.get("arg") == "hold" and
                rec.get("status") == "applied" and datetime.fromisoformat(rec["at"]) >= since):
                out.append({"number": rec["number"], "title": rec.get("title", ""), "repo": rec.get("repo", "G-Eskayo/marvin")})
        except (json.JSONDecodeError, KeyError, ValueError):
            continue
    return out


def _conflicts(now: datetime) -> dict | None:
    """Today's open PRs conflicting with main, recorded once a day, with the last earlier day's (marvin#1678)."""
    import purpose_metrics
    return purpose_metrics.record_conflicting(now=now)


def _conflict_line(c: dict | None) -> str | None:
    if not c or not isinstance(c.get("today"), dict):
        return None
    t, p = c["today"], c.get("previous")
    line = f"- Open PRs that conflict with main: {t['conflicting']} of {t['open']}"
    if p:
        d = t["conflicting"] - p["conflicting"]
        move = f"↓ {-d}" if d < 0 else f"↑ {d}" if d > 0 else "no change"
        line += f" ({move} since {c.get('previous_day')}; lower is better)"
    if t.get("unknown"):
        line += f"; {t['unknown']} not yet checked by GitHub"
    return line


def default_sources(now: datetime) -> dict[str, Callable]:
    return {"open_prs": _open_prs, "red_checks": _red_checks, "human_tickets": _human_tickets,
            "launches": lambda: _launches(now), "merged": lambda: _merged(now), "revisited": lambda: _revisited(now),
            "deadlines": lambda: _deadlines(now), "top_tickets": _top_tickets, "digest_idea": lambda: _digest_idea(now),
            "research_idea": lambda: _research_idea(now), "late_night": lambda: _late_night(now),
            "auto_merge": _auto_merge_report, "regressions": lambda: _regressions(now),
            "conflicts": lambda: _conflicts(now),
            "calendar_events": lambda: _calendar_events(now), "reminders": lambda: _reminders(now),
            "weather": lambda: _weather(now)}


_SOURCE_NAMES = {"open_prs": "open PRs", "red_checks": "Health", "human_tickets": "tickets waiting on you",
                 "launches": "the launch log", "merged": "merged PRs", "revisited": "the revisit agent",
                 "deadlines": "deadlines", "top_tickets": "top tickets", "digest_idea": "the daily digest",
                 "research_idea": "the research digest", "late_night": "last night's sessions", "auto_merge": "auto-merge's shadow report",
                 "regressions": "the incident ladder", "conflicts": "the PR cache (open PRs conflicting with main)",
                 "calendar_events": "Calendar", "reminders": "Reminders", "weather": "weather"}


def gather(now: datetime, sources: dict[str, Callable] | None = None) -> dict:
    sources = sources or default_sources(now)
    data, missing = {}, []
    for key, read in sources.items():
        try:
            data[key] = read()
        except Exception as exc:  # noqa: BLE001 -- a brief with a named gap beats no brief
            data[key] = None
            missing.append(f"couldn't read {_SOURCE_NAMES.get(key, key)} ({str(exc)[:80]})")
    data["missing"] = missing
    return data


def _ref(item: dict, pr: bool = False) -> str:
    repo = f"{item['repo']} " if item.get("repo") and item["repo"] != "marvin" else ""
    return f"{repo}{'PR ' if pr else ''}#{item['number']} {item['title']}"


def render_spoken(brief: dict, now: datetime) -> str:
    """Plain-text spoken version of the brief. Strips Markdown, caps at 5 lines."""
    def strip_markdown(text: str) -> str:
        """Remove Markdown syntax and URLs from text."""
        if not text:
            return ""
        # Remove URLs
        text = re.sub(r'https?://[^\s]+', '', text)
        # Remove Markdown formatting
        text = re.sub(r'[*_`#~\[\]()]+', '', text)
        return text.strip()

    lines = []

    # Weather first if available
    if brief.get("weather") and isinstance(brief["weather"], dict):
        summary = brief["weather"].get("summary")
        if summary and len(lines) < 5:
            lines.append(strip_markdown(summary))

    # Ordered sections
    for section_data in [
        brief.get("open_prs"),
        brief.get("red_checks"),
        brief.get("human_tickets"),
        brief.get("launches"),
        brief.get("merged"),
        brief.get("revisited"),
        brief.get("calendar_events"),
        brief.get("reminders"),
        brief.get("deadlines"),
        brief.get("top_tickets"),
    ]:
        if len(lines) >= 5:
            break
        if section_data:
            if isinstance(section_data, list) and section_data:
                item = section_data[0]
                if isinstance(item, dict):
                    # Try to get a readable title
                    title = item.get("title") or item.get("summary")
                    if title:
                        lines.append(strip_markdown(title))
            elif isinstance(section_data, dict):
                summary = section_data.get("summary")
                if summary:
                    lines.append(strip_markdown(summary))

    return "\n".join(lines)


def render(brief: dict, now: datetime) -> str:
    day = now.astimezone().strftime("%A %Y-%m-%d")
    lines = [f"# Morning brief, {day}", ""]
    needs = [f"- {brief['auto_merge']}"] if brief.get("auto_merge") else []
    prs = brief.get("open_prs") or []
    needs += [f"- Review {_ref(p, pr=True)}" for p in prs if not p.get("waiting_on_marvin")]
    needs += [f"- {c['label']}: {c['detail']}" for c in brief.get("red_checks") or []]
    needs += [f"- Your task: {_ref(t)}" for t in brief.get("human_tickets") or []]
    regressions = brief.get("regressions") or []
    needs += [f"- {r['line']}" for r in regressions if r.get("kind") == "needs-you"]
    lines += ["## Needs you", "", *(needs or ["- Nothing is waiting on you."]), ""]
    marvin = [f"- {_ref(p, pr=True)}: your decisions are in{' and you asked a question' if p.get('question') else ''}"
              for p in prs if p.get("waiting_on_marvin")]
    if marvin:
        lines += ["## Waiting on MARVIN", "", *marvin, ""]

    runs = brief.get("launches") or []
    merged = brief.get("merged") or []
    revisited = brief.get("revisited") or []
    overnight = []
    if runs:
        by_kind: dict[str, int] = {}
        for r in runs:
            by_kind[r.get("kind", "?")] = by_kind.get(r.get("kind", "?"), 0) + 1
        cost = sum(r.get("cost_usd") or 0 for r in runs)
        overnight.append(f"- {len(runs)} model runs (" + ", ".join(f"{n} {k}" for k, n in sorted(by_kind.items()))
                         + f"), ${cost:.2f}")
    overnight += [f"- Merged {_ref(p, pr=True)}" for p in merged]
    overnight += [f"- Returned from hold: {_ref(t)}" for t in revisited]
    overnight += [f"- {r['line']}" for r in regressions if r.get("kind") != "needs-you"]
    lines += ["## Overnight", "", *(overnight or ["- Quiet: no model runs or merges in the last day."]), ""]

    your_day = []
    if brief.get("weather") and isinstance(brief["weather"], dict):
        your_day.append(f"- Weather: {brief['weather'].get('summary', 'unknown')}")
    events = brief.get("calendar_events") or []
    your_day += [f"- {e['title']}" for e in events[:5]]
    if len(events) > 5:
        your_day.append(f"- +{len(events) - 5} more events")
    reminders = brief.get("reminders") or []
    your_day += [f"- Reminder: {r['title']}" for r in reminders[:5]]
    if len(reminders) > 5:
        your_day.append(f"- +{len(reminders) - 5} more reminders")
    lines += ["## Your day", "", *(your_day or ["- No events, reminders, or weather alerts."]), ""]

    today = []
    for d in brief.get("deadlines") or []:
        days = _days_until(d["date"], now)
        milestone = d.get("milestone")
        label = f"{d['project']} — {milestone}" if milestone else d['project']
        today.append(f"- {label}: {days} days ({d['date']}{', hard deadline' if d['hard'] else ''})")
    today += [f"- {t['priority']}: {_ref(t)}" for t in brief.get("top_tickets") or []]
    conflict = _conflict_line(brief.get("conflicts"))
    today += [conflict] if conflict else []
    lines += ["## Today", "", *(today or ["- No deadlines close and nothing marked p0/p1."]), ""]

    ideas = [f"- **Compounding move:** {brief['digest_idea']}"] if brief.get("digest_idea") else []
    ideas += [f"- **From research:** {brief['research_idea']}"] if brief.get("research_idea") else []
    if ideas:
        lines += ["## One idea each", "", *ideas, ""]

    if brief.get("late_night"):
        lines += ["## Balance", "",
                  f"- Last night's last session was still going at {brief['late_night']}. Today's list above is what "
                  "matters; the rest can wait for tomorrow.", ""]
    if brief.get("missing"):
        lines += ["## Gaps", "", *[f"- {m}" for m in brief["missing"]], ""]
    return "\n".join(lines).rstrip() + "\n"


# ── files and consumption ──────────────────────────────────────────────────────────────────────────────────────

def _day(now: datetime) -> str:
    return now.astimezone().strftime("%Y-%m-%d")


def _push_claude(run: Callable | None = None) -> None:
    """Push ~/.claude sync state. Runs detached (Popen, no wait) in production. Swallows all exceptions including timeouts."""
    venv_python = Path.home() / ".agents" / "venv" / "bin" / "python"
    code_sync = Path.home() / ".agents" / "lib" / "code_sync.py"
    try:
        if run is None:
            # Production: fire and forget with Popen
            subprocess.Popen([str(venv_python), str(code_sync), "push", str(CLAUDE)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            # Testing: synchronous for verification
            run([str(venv_python), str(code_sync), "push", str(CLAUDE)], timeout=60, capture_output=True)
    except Exception:  # noqa: BLE001
        pass


def write(now: datetime | None = None, sources: dict[str, Callable] | None = None, builder_reason: str = "primary") -> Path:
    now = now or datetime.now(timezone.utc)
    BRIEFS.mkdir(parents=True, exist_ok=True)
    path = BRIEFS / f"{_day(now)}.md"

    # Idempotent: don't overwrite an existing brief for today
    if path.exists():
        return path

    brief = gather(now, sources)
    path.write_text(render(brief, now))

    # Write sidecar tracking which machine built it
    import machine_profile
    label = machine_profile.machine_label()
    sidecar_path = BRIEFS / f"{_day(now)}.built-by"
    sidecar_path.write_text(f"{label}: {builder_reason}\n")

    # Write JSON sidecar with the brief data
    json_sidecar_path = BRIEFS / f"{_day(now)}.json"
    json_sidecar_path.write_text(json.dumps(brief, default=str))

    # Clean up old JSON sidecars to prevent unbounded growth (ADR 0065)
    cleanup_old_json_sidecars(days_to_keep=30, now=now)

    return path


def build(now: datetime | None = None, sources: dict[str, Callable] | None = None, run: Callable | None = None) -> Path:
    """Build the morning brief for today. Checks fallback gate before building."""
    import brief_fallback
    now = now or datetime.now(timezone.utc)
    brief_path = BRIEFS / f"{_day(now)}.md"
    uh, um = brief_fallback.usual_time("morning-brief")  # the primary plist's own schedule
    decision = brief_fallback.should_run(local_path=brief_path, usual_hour=uh, usual_minute=um)
    if not decision.should_build:
        print(f"[morning-brief] {decision.reason} — skipping", file=sys.stderr)
        return brief_path
    created_brief = not brief_path.exists()
    result = write(now, sources, builder_reason=decision.reason)
    if created_brief:
        _push_claude(run)
    return result


def show_today(now: datetime | None = None, run: Callable | None = None) -> str | None:
    now = now or datetime.now(timezone.utc)
    path = BRIEFS / f"{_day(now)}.md"
    if not path.exists():
        return None
    read_sidecar = BRIEFS / f"{_day(now)}.read"
    created_sidecar = not read_sidecar.exists()
    if created_sidecar:
        read_sidecar.write_text(now.isoformat())
        _push_claude(run)
    return path.read_text()


def speak_today(now: datetime | None = None) -> str | None:
    """Read and render the spoken version of today's brief from the JSON sidecar."""
    now = now or datetime.now(timezone.utc)
    json_path = BRIEFS / f"{_day(now)}.json"
    if not json_path.exists():
        return None
    try:
        brief = json.loads(json_path.read_text())
        return render_spoken(brief, now)
    except (json.JSONDecodeError, KeyError, ValueError):
        return None


def _dates(suffix: str) -> list[datetime]:
    return sorted(datetime.fromisoformat(p.stem).replace(tzinfo=timezone.utc)
                  for p in BRIEFS.glob(f"*{suffix}") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem))


def brief_dates() -> list[datetime]:
    return _dates(".md")


def read_dates() -> list[datetime]:
    return _dates(".read")


def builder_of(day: str) -> str | None:
    """Read the .built-by sidecar for a given day (YYYY-MM-DD format).
    Returns a string like "mac-mini: primary" or None if no sidecar exists."""
    sidecar_path = BRIEFS / f"{day}.built-by"
    if not sidecar_path.exists():
        return None
    try:
        return sidecar_path.read_text().strip()
    except Exception:
        return None


def cleanup_old_json_sidecars(days_to_keep: int = 30, now: datetime | None = None) -> None:
    """Remove JSON sidecars older than days_to_keep. Called by cleanup routines."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days_to_keep)
    if not BRIEFS.exists():
        return
    for json_file in BRIEFS.glob("*.json"):
        try:
            m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\.json", json_file.name)
            if m:
                file_date = datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc)
                if file_date < cutoff:
                    json_file.unlink()
        except Exception:
            pass


def main(argv: list[str], now: datetime | None = None) -> int:
    if argv == ["build"]:
        print(build())
    elif argv == ["show"]:
        print(show_today() or "No brief for today yet.")
    elif argv == ["speak"]:
        print(speak_today(now) or "No brief for today yet.")
    else:
        print("usage: morning_brief.py build | show | speak", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
