#!/usr/bin/env python3
"""Test script to discover actions and their commit SHAs."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
import discover_pins

if __name__ == "__main__":
    root = Path(__file__).parent
    print("=" * 70)
    print("DISCOVERING GITHUB ACTIONS TO PIN")
    print("=" * 70)

    # Discover actions
    actions = discover_pins.discover_actions(root)
    print(f"\nFound {len(actions)} actions to pin:")
    for spec in sorted(actions.keys()):
        print(f"  - {spec}")

    # Fetch SHAs
    print("\nFetching commit SHAs from GitHub API...")
    pinning = discover_pins.fetch_all_shas(actions)

    # Show results
    print("\n" + "=" * 70)
    print("PINNING CONFIGURATION")
    print("=" * 70)
    for spec, sha in sorted(pinning.items()):
        if sha.startswith("TODO"):
            print(f"  {spec:35s} → {sha}")
        else:
            print(f"  {spec:35s} → {sha}")

    # Save to file
    import json
    output = {
        "actions": pinning,
        "_note": "Discovered 2026-12-06 - use with 'python lib/discover_pins.py --apply' to pin workflows"
    }

    output_file = root / ".github" / "discovered-shas.json"
    output_file.write_text(json.dumps(output, indent=2))
    print(f"\nSaved to {output_file.relative_to(root)}")

    sys.exit(0)
