#!/usr/bin/env python3
"""Orchestrate the research colony: fetch → correlate → digest."""
import sys
from datetime import date
from pathlib import Path

# Ensure the scripts dir is importable regardless of cwd
_SCRIPTS = Path(__file__).parent
sys.path.insert(0, str(_SCRIPTS))

sys.path.insert(0, str(Path.home() / ".agents" / "lib"))
import brief_fallback  # noqa: E402

import source_monitor
import model_watch
import correlate
import research_digest


def main() -> int:
    # Check if this machine should build (primary always builds; standby only after deadline)
    today = date.today().isoformat()
    digest_path = Path.home() / ".claude" / "research-digest" / f"{today}.md"
    uh, um = brief_fallback.usual_time("research-colony")  # the primary plist's own schedule
    decision = brief_fallback.should_run(local_path=digest_path, usual_hour=uh, usual_minute=um)
    if not decision.should_build:
        print(f"[colony] {decision.reason} — skipping", file=sys.stderr)
        return 0

    print("[colony] === source monitor ===", file=sys.stderr)
    source_monitor.main()

    print("[colony] === model watch ===", file=sys.stderr)
    try:
        model_watch.main(["run"])   # never run_colony's own argv
    except (Exception, SystemExit) as exc:
        print(f"[colony] model_watch error: {exc} — continuing", file=sys.stderr)

    print("[colony] === correlation engine ===", file=sys.stderr)
    correlated = correlate.correlate()

    print("[colony] === digest generator ===", file=sys.stderr)
    out = research_digest.generate(correlated=correlated)

    if out:
        print(f"[colony] done — digest at {out}", file=sys.stderr)
    else:
        print("[colony] no digest written — see errors above", file=sys.stderr)

    return 0 if out else 1


if __name__ == "__main__":
    sys.exit(main())
