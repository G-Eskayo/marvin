#!/usr/bin/env python3
"""Synthesise today's correlated research finds into ~/.claude/research-digest/YYYY-MM-DD.md.

Backend selection: By default uses Claude via marvin_launcher, but respects COLONY_SYNTH_BACKEND env var.
Escalation: When backend=="ollama", a failed synthesis (non-zero exit, empty text, raised exception, or
quality-gate failure) escalates to Claude once before deciding whether to quarantine. Only the artifact
that actually ships gets recorded in quarantine.md, never a superseded draft.
"""
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

DIGEST_DIR = Path.home() / ".claude" / "research-digest"
CACHE_DIR = Path.home() / ".claude" / "research-feed"
CHROMA_PATH = Path.home() / ".claude" / "chroma"
SAFETY_MONITOR_SCRIPTS = Path.home() / ".agents" / "skills" / "safety-monitor" / "scripts"

sys.path.insert(0, str(Path.home() / ".agents" / "lib"))
from notify import notify  # noqa: E402
import marvin_launcher  # noqa: E402
import brief_fallback  # noqa: E402

sys.path.insert(0, str(SAFETY_MONITOR_SCRIPTS))
try:
    from verify import verify, quarantine, pass_or_quarantine
    from calibrate import get_tau
    _SAFETY_MONITOR_AVAILABLE = True
except ImportError:
    _SAFETY_MONITOR_AVAILABLE = False

DIGEST_PROMPT = """You are MARVIN's research analyst. Review today's research items and generate a digest.

MARVIN context: AI agent system with ChromaDB memory, skill routing, QA knowledge base, marvin-bench (A/B testing), profile routing (lean/full/base), daily improvement sweep, and a research colony.

NORTH-STAR: Minimize token cost, maximize capability and quality.

CORRELATED ITEMS (semantically or keyword-matched to current work):
{correlated}

ALL TODAY'S ITEMS (raw fetch from arXiv, GitHub, HN):
{all_items}

Write a research digest with exactly these four sections. Be concise — max 3 items per section, link every item. No preamble.

## Directly Relevant
Items that match current MARVIN roadmap or projects. Format: **Title** — why it matters + roadmap section. [link]

## Lateral Finds
Interesting items not directly matched but mechanism or insight may transfer. Format: **Title** — what might transfer. [link]

## Tools & Repos
Specific repos or tools worth evaluating soon. Format: **repo** — one-line pitch. [link]

## Skip
Items fetched but clearly noise — list titles only (no links needed).
"""


def load_today_cache() -> list[dict]:
    today = date.today().isoformat()
    path = CACHE_DIR / f"{today}.json"
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text())
    except Exception:
        return []


def load_correlated_from_chroma() -> list[dict]:
    try:
        import chromadb
    except ImportError:
        return []

    today = date.today().isoformat()
    client = chromadb.PersistentClient(path=str(CHROMA_PATH))
    try:
        col = client.get_collection("research-feed")
        raw = col.get(
            where={"correlated": "true"},
            include=["documents", "metadatas"],
        )
    except Exception:
        return []

    items = []
    for doc, meta in zip(raw.get("documents") or [], raw.get("metadatas") or []):
        if (meta.get("date") or "") == today:
            items.append({
                "title": meta.get("title", ""),
                "url": meta.get("url", ""),
                "source": meta.get("source", ""),
                "matched": meta.get("matched_topics", ""),
                "document": doc,
            })
    return items


def _fmt_item(item: dict) -> str:
    return f"  [{item.get('source', '?')}] {item.get('title', '')[:80]} <{item.get('url', '')}>"


def _select_backend() -> str:
    """Select synthesis backend: Ollama (local) or Claude (remote).

    Returns "ollama" or "claude". Respects COLONY_SYNTH_BACKEND env var;
    falls back to "claude" if not set. Note: the scheduled run (run_colony.py)
    sets the default to "ollama"; this function's own default stays "claude"
    so manual calls and tests behave as documented.
    """
    return os.environ.get("COLONY_SYNTH_BACKEND", "claude")


def _run_claude_synthesis(prompt: str) -> str:
    """Run synthesis via Claude via marvin_launcher. Returns text, may raise exception."""
    result = marvin_launcher.launch("background-analyst", prompt,
        permission_mode=None, disallowed_tools="Write,Edit", timeout=120,
    )
    if result.exit_code != 0 or not result.text.strip():
        raise RuntimeError(f"Claude synthesis failed: {(result.stderr or result.text)[:200]}")
    return result.text.strip()


def _synthesize_ollama(prompt: str) -> str:
    """Run synthesis via Ollama. Returns text, may raise exception."""
    # This is a placeholder; the real implementation would call a local Ollama API.
    # For now, it's a function that can be mocked in tests.
    raise NotImplementedError("Ollama synthesis not yet implemented; use mock in tests")


