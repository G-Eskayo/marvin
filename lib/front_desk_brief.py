#!/usr/bin/env python3
"""Front-desk brief filler: LLM-generated brief from a request using Ollama format constraints.

A brief is a structured summary of a user's request, used to route and schedule work.
Schema: { task, context_pointers, acceptance_check, open_questions, suggested_tier }

This module uses Ollama's format-constrained generation to produce valid briefs
(with enable_thinking: false to keep latency reasonable).

Usage:
    brief = fill_brief(request="user's request text", model="qwen2.5:7b")
    scores = replay(requests_list, model="qwen2.5:7b")
"""
from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass


OLLAMA_BASE = "http://localhost:11434"

BRIEF_SCHEMA = {
    "type": "object",
    "properties": {
        "task": {
            "type": "string",
            "description": "One-line summary of what the user is asking for"
        },
        "context_pointers": {
            "type": "array",
            "items": {"type": "string"},
            "description": "List of relevant docs, PRs, tickets, or memory references to review"
        },
        "acceptance_check": {
            "type": "string",
            "description": "How to know if the work is done (what does success look like)"
        },
        "open_questions": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Ambiguities or missing info that might affect the work"
        },
        "suggested_tier": {
            "type": "string",
            "enum": ["quick", "medium", "involved"],
            "description": "Rough complexity estimate"
        }
    },
    "required": ["task", "context_pointers", "acceptance_check", "open_questions", "suggested_tier"]
}


@dataclass
class Brief:
    """A structured brief from a user request."""
    task: str
    context_pointers: list[str]
    acceptance_check: str
    open_questions: list[str]
    suggested_tier: str
    error: str | None = None


def fill_brief(request: str, model: str = "qwen2.5:7b",
               base_url: str = OLLAMA_BASE) -> Brief:
    """Generate a structured brief from a user request using Ollama format constraints.

    Args:
        request: User's request text
        model: Ollama model name
        base_url: Ollama server URL

    Returns:
        Brief object with parsed fields or error info
    """
    system_prompt = """You are an expert at understanding user requests and structuring them into actionable briefs.
Given a user's request, extract the key intent, context, and success criteria into a structured brief.
Be concise but complete. If context pointers are not explicitly mentioned, infer them from domain knowledge."""

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": request},
    ]

    payload = json.dumps({
        "model": model,
        "messages": messages,
        "stream": False,
        "enable_thinking": False,
        "format": BRIEF_SCHEMA,
    }).encode()

    req = urllib.request.Request(
        f"{base_url}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
    except Exception as exc:
        return Brief(task="", context_pointers=[], acceptance_check="",
                    open_questions=[], suggested_tier="", error=str(exc))

    content = (data.get("message") or {}).get("content", "")
    try:
        brief_data = json.loads(content)
        return Brief(
            task=brief_data.get("task", ""),
            context_pointers=brief_data.get("context_pointers", []),
            acceptance_check=brief_data.get("acceptance_check", ""),
            open_questions=brief_data.get("open_questions", []),
            suggested_tier=brief_data.get("suggested_tier", "medium"),
        )
    except (json.JSONDecodeError, ValueError) as exc:
        return Brief(task="", context_pointers=[], acceptance_check="",
                    open_questions=[], suggested_tier="", error=f"Invalid JSON: {exc}")


def replay(requests: list[dict], model: str = "qwen2.5:7b",
          base_url: str = OLLAMA_BASE) -> list[Brief]:
    """Batch-replay a list of requests and generate briefs for each.

    Args:
        requests: List of dicts with 'id' and 'text' (or 'request') keys
        model: Ollama model name
        base_url: Ollama server URL

    Returns:
        List of Brief objects (one per request), in order
    """
    briefs = []
    for req in requests:
        request_text = req.get("text") or req.get("request", "")
        brief = fill_brief(request_text, model=model, base_url=base_url)
        briefs.append(brief)
    return briefs


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: front_desk_brief.py '<request text>'")
        sys.exit(1)
    brief = fill_brief(sys.argv[1])
    if brief.error:
        print(f"Error: {brief.error}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({
        "task": brief.task,
        "context_pointers": brief.context_pointers,
        "acceptance_check": brief.acceptance_check,
        "open_questions": brief.open_questions,
        "suggested_tier": brief.suggested_tier,
    }, indent=2))
