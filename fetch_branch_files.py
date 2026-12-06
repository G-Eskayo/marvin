#!/usr/bin/env python3
import subprocess
import sys

files_to_fetch = [
    "lib/shared_github_state.py",
    "lib/tests/test_shared_github_state.py",
    "lib/tests/test_shared_state_callers.py",
]

for filepath in files_to_fetch:
    result = subprocess.run(
        ["git", "show", f"origin/ticket/1499-shared-state:{filepath}"],
        capture_output=True, text=True, cwd="/Users/gileskayo/.agents-pipeline-worktrees/pipeline-g-eskayo-marvin-1499"
    )
    if result.returncode == 0:
        output_path = f"/Users/gileskayo/.agents-pipeline-worktrees/pipeline-g-eskayo-marvin-1499/{filepath}.fetched"
        with open(output_path, "w") as f:
            f.write(result.stdout)
        print(f"Fetched {filepath} to {output_path}")
    else:
        print(f"Error fetching {filepath}: {result.stderr}")
        sys.exit(1)