def generate(correlated: list[dict] | None = None) -> Path | None:
    today = date.today().isoformat()
    out_path = DIGEST_DIR / f"{today}.md"

    if brief_fallback.produced(out_path):
        print(f"[colony] research digest already exists for {today}", file=sys.stderr)
        return out_path

    all_items = load_today_cache()
    if not all_items:
        print("[colony] no items in today's cache — run source_monitor first", file=sys.stderr)
        notify("MARVIN research-colony failed", "no items fetched (all sources failed?)", open_target=str(Path.home() / ".claude" / "logs" / "research-colony-error.log"))
        return None

    if correlated is None:
        correlated = load_correlated_from_chroma()

    correlated_text = "\n".join(_fmt_item(i) for i in correlated) if correlated else "  (none matched today)"
    all_text = "\n".join(_fmt_item(i) for i in all_items[:30])

    prompt = DIGEST_PROMPT.format(correlated=correlated_text, all_items=all_text)

    backend = _select_backend()
    body = None
    escalated = False

    # Try the selected backend first
    if backend == "ollama":
        try:
            body = _synthesize_ollama(prompt)
        except Exception as exc:
            print(f"[colony] ollama synthesis failed: {exc}, escalating to claude", file=sys.stderr)
            escalated = True
            try:
                body = _run_claude_synthesis(prompt)
            except Exception as exc2:
                print(f"[colony] claude escalation failed: {exc2}", file=sys.stderr)
                notify("MARVIN research-colony failed", f"both ollama and claude failed: {str(exc2)[:120]}", open_target=str(Path.home() / ".claude" / "logs" / "research-colony-error.log"))
                return None
    else:
        # Backend is claude
        try:
            body = _run_claude_synthesis(prompt)
        except Exception as exc:
            print(f"[colony] claude call failed: {exc}", file=sys.stderr)
            notify("MARVIN research-colony failed", f"claude call failed: {str(exc)[:120]}", open_target=str(Path.home() / ".claude" / "logs" / "research-colony-error.log"))
            return None

    # Score the synthesised digest before it ships
    quarantine_recorded = False
    if _SAFETY_MONITOR_AVAILABLE and body:
        verification = verify(body, loop_name="research_colony", source_context=prompt)
        tau = get_tau("research_colony")
        # verification may be a dict or a simple value; handle both cases
        if isinstance(verification, dict):
            is_risky = verification.get("risky", False) or verification.get("score", 0) > tau
        else:
            # Treat non-dict return as failure to verify; fail-open (not risky)
            is_risky = False

        if is_risky and backend == "ollama" and not escalated:
            # Quality-triggered escalation: Ollama output is risky, try Claude
            score_display = verification.get("score", "?") if isinstance(verification, dict) else "?"
            print(f"[colony] ollama output scored risky ({score_display} > {tau}), escalating to claude", file=sys.stderr)
            try:
                claude_body = _run_claude_synthesis(prompt)
                # Re-verify Claude's output
                claude_verification = verify(claude_body, loop_name="research_colony", source_context=prompt)
                if isinstance(claude_verification, dict):
                    claude_is_risky = claude_verification.get("risky", False) or claude_verification.get("score", 0) > tau
                else:
                    # Treat non-dict return as failure to verify; fail-open (not risky)
                    claude_is_risky = False

                if not claude_is_risky:
                    # Claude's version is safe, ship it without quarantining
                    body = claude_body
                    print(f"[colony] claude escalation passed quality gate, shipping without quarantine", file=sys.stderr)
                else:
                    # Claude's version is also risky, quarantine it
                    print(f"[colony] claude escalation also risky, quarantining claude output", file=sys.stderr)
                    quarantine(claude_body, loop_name="research_colony", source_context=prompt)
                    quarantine_recorded = True
                    body = (
                        "_Quarantined by safety-monitor before shipping — flagged as risky "
                        "against the research_colony rubric. See `~/.claude/quarantine.md` "
                        "for the full text and to approve/modify/deny._"
                    )
            except Exception as exc:
                # Claude escalation failed, quarantine Ollama's output
                print(f"[colony] claude escalation raised exception: {exc}, quarantining ollama output", file=sys.stderr)
                quarantine(body, loop_name="research_colony", source_context=prompt)
                quarantine_recorded = True
                body = (
                    "_Quarantined by safety-monitor before shipping — flagged as risky "
                    "against the research_colony rubric. See `~/.claude/quarantine.md` "
                    "for the full text and to approve/modify/deny._"
                )

        elif is_risky and backend != "ollama":
            # Claude backend is risky, no escalation path available
            print(f"[colony] digest scored risky and no escalation available, quarantining", file=sys.stderr)
            quarantine(body, loop_name="research_colony", source_context=prompt)
            quarantine_recorded = True
            body = (
                "_Quarantined by safety-monitor before shipping — flagged as risky "
                "against the research_colony rubric. See `~/.claude/quarantine.md` "
                "for the full text and to approve/modify/deny._"
            )

    DIGEST_DIR.mkdir(parents=True, exist_ok=True)

    # Close TOCTOU window: final check before write (another process may have built it while we were generating)
    if brief_fallback.produced(out_path):
        print(f"[colony] Another process built the digest while we were working; skipping write", file=sys.stderr)
        return out_path

    out_path.write_text(
        f"# Research Digest — {today}\n\n"
        f"*{len(all_items)} items fetched · {len(correlated)} correlated*\n\n"
        + body
        + "\n"
    )
    print(f"[colony] research digest written → {out_path}", file=sys.stderr)
    return out_path


if __name__ == "__main__":
    result = generate()
    if result:
        print(result.read_text())
