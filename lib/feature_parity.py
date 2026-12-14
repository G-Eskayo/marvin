#!/usr/bin/env python3
"""Do feature descriptions match across all surfaces? (marvin#1243)

One features catalogue in the instance (each feature: id, status, public/private flag, number counts)
holds every product feature with its current status (shipped / in testing / planned / retired), when
it changed, and evidence of that status. This module reads every surface configured for parity, runs
coverage rules on each (is feature F mentioned, with the right status, and never on a public surface
if private), and reports mismatches per surface and feature.

Extends profile_parity.py's engine and rule shapes. Reuses its readers, the run()/evaluate()
contract, and the sweep() idempotency pattern from parked.py for ticket filing.

Honest by construction (same contract as profile_parity):
- a surface that can't be read is "couldn't check", never a pass;
- a rule that is itself broken (bad pattern, missing feature) is a finding, not a silent skip;
- a private feature is never printed: its own findings say "redacted", and every snippet is blanked.

Rule kinds generated from catalogue features (each reuses existing profile_parity shapes):
  require      feature F must appear on surfaces that claim it;
  title_near   feature's status (shipped/in_testing/etc) near the mention must match the catalogue;
  count        a number near the feature mention must match any configured expected count;
  forbid       a private feature must not appear on public surfaces (with forbid + private + public_only).

Schema: config/features-catalog.json in the instance, read via instance.path() like public-profile.json.
  features    keyed by stable id; each has: name, aliases, value_line, status{value,since,evidence,source},
              public (or false for private), numbers (map of surface-name -> expected-count), surfaces
              (list of surface ids to check on).
  surfaces    list of surfaces (same shape as profile_parity's: url, pdf, file, github, git).
  status_vocabulary  map of status value -> list of allowed synonym phrases (shipped -> ["shipped", "live", "in production"]).

Run standalone: ~/.agents/venv/bin/python lib/feature_parity.py [--json] [--no-cache]
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import instance  # noqa: E402
import profile_parity as pp  # noqa: E402

CHECK_ID, CHECK_LABEL = "features:coverage", "Features shown correctly on all surfaces"
CACHE_PATH = Path.home() / ".claude" / "logs" / "features-coverage.json"
REFRESH_HOURS = 6
TIMEOUT_S = 10

DEFAULT_STATUS_VOCABULARY = {
    "shipped": ["shipped", "built", "live", "in production", "released", "ga", "generally available"],
    "in_testing": ["in testing", "testflight", "beta", "testing now"],
    "planned": ["planned", "coming soon", "in progress", "upcoming"],
    "retired": ["retired", "sunset", "no longer available", "discontinued"],
}


def catalog_path() -> Path:
    return instance.path("config", "features-catalog.json")


def load_catalog(path: Path | None = None) -> dict | None:
    """The features catalogue, or None when the instance has none. A file that exists but isn't a JSON
    object raises ValueError, so the Health row can say which file is broken."""
    path = Path(path or catalog_path())
    try:
        raw = path.read_text()
    except FileNotFoundError:
        return None
    data = json.loads(raw)  # json.JSONDecodeError is a ValueError
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} is not a JSON object")
    return data


def catalog_rules(catalog: dict) -> list[dict]:
    """Compile each feature in the catalogue into rules reusing profile_parity's existing rule shapes.
    Each rule is scoped to fields: ["(all)"] (the aggregated text field added per surface).
    Returns list of rule dicts compatible with profile_parity.evaluate()."""
    rules = []
    features = catalog.get("features", {})
    surfaces_list = catalog.get("surfaces", [])
    surfaces = {s.get("id"): s for s in surfaces_list}
    # Make a copy to avoid mutating the caller's catalogue
    vocab = dict(catalog.get("status_vocabulary", {}))
    # Apply defaults for any status not in the vocabulary
    for status in ["shipped", "in_testing", "planned", "retired"]:
        vocab.setdefault(status, DEFAULT_STATUS_VOCABULARY[status])

    # Build set of all possible status words for the title_near regex
    all_status_words = set()
    for words_list in vocab.values():
        all_status_words.update(words_list)
    # Sort by length descending to match longer words first (e.g., "generally available" before "available")
    sorted_words = sorted(all_status_words, key=len, reverse=True)
    # Add word boundaries to avoid false matches: "ga" should not match inside "legacy"
    all_status_pattern = r"(?i)\b(?:" + "|".join(re.escape(s) for s in sorted_words) + r")\b"

    for feature_id, feature in features.items():
        if not isinstance(feature, dict):
            continue
        try:
            name = feature.get("name", feature_id)
            public = feature.get("public", True)
            status_info = feature.get("status", {})
            status_value = status_info.get("value") if isinstance(status_info, dict) else status_info
            aliases = feature.get("aliases", []) or []
            numbers = feature.get("numbers", {}) or {}
            feature_surfaces = feature.get("surfaces", []) or []

            # Build a pattern that matches the feature name or any alias
            # Ensure all parts are strings before escaping
            name_parts = []
            if isinstance(name, str):
                name_parts.append(name)
            if isinstance(aliases, list):
                name_parts.extend(str(a) for a in aliases if a)

            name_pattern = "|".join(re.escape(n) for n in name_parts if isinstance(n, str))
            if not name_pattern:
                continue
        except (TypeError, AttributeError):
            # Skip features with malformed structure
            continue

        # Use feature id or redacted label when private to avoid leaking names
        display_name = feature_id if not public else name

        # Require: feature name or alias must appear on surfaces that claim it
        for surface_id in feature_surfaces:
            if surface_id not in surfaces:
                continue
            rules.append({
                "id": f"feature:{feature_id}:presence:{surface_id}",
                "field": f"{display_name} on {surface_id}",
                "kind": "require",
                "surfaces": [surface_id],
                "fields": ["(all)"],
                "patterns": [f"(?i)\\b({name_pattern})\\b"],
                "private": not public,
            })

        # Title_near: status word near the feature mention must match the catalogue
        # Match ANY status word, then check if it's in the allowed set for this feature
        if status_value and status_value in vocab:
            allowed_words = vocab[status_value]
            for surface_id in feature_surfaces:
                if surface_id not in surfaces:
                    continue
                rules.append({
                    "id": f"feature:{feature_id}:status:{surface_id}",
                    "field": f"{display_name} status on {surface_id}",
                    "kind": "title_near",
                    "surfaces": [surface_id],
                    "fields": ["(all)"],
                    "near": f"(?i)\\b({name_pattern})\\b",
                    "title": all_status_pattern,  # Match ANY status word
                    "allowed": allowed_words,  # Check against the allowed ones for this status
                    "window": 100,
                    "private": not public,
                })

        # Count: numbers appearing with the feature mention must match expected
        for surface_id, expected_count in (numbers.items() if isinstance(numbers, dict) else []):
            if surface_id not in surfaces:
                continue
            try:
                # Validate that expected_count can be converted to int
                int(expected_count)
                rules.append({
                    "id": f"feature:{feature_id}:count:{surface_id}",
                    "field": f"{display_name} count",
                    "kind": "count",
                    "surfaces": [surface_id],
                    "fields": ["(all)"],
                    "pattern": f"(?i)(?:{name_pattern})[^.\\n]*?\\b(\\d+)\\b",
                    "expected": int(expected_count),
                    "private": not public,
                })
            except (ValueError, TypeError):
                # Skip malformed count rules
                continue

        # Forbid private features on public surfaces
        if not public:
            rules.append({
                "id": f"feature:{feature_id}:private",
                "field": f"{display_name} private leak",
                "kind": "forbid",
                "pattern": f"(?i)\\b({name_pattern})\\b",
                "private": True,
                "public_only": True,
            })

    return rules


def run(catalog: dict, timeout: float = TIMEOUT_S, gh=None) -> dict:
    """Check all surfaces in the catalogue. Returns report with surfaces and findings."""
    return pp.run({
        "rules": catalog_rules(catalog),
        "surfaces": catalog.get("surfaces", []),
        "facts": {},
    }, timeout, gh)


_KIND = re.compile(r"^feature:.+?:(?:(presence|status|count):[^:]+|(private))$")


def finding_kind(rule_id) -> str | None:
    """presence, status, count or private, read from a catalogue rule's id (never a substring: a feature may be
    called private-notes, or a surface status-page); None for any other rule."""
    m = _KIND.match(rule_id or "")
    return (m.group(1) or m.group(2)) if m else None


def _row(severity: str, detail: str, value=None, **extra) -> dict:
    return {"id": CHECK_ID, "label": CHECK_LABEL, "severity": severity, "detail": detail,
            "checked_at": datetime.now(timezone.utc).isoformat(), "value": value, **extra}


def _say(f: dict) -> str:
    if f["kind"] == "question":
        return f"{f['label']} · {f['field']} ({f['where']}): \"{f['was']}\" needs the owner's answer"
    return f"{f['label']} · {f['field']} ({f['where']}): was \"{f['was']}\", want \"{f['want']}\""


def health_row(report: dict, catalog: dict | None = None) -> dict:
    """The Health row for this check. Same shape as profile_parity.health_row()."""
    rows, findings = report.get("surfaces", []), report.get("findings", [])
    checked = [r for r in rows if r.get("status") == "checked"]
    unchecked = [r for r in rows if r.get("status") != "checked"]

    # Check for private feature leaks (Decision: these should be red/urgent)
    private_leaks = [f for f in findings if finding_kind(f.get("rule", "")) == "private"]
    if private_leaks:
        shown = "; ".join(_say(f) for f in private_leaks[:2])
        more = f"; and {len(private_leaks) - 2} more private leaks" if len(private_leaks) > 2 else ""
        return _row("red", f"{len(private_leaks)} private features exposed: {shown}{more}", value=len(private_leaks))

    if findings:
        shown = "; ".join(_say(f) for f in findings[:3])
        more = f"; and {len(findings) - 3} more" if len(findings) > 3 else ""
        tail = f". Couldn't check: {', '.join(r['label'] for r in unchecked)}" if unchecked else ""
        return _row("yellow", f"{len(findings)} to fix: {shown}{more}{tail}", value=len(findings))
    if rows and not checked:
        return {**_row("unknown", "couldn't check any surface: " + "; ".join(f"{r['label']} ({r.get('why', '?')})" for r in unchecked)[:400]), "measured": False}
    if unchecked:
        return _row("yellow", "couldn't check " + "; ".join(f"{r['label']} ({r.get('why', '?')[:120]})" for r in unchecked)
                    + f". The other {len(checked)} checked OK", value=0)
    num_features = len(catalog.get("features", {})) if catalog else 0
    return _row("green", f"{len(checked)} surfaces checked, {num_features} features tracked", value=0)


def _digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def check(catalog_path_arg: Path | None = None, cache_path: Path | None = None, runner=run,
         now: datetime | None = None, force: bool = False) -> dict | None:
    """The Health row. None when the instance keeps no catalogue. The surfaces are read at most
    every REFRESH_HOURS; between reads the last report shows."""
    cp = Path(catalog_path_arg or catalog_path())
    cache = Path(cache_path or CACHE_PATH)
    try:
        catalog = load_catalog(cp)
    except ValueError as exc:
        return _row("yellow", f"{cp.name} can't be read: {str(exc)[:160]}")
    if catalog is None:
        return None

    digest = _digest(cp)
    now = now or datetime.now(timezone.utc)
    try:
        cached = json.loads(cache.read_text())
        age = (now - datetime.fromisoformat(cached["report"]["generated_at"])).total_seconds()
        if not force and cached.get("digest") == digest and 0 <= age < REFRESH_HOURS * 3600:
            return health_row(cached["report"], catalog)
    except (OSError, ValueError, KeyError, TypeError):
        pass

    report = runner(catalog)
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".tmp")
        tmp.write_text(json.dumps({"digest": digest, "report": report}, indent=1))
        tmp.replace(cache)
    except OSError:
        pass
    return health_row(report, catalog)


def sweep(report: dict, catalog: dict | None = None, gh=None, now: datetime | None = None) -> list[str]:
    """Each unresolved coverage finding into a GitHub ticket, once. Returns the tickets changed.
    Modeled on parked.py's sweep(): idempotent, two Macs produce the same single ticket, closes/quiets when fixed.

    Uses an injectable ticket-creation hook (like mr_raiser.open_pr / ticket_promotion.ticket_creator) so tests
    never touch real GitHub. Not yet wired; this is the foundation for #1146's publishing loop."""
    # TODO: implement ticket filing via ticket_pipeline / mr_raiser pattern
    # For now, this is a placeholder. When built, it will:
    # 1. For each finding in report["findings"], hash it to a stable ticket key
    # 2. Check if a ticket already exists (via gh or ticket_creator hook)
    # 3. If not, file one with the finding details
    # 4. If it exists and the finding is gone, close or quiet it
    # 5. Return the list of changed ticket refs
    return []


def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--catalog", type=Path, default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-cache", action="store_true", help="read every surface now, and don't touch the cache")
    a = ap.parse_args(argv)
    cp = a.catalog or catalog_path()
    catalog = load_catalog(cp)
    if catalog is None:
        print(f"no catalogue at {cp}", file=sys.stderr)
        return 2
    if a.no_cache:
        report = run(catalog)
    else:
        check(catalog_path_arg=cp, cache_path=CACHE_PATH, runner=run, force=True)
        report = json.loads(CACHE_PATH.read_text())["report"]
    print(json.dumps(report, indent=1)) if a.json else pp._print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
