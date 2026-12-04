#!/usr/bin/env python3
"""Hide what no model should see in a message body: one-time codes, and sign-in, magic, reset, verify and
unsubscribe links (ticket 1406; the Nod trial's per-email privacy screen, docs/plans/nod-trial-2026-12-03.md).

Runs before any model (local or not) reads mail. Ordinary numbers (pay, dates, req IDs, zip codes) and ordinary
posting links stay, since extraction needs them. A link is hidden when its path or query names what it's for
(reset, magic, login, verify, token, unsubscribe ...) or carries a long opaque token; a code is hidden when it
follows a code label ("verification code is", "OTP:", "PIN") or an "enter N to verify" phrase, or sits alone on a
line just after a sentence about a code.

Every pattern is linear (no nested quantifiers over the same characters), so a huge body can't stall it.
"""
from __future__ import annotations

import re

HIDDEN = "[hidden]"

_URL = re.compile(r"https?://[^\s<>\"'()\[\]]+", re.I)
_LINK_PURPOSE = re.compile(
    r"reset|passw|magic|log-?in|sign-?in|signon|verif|confirm|auth|token|otp|[?&](?:code|key|sig|session)=|"
    r"unsubscribe|opt-?out|activate|one-?time",
    re.I)
_OPAQUE = re.compile(r"[A-Za-z0-9_%+=]{32,}")

_GROUP = r"(?=[A-Z0-9]*\d)[A-Z0-9]{2,8}"                    # one chunk of a code; every chunk holds a digit
_TOKEN = rf"{_GROUP}(?:[ -]{_GROUP}){{0,2}}\b"
_LABELLED = re.compile(
    r"\b((?:verification|security|one[- ]time|login|sign[- ]in|confirmation|access|authentication|auth)?\s*"
    r"(?:passcode|code|otp|pin))\b(\s*(?:is|:|-|–|=)?\s*)" + rf"({_TOKEN})",
    re.I)
_ENTER = re.compile(r"\b((?:enter|use|type)\s+)(\d{4,8})(\s+to\s+(?:verify|sign|log|confirm|continue|complete))", re.I)
_CODE_WORD = re.compile(r"\b(?:passcode|code|otp|pin)\b", re.I)
_LONE = re.compile(rf"^(\s*)({_TOKEN})(\s*)$", re.I)


def _screen_links(text: str) -> tuple[str, int]:
    n = 0

    def sub(m: re.Match) -> str:
        nonlocal n
        url = m.group(0)
        rest = url.split("://", 1)[1]
        path = rest[rest.find("/"):] if "/" in rest else ""
        if _LINK_PURPOSE.search(path) or _OPAQUE.search(rest):
            n += 1
            return HIDDEN
        return url

    return _URL.sub(sub, text), n


def _screen_codes(text: str) -> tuple[str, int]:
    n = 0

    def labelled(m: re.Match) -> str:
        nonlocal n
        n += 1
        return f"{m.group(1)}{m.group(2)}{HIDDEN}"

    def enter(m: re.Match) -> str:
        nonlocal n
        n += 1
        return f"{m.group(1)}{HIDDEN}{m.group(3)}"

    text = _ENTER.sub(enter, _LABELLED.sub(labelled, text))
    lines = text.split("\n")
    recent_code_line = -10
    for i, line in enumerate(lines):
        lone = _LONE.match(line)
        if lone and i - recent_code_line <= 3:
            lines[i] = f"{lone.group(1)}{HIDDEN}{lone.group(3)}"
            n += 1
        elif _CODE_WORD.search(line):
            recent_code_line = i
    return "\n".join(lines), n


def screen_with_counts(text: str | None) -> tuple[str, dict[str, int]]:
    """The screened text and how many codes and links were hidden (counts only, never the values)."""
    if not text:
        return "", {"codes": 0, "links": 0}
    text, links = _screen_links(text)
    text, codes = _screen_codes(text)
    return text, {"codes": codes, "links": links}


def screen(text: str | None) -> str:
    return screen_with_counts(text)[0]
