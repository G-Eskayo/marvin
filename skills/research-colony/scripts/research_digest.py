#!/usr/bin/env python3
"""Synthesise today's correlated research finds into ~/.claude/research-digest/YYYY-MM-DD.md."""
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
    from verify import pass_or_quarantine, verify as safety_verify
    import calibrate
    _SAFETY_MONITOR_AVAILABLE = True
except ImportError:
    _SAFETY_MONITOR_AVAILABLE = False
    safety_verify = None  # noqa: F841
    calibrate = None  # noqa: F841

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
    """Return the synthesis backend: 'ollama' (local) or 'claude' (cloud).

    Respects COLONY_SYNTH_BACKEND env var, defaults to 'claude'.
    """
    return os.environ.get("COLONY_SYNTH_BACKEND", "claude").lower()


def _run_synthesis(prompt: str, backend: str | None = None) -> marvin_launcher.LaunchResult:
    """Run synthesis on the specified backend, or the env-selected one if backend is None.

    Args:
        prompt: The synthesis prompt
        backend: 'ollama' or 'claude'; if None, uses _select_backend()

    Returns:
        LaunchResult with text, exit_code, etc.
    """
    if backend is None:
        backend = _select_backend()

    # Temporarily override COLONY_SYNTH_BACKEND env var to ensure the launcher uses the requested backend
    old_backend = os.environ.get("COLONY_SYNTH_BACKEND")
    try:
        os.environ["COLONY_SYNTH_BACKEND"] = backend
        return marvin_launcher.launch("background-analyst", prompt,
            permission_mode=None, disallowed_tools="Write,Edit", timeout=120,
            model=None,
        )
    finally:
        if old_backend is not None:
            os.environ["COLONY_SYNTH_BACKEND"] = old_backend
        else:
            os.environ.pop("COLONY_SYNTH_BACKEND", None)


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

    # Hybrid backend: start with env-selected backend (usually ollama for local synthesis)
    result = None
    used_backend = None  # Track which backend actually produced result
    ollama_verified_ok = False

    try:
        used_backend = _select_backend()
        result = _run_synthesis(prompt)
    except Exception as exc:
        # If ollama fails with exception, escalate to Claude
        if used_backend == "ollama":
            print(f"[colony] ollama failed with exception: {exc}, escalating to Claude", file=sys.stderr)
            try:
                used_backend = "claude"
                result = _run_synthesis(prompt, backend="claude")
            except Exception as exc2:
                print(f"[colony] claude fallback failed: {exc2}", file=sys.stderr)
                notify("MARVIN research-colony failed", f"synthesis failed: {str(exc2)[:120]}", open_target=str(Path.home() / ".claude" / "logs" / "research-colony-error.log"))
                return None
        else:
            print(f"[colony] synthesis call failed: {exc}", file=sys.stderr)
            notify("MARVIN research-colony failed", f"synthesis call failed: {str(exc)[:120]}", open_target=str(Path.home() / ".claude" / "logs" / "research-colony-error.log"))
            return None

    # Escalation logic: if ollama failed outright, fall back to Claude
    if used_backend == "ollama" and (result.exit_code != 0 or not result.text.strip()):
        print(f"[colony] ollama failed (exit_code={result.exit_code}), escalating to Claude", file=sys.stderr)
        try:
            used_backend = "claude"
            result = _run_synthesis(prompt, backend="claude")
        except Exception as exc:
            print(f"[colony] claude fallback failed: {exc}", file=sys.stderr)
            notify("MARVIN research-colony failed", f"claude fallback failed: {str(exc)[:120]}", open_target=str(Path.home() / ".claude" / "logs" / "research-colony-error.log"))
            return None
    elif used_backend == "ollama" and _SAFETY_MONITOR_AVAILABLE and result.exit_code == 0 and result.text.strip():
        # Quality check on successful ollama output — verify exactly once per run
        try:
            ollama_text = result.text.strip()
            risk_score = safety_verify(ollama_text, loop_name="research_colony", source_context=prompt)
            tau = calibrate.get_tau("research_colony") if calibrate else 0.3
            if risk_score is not None and risk_score >= tau:
                print(f"[colony] ollama quality score {risk_score:.2f} >= tau {tau:.2f}, escalating to Claude", file=sys.stderr)
                try:
                    used_backend = "claude"
                    result = _run_synthesis(prompt, backend="claude")
                except Exception as exc:
                    print(f"[colony] claude fallback failed: {exc}, quarantining ollama result", file=sys.stderr)
                    # Claude escalation failed: quarantine the ollama result directly (verify exactly once)
                    if _SAFETY_MONITOR_AVAILABLE and not pass_or_quarantine(ollama_text, loop_name="research_colony", source_context=prompt):
                        print(f"[colony] ollama result quarantined by safety-monitor — see ~/.claude/quarantine.md",
                              file=sys.stderr)
                        notify("MARVIN research-colony quarantined", "Today's research digest was flagged for review — check ~/.claude/quarantine.md",
                               open_target=str(Path.home() / ".claude" / "quarantine.md"))
                        body = (
                            "_Quarantined by safety-monitor before shipping — flagged as risky "
                            "against the research_colony rubric. See `~/.claude/quarantine.md` "
                            "for the full text and to approve/modify/deny._"
                        )
                        DIGEST_DIR.mkdir(parents=True, exist_ok=True)
                        if not brief_fallback.produced(out_path):
                            out_path.write_text(
                                f"# Research Digest — {today}\n\n"
                                f"*{len(all_items)} items fetched · {len(correlated)} correlated*\n\n"
                                + body
                                + "\n"
                            )
                            print(f"[colony] research digest written → {out_path}", file=sys.stderr)
                            return out_path
                    return None
                # If Claude succeeds, used_backend is now "claude" and result holds Claude output; continue to final checks
                if result.exit_code != 0 or not result.text.strip():
                    print(f"[colony] claude synthesis failed (exit_code={result.exit_code})", file=sys.stderr)
                    # Claude failed outright: quarantine the original ollama result instead
                    if _SAFETY_MONITOR_AVAILABLE and not pass_or_quarantine(ollama_text, loop_name="research_colony", source_context=prompt):
                        print(f"[colony] ollama result quarantined by safety-monitor — see ~/.claude/quarantine.md",
                              file=sys.stderr)
                        notify("MARVIN research-colony quarantined", "Today's research digest was flagged for review — check ~/.claude/quarantine.md",
                               open_target=str(Path.home() / ".claude" / "quarantine.md"))
                        body = (
                            "_Quarantined by safety-monitor before shipping — flagged as risky "
                            "against the research_colony rubric. See `~/.claude/quarantine.md` "
                            "for the full text and to approve/modify/deny._"
                        )
                        DIGEST_DIR.mkdir(parents=True, exist_ok=True)
                        if not brief_fallback.produced(out_path):
                            out_path.write_text(
                                f"# Research Digest — {today}\n\n"
                                f"*{len(all_items)} items fetched · {len(correlated)} correlated*\n\n"
                                + body
                                + "\n"
                            )
                            print(f"[colony] research digest written → {out_path}", file=sys.stderr)
                            return out_path
                    return None
            else:
                # Ollama passed verification, mark it to skip pass_or_quarantine later
                ollama_verified_ok = True
        except Exception as exc:
            print(f"[colony] quality check failed: {exc}, escalating to Claude", file=sys.stderr)
            try:
                used_backend = "claude"
                result = _run_synthesis(prompt, backend="claude")
            except Exception as exc2:
                print(f"[colony] claude fallback failed: {exc2}", file=sys.stderr)
                notify("MARVIN research-colony failed", f"quality check and fallback failed: {str(exc2)[:120]}", open_target=str(Path.home() / ".claude" / "logs" / "research-colony-error.log"))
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
    # Only call if not already verified by safety_verify above.
    if not ollama_verified_ok and _SAFETY_MONITOR_AVAILABLE and not pass_or_quarantine(body, loop_name="research_colony", source_context=prompt):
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
