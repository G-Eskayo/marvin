#!/usr/bin/env python3
"""Synthesise today's correlated research finds into ~/.claude/research-digest/YYYY-MM-DD.md."""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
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
    from verify import pass_or_quarantine
    _SAFETY_MONITOR_AVAILABLE = True
except ImportError:
    _SAFETY_MONITOR_AVAILABLE = False

OLLAMA_ENDPOINT = os.environ.get("COLONY_OLLAMA_ENDPOINT", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("COLONY_OLLAMA_MODEL", "qwen2.5:3b")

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
    """Return the backend to use: 'claude' or 'ollama'."""
    synth_backend = os.environ.get("COLONY_SYNTH_BACKEND", "claude")
    if synth_backend not in ("claude", "ollama"):
        return "claude"
    return synth_backend


def _claude_synthesis(prompt: str) -> marvin_launcher.LaunchResult:
    """Call Claude for synthesis."""
    result = marvin_launcher.launch("background-analyst", prompt,
        permission_mode=None, disallowed_tools="Write,Edit", timeout=120,
    )
    return result


def _ollama_synthesis(prompt: str) -> marvin_launcher.LaunchResult:
    """Call Ollama (local) for synthesis."""
    try:
        payload = json.dumps({"model": OLLAMA_MODEL, "prompt": prompt, "stream": False})
        req = urllib.request.Request(
            f"{OLLAMA_ENDPOINT}/api/generate",
            data=payload.encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            response = json.loads(resp.read().decode("utf-8"))
            if not isinstance(response, dict):
                return marvin_launcher.LaunchResult(text="", cost_usd=0.0, exit_code=1,
                                                     stderr="Ollama response is not a dict")
            text = response.get("response", "")
            if text is None:
                text = ""
            text = text.strip() if isinstance(text, str) else ""
            if not text:
                return marvin_launcher.LaunchResult(text="", cost_usd=0.0, exit_code=1,
                                                     stderr="Ollama returned empty response")
            return marvin_launcher.LaunchResult(text=text, cost_usd=0.0, exit_code=0, stderr="")
    except Exception as exc:
        stderr = str(exc)
        return marvin_launcher.LaunchResult(text="", cost_usd=0.0, exit_code=1, stderr=stderr)


def _run_synthesis(prompt: str) -> tuple[str, marvin_launcher.LaunchResult]:
    """Run synthesis via selected backend, with Claude fallback on Ollama failure.

    Returns (backend_label, result) where backend_label is one of:
    - "ollama" (Ollama succeeded)
    - "claude (fallback)" (Ollama failed, escalated to Claude)
    - "claude" (backend was explicitly set to claude)
    """
    backend = _select_backend()

    if backend == "claude":
        result = _claude_synthesis(prompt)
        return ("claude", result)

    # Try Ollama first
    result = _ollama_synthesis(prompt)
    if result.exit_code == 0 and result.text.strip():
        return ("ollama", result)

    # Ollama failed; classify and log the failure, then escalate to Claude
    reason = marvin_launcher.classify_exit(result.exit_code, result.text, result.stderr)
    print(f"[colony] ollama synthesis failed ({reason}) — escalating to claude", file=sys.stderr)

    result = _claude_synthesis(prompt)
    return ("claude (fallback)", result)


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

    try:
        backend, result = _run_synthesis(prompt)
    except Exception as exc:
        print(f"[colony] synthesis call failed: {exc}", file=sys.stderr)
        notify("MARVIN research-colony failed", f"synthesis call failed: {str(exc)[:120]}", open_target=str(Path.home() / ".claude" / "logs" / "research-colony-error.log"))
        return None
    if result.exit_code != 0 or not result.text.strip():
        print(f"[colony] synthesis call failed: {(result.stderr or result.text)[:200]}", file=sys.stderr)
        notify("MARVIN research-colony failed", f"synthesis call failed: {(result.stderr or result.text)[:120]}", open_target=str(Path.home() / ".claude" / "logs" / "research-colony-error.log"))
        return None

    body = result.text.strip()

    # Score the synthesised digest before it ships — the actual failure mode
    # this guards is a relevance claim that doesn't survive reading the
    # summary carefully (e.g. a training technique claimed to transfer to a
    # system that only orchestrates a hosted model over an API).
    if _SAFETY_MONITOR_AVAILABLE and not pass_or_quarantine(body, loop_name="research_colony", source_context=prompt):
        print(f"[colony] digest quarantined by safety-monitor — see ~/.claude/quarantine.md",
              file=sys.stderr)
        notify("MARVIN research-colony quarantined", "Today's research digest was flagged for review — check ~/.claude/quarantine.md",
               open_target=str(Path.home() / ".claude" / "quarantine.md"))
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
        f"*{len(all_items)} items fetched · {len(correlated)} correlated · synthesized via {backend}*\n\n"
        + body
        + "\n"
    )
    print(f"[colony] research digest written → {out_path}", file=sys.stderr)
    return out_path


if __name__ == "__main__":
    result = generate()
    if result:
        print(result.read_text())
