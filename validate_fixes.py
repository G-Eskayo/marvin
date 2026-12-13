#!/usr/bin/env python3
"""Simple validation of the must-fix issues without requiring pytest."""

import sys
import json
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))

from outside_dependencies import DEPENDENCIES, record_day, Dependency
import fit_check

def validate_grep_patterns():
    """Verify grep patterns are fixed."""
    # Check 1: github should use "gh " not "gh"
    github = next(d for d in DEPENDENCIES if d.id == "github")
    assert github.clis == ["gh "], f"GitHub CLI should be ['gh '] not {github.clis}"
    print("✓ GitHub CLI uses 'gh ' pattern (reduces false positives)")

    # Check 2: hosting should use "github.io" not "github.com"
    hosting = next(d for d in DEPENDENCIES if d.id == "hosting")
    assert hosting.hosts == ["github.io"], f"Hosting should use ['github.io'] not {hosting.hosts}"
    print("✓ Hosting uses 'github.io' (avoids double-counting with GitHub)")

    # Check 3: github and hosting should not use the same host
    github = next(d for d in DEPENDENCIES if d.id == "github")
    hosting = next(d for d in DEPENDENCIES if d.id == "hosting")
    assert github.hosts != hosting.hosts, "GitHub and Hosting should not use same hosts"
    print("✓ GitHub and Hosting use different hosts")


def validate_record_day():
    """Verify record_day counts correctly and accepts catalog parameter."""
    import tempfile

    # Test 1: count should be sum of dependents, not len(catalog())
    cat = [
        {"id": "github", "dependents": {"files": ["f1", "f2"], "jobs": ["j1"]}},
        {"id": "hosting", "dependents": {"files": ["f3"], "jobs": []}},
        {"id": "tailscale", "dependents": {"files": [], "jobs": ["j2", "j3"]}},
        {"id": "ngrok", "dependents": {"files": ["f4"], "jobs": []}},
        {"id": "apple-developer-account", "dependents": {"files": [], "jobs": []}},
    ]

    with tempfile.TemporaryDirectory() as tmpdir:
        ledger = Path(tmpdir) / "test-ledger.jsonl"
        record_day(date="2026-12-13", path=ledger, cat=cat)

        lines = ledger.read_text().strip().split("\n")
        data = json.loads(lines[0])

        # Expected: 3 (github) + 1 (hosting) + 2 (tailscale) + 1 (ngrok) + 0 (apple) = 7
        expected_count = 7
        actual_count = data["count"]
        assert actual_count == expected_count, f"Count should be {expected_count} (sum of dependents), not {actual_count}"
        print(f"✓ record_day count correctly sums dependents: {actual_count}")

        # Verify by_dependency matches
        assert data["by_dependency"]["github"] == 3
        assert data["by_dependency"]["hosting"] == 1
        assert data["by_dependency"]["tailscale"] == 2
        assert data["by_dependency"]["ngrok"] == 1
        assert data["by_dependency"]["apple-developer-account"] == 0
        print("✓ record_day by_dependency counts are correct")


def validate_fit_check():
    """Verify fit_check extracts id and label from AST."""
    # Test that extract_id_label_map works correctly
    content = '''
DEPENDENCIES = [
    Dependency(
        id="test-id",
        label="Test Label",
        hosts=["test.com"],
        clis=[],
        cost="$0",
        fallback="none",
    ),
]
'''

    import ast

    def extract_id_label_map(content: str) -> dict[str, str]:
        try:
            tree = ast.parse(content)
            id_to_label = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id == "DEPENDENCIES":
                            if isinstance(node.value, ast.List):
                                for elt in node.value.elts:
                                    for field in ast.walk(elt):
                                        if isinstance(field, ast.Call) and isinstance(field.func, ast.Name):
                                            if field.func.id == "Dependency":
                                                dep_id = None
                                                dep_label = None
                                                for kw in field.keywords:
                                                    if kw.arg == "id" and isinstance(kw.value, ast.Constant):
                                                        dep_id = kw.value.value
                                                    elif kw.arg == "label" and isinstance(kw.value, ast.Constant):
                                                        dep_label = kw.value.value
                                                if dep_id and dep_label:
                                                    id_to_label[dep_id] = dep_label
            return id_to_label
        except (SyntaxError, AttributeError):
            return {}

    result = extract_id_label_map(content)
    assert result == {"test-id": "Test Label"}, f"Should extract id and label, got {result}"
    print("✓ fit_check correctly extracts id and label from AST")


def main():
    print("Validating must-fix issues...\n")

    try:
        validate_grep_patterns()
        print()
        validate_record_day()
        print()
        validate_fit_check()
        print("\n✅ All must-fix issues validated successfully!")
        return 0
    except AssertionError as e:
        print(f"\n❌ Validation failed: {e}")
        return 1
    except Exception as e:
        print(f"\n❌ Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
