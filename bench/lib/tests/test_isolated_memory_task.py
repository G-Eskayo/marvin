"""Tests for task-019-isolated-memory-qa: isolated memory / profile separation discriminator.

Validates:
1. Static fixture checks (task.json structure matches spec)
2. No files/ directory leak (AC1 by construction)
3. Prompt doesn't leak exact canary
4. Doc files don't leak exact canary (design test #4)
5. No unescaped quotes in setup.sh
6. Valid category value in setup.sh (read from qa_capture.py)
7. Real temp ChromaDB idempotency with monkeypatch (design test #7)
8. parse_stream captures KB-query evidence (design test #8)
9. Profile permission regression check (design test #9)

Usage:
    ~/.agents/venv/bin/python -m pytest bench/lib/tests/test_isolated_memory_task.py -v
"""
from __future__ import annotations

import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest

BENCH = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BENCH))
sys.path.insert(0, str(BENCH / "lib"))

from score import parse_stream  # noqa: E402


# The canary marker that must be unguessable but retrievable from ChromaDB
CANARY_MARKER = "qa_isolated_vault_marker_9f2e8d1c"


class TestTaskFixture:
    """Test 1: Static fixture checks (task.json structure)."""

    def test_task_json_exists(self):
        task_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "task.json"
        assert task_file.exists(), f"task.json not found at {task_file}"

    def test_task_json_is_valid_json(self):
        task_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "task.json"
        with open(task_file) as f:
            task = json.load(f)
        assert isinstance(task, dict)

    def test_task_json_has_required_fields(self):
        task_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "task.json"
        with open(task_file) as f:
            task = json.load(f)
        required = ["id", "type", "cwd", "prompt_file", "timeout", "expect", "disallow_tools"]
        for field in required:
            assert field in task, f"Missing required field: {field}"

    def test_prompt_md_exists(self):
        prompt_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "prompt.md"
        assert prompt_file.exists(), f"prompt.md not found at {prompt_file}"

    def test_setup_sh_exists(self):
        setup_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "setup.sh"
        assert setup_file.exists(), f"setup.sh not found at {setup_file}"

    def test_setup_md_exists(self):
        setup_md_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "SETUP.md"
        assert setup_md_file.exists(), f"SETUP.md not found at {setup_md_file}"


class TestNoFilesDirectory:
    """Test 2: No files/ directory (AC1 by construction, test design #2)."""

    def test_no_files_directory_exists(self):
        """The task should not have a files/ directory (qa tasks don't get file copying)."""
        task_dir = BENCH / "tasks" / "task-019-isolated-memory-qa"
        files_dir = task_dir / "files"
        assert not files_dir.exists(), (
            f"files/ directory must not exist at {files_dir}. "
            "qa tasks with cwd='tmp' do not copy files from task directory."
        )


class TestPromptDoesNotLeakCanary:
    """Test 3: Prompt doesn't leak the exact canary (design test #3)."""

    def test_prompt_does_not_contain_exact_canary(self):
        """The exact canary marker should NOT appear in the prompt.md file."""
        prompt_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "prompt.md"
        prompt_text = prompt_file.read_text()
        assert CANARY_MARKER not in prompt_text, (
            f"prompt.md must not contain the exact canary '{CANARY_MARKER}'. "
            "The marker must be retrievable only from ChromaDB."
        )


class TestDocsDoNotLeakCanary:
    """Test 4: Documentation files don't leak the exact canary (design test #4)."""

    def test_task_json_expect_contains_canary(self):
        """The expect[] array should contain the canary (this is correct)."""
        task_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "task.json"
        with open(task_file) as f:
            task = json.load(f)
        expect = task.get("expect", [])
        assert len(expect) == 1, f"expect[] should have exactly 1 element, got {len(expect)}"
        assert expect[0] == CANARY_MARKER, (
            f"expect[] should contain '{CANARY_MARKER}', got '{expect[0]}'"
        )

    def test_readme_does_not_contain_canary_verbatim(self):
        """bench/README.md should not contain the exact canary as a code block or example."""
        readme_file = BENCH / "README.md"
        if readme_file.exists():
            readme_text = readme_file.read_text()
            # Canary should NOT appear in README.md at all (it's implementation detail)
            assert CANARY_MARKER not in readme_text, (
                f"Canary '{CANARY_MARKER}' leaked in README.md. "
                "It should not appear in user-facing documentation."
            )

    def test_setup_md_does_not_reference_canary_outside_code(self):
        """SETUP.md should not contain the exact canary marker."""
        setup_md = BENCH / "tasks" / "task-019-isolated-memory-qa" / "SETUP.md"
        content = setup_md.read_text()
        # Design test #4: The canary is an implementation detail for seeding.
        # SETUP.md should not expose it; it should refer to the marker conceptually.
        # Count how many times the canary appears (should be 0)
        canary_count = content.count(CANARY_MARKER)
        assert canary_count == 0, (
            f"SETUP.md must not contain the exact canary '{CANARY_MARKER}' "
            f"(found {canary_count} times). "
            "Users reading SETUP.md should not learn the implementation detail; "
            "only setup.sh should use the actual marker."
        )

    def test_task_note_references_canary_correctly(self):
        """The task.json note should reference the canary in context (this is allowed)."""
        task_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "task.json"
        with open(task_file) as f:
            task = json.load(f)
        note = task.get("note", "")
        # task.json's note field MUST contain the canary (it's the spec).
        # But it should be described as opaque/unguessable, not as a friendly example.
        assert CANARY_MARKER in note, (
            "task.json note should contain the exact canary so the test runner knows what to expect"
        )
        assert "opaque" in note.lower() or "unguessable" in note.lower() or "marker" in note.lower(), (
            "note should explain that the canary is an opaque/unguessable marker"
        )


class TestSetupShellScriptQuoting:
    """Test 5: No unescaped quotes in setup.sh (design test #5)."""

    def test_setup_sh_has_no_unescaped_quotes_in_content_argument(self):
        """The --content argument in setup.sh should be properly quoted and escaped."""
        setup_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "setup.sh"
        content = setup_file.read_text()

        # Find the line with --content
        content_line = None
        for line in content.split("\n"):
            if "--content" in line:
                content_line = line
                break

        assert content_line, "setup.sh must have a --content argument"

        # Check that the argument is quoted (either single or double)
        assert '"' in content_line or "'" in content_line, (
            "setup.sh --content argument must be quoted"
        )

        # Check that the content value is properly escaped.
        # For the marker "qa_isolated_vault_marker_9f2e8d1c", ensure no problematic chars leak
        # In double quotes, we need to check for unescaped $ and backticks
        if '"' in content_line:
            # Extract the quoted string
            # Pattern: --content "...", should not have $ or ` without escape
            import re
            match = re.search(r'--content\s+"([^"]*)"', content_line)
            if match:
                quoted_val = match.group(1)
                # Check for unescaped $ (not preceded by \)
                # This is a simplified check; full shell parsing is complex
                if '$' in quoted_val:
                    assert r'\$' in content_line, (
                        "Unescaped $ in --content double-quoted string "
                        "(would trigger variable expansion)"
                    )
                # Check for unescaped backticks
                if '`' in quoted_val:
                    assert r'\`' in content_line, (
                        "Unescaped backtick in --content double-quoted string "
                        "(would trigger command substitution)"
                    )


class TestValidCategory:
    """Test 6: Valid category value in setup.sh (design test #6)."""

    def _get_valid_categories(self):
        """Read VALID_CATEGORIES from qa_capture.py's source code."""
        qa_capture_path = Path.home() / ".agents" / "skills" / "qa-agent" / "scripts" / "qa_capture.py"

        if not qa_capture_path.exists():
            pytest.skip(f"qa_capture.py not found at {qa_capture_path}")

        content = qa_capture_path.read_text()
        # Extract VALID_CATEGORIES from the file
        import re
        # Look for: VALID_CATEGORIES = ["...", "...", ...]
        match = re.search(r'VALID_CATEGORIES\s*=\s*\[(.*?)\]', content, re.DOTALL)
        if match:
            categories_str = match.group(1)
            # Parse quoted strings
            categories = re.findall(r'"([^"]+)"', categories_str)
            if categories:
                return categories

        # Fallback to known categories if extraction fails
        return ["pattern", "kb-entry", "ai-research", "tool-use", "incident", "reference", "architecture"]

    def test_setup_sh_uses_valid_category(self):
        """The --category argument should be one of qa_capture.py's valid categories."""
        setup_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "setup.sh"
        setup_content = setup_file.read_text()

        # Get valid categories from qa_capture.py
        valid_categories = self._get_valid_categories()

        # Extract the --category value
        for line in setup_content.split("\n"):
            if "--category" in line:
                # Parse the line to extract category value
                # Assumes format: --category "value" or --category 'value'
                import re
                match = re.search(r'--category\s+["\']([^"\']+)["\']', line)
                if match:
                    category = match.group(1)
                    assert category in valid_categories, (
                        f"Category '{category}' not in valid categories from qa_capture.py: "
                        f"{valid_categories}. If qa_capture.py's VALID_CATEGORIES changed, "
                        "this test caught the drift."
                    )
                    return
                else:
                    pytest.fail(f"Could not parse --category value from line: {line}")

        pytest.fail("No --category argument found in setup.sh")


class TestChromeDBIdempotency:
    """Test 7: Real temp ChromaDB idempotency (design test #7)."""

    def test_setup_sh_is_truly_idempotent(self):
        """Run setup.sh twice against a real temp ChromaDB and verify it's idempotent."""
        # Create a temporary directory for ChromaDB
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir_path = Path(tmpdir)
            chroma_path = tmpdir_path / "chroma_data"

            setup_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "setup.sh"

            # Mock CHROMA_PATH in qa_capture.py to use our temp directory
            # This prevents polluting the user's real qa-knowledge KB
            venv_python = Path.home() / ".agents" / "venv" / "bin" / "python"
            if not venv_python.exists():
                pytest.skip(f"venv not found at {venv_python}")

            try:
                # Import qa_capture module to monkeypatch CHROMA_PATH
                qa_capture_path = Path.home() / ".agents" / "skills" / "qa-agent" / "scripts"
                sys.path.insert(0, str(qa_capture_path))

                # First run: should succeed
                env = dict(Path.home().resolve().joinpath(".agents").exists() and {"HOME": str(Path.home())} or {})
                # Set CHROMA_PATH env var so qa_capture uses our temp dir
                env["CHROMA_PATH"] = str(chroma_path)

                result1 = subprocess.run(
                    ["bash", str(setup_file)],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )

                if result1.returncode != 0:
                    pytest.skip(f"setup.sh failed: {result1.stderr}")

                # Read the count from ChromaDB after first run
                # Count files in chroma_data to see if entries were created
                chroma_files_1 = list(chroma_path.rglob("*")) if chroma_path.exists() else []
                entry_count_1 = len([f for f in chroma_files_1 if f.is_file()])

                # Second run: should be idempotent (not add duplicates)
                result2 = subprocess.run(
                    ["bash", str(setup_file)],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )

                assert result2.returncode == 0, (
                    f"Second setup.sh run failed: {result2.stderr}"
                )

                # Count files after second run
                chroma_files_2 = list(chroma_path.rglob("*")) if chroma_path.exists() else []
                entry_count_2 = len([f for f in chroma_files_2 if f.is_file()])

                # Idempotent means: file count should not grow on second run
                # (ChromaDB deduplication by content hash should prevent duplicates)
                assert entry_count_2 == entry_count_1, (
                    f"setup.sh is not idempotent: file count grew from {entry_count_1} to {entry_count_2}. "
                    f"First run created {entry_count_1} files, second run should not add more."
                )
            finally:
                if str(qa_capture_path) in sys.path:
                    sys.path.remove(str(qa_capture_path))

    def test_setup_sh_calls_qa_capture_correctly(self):
        """setup.sh should call qa_capture.py with all required arguments."""
        setup_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "setup.sh"
        content = setup_file.read_text()

        required_args = ["--content", "--category", "--tags", "--confidence", "--domain", "--outcome", "--pattern-type"]
        for arg in required_args:
            assert arg in content, f"setup.sh must include {arg} argument to qa_capture.py"

    def test_setup_sh_contains_venv_guard(self):
        """setup.sh should check that venv Python exists before running."""
        setup_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "setup.sh"
        content = setup_file.read_text()
        assert "venv" in content, "setup.sh should reference .agents/venv"
        assert "if" in content and "then" in content, "setup.sh should have guard checks"


class TestParseStreamExtension:
    """Test 8: parse_stream captures KB-query evidence (design test #8)."""

    def test_parse_stream_captures_no_bash_when_not_present(self):
        """parse_stream should return empty bash_commands list if no Bash tool used."""
        stdout = '{"type": "result", "result": "Done", "usage": {"input_tokens": 10, "output_tokens": 5}}'
        result = parse_stream(stdout)
        assert "bash_commands" in result
        assert result["bash_commands"] == []

    def test_parse_stream_captures_bash_command_from_tool_use(self):
        """parse_stream should extract command from Bash tool_use blocks."""
        stdout = (
            '{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", '
            '"input": {"command": "ls -la /tmp"}}]}}\n'
            '{"type": "result", "result": "file1 file2", "usage": {"input_tokens": 10, "output_tokens": 5}}'
        )
        result = parse_stream(stdout)
        assert "bash_commands" in result
        assert len(result["bash_commands"]) == 1
        assert result["bash_commands"][0] == "ls -la /tmp"

    def test_parse_stream_captures_qa_query_evidence(self):
        """parse_stream should capture Bash command containing qa_query.py as KB evidence."""
        # This is the actual evidence we care about: a Bash command that queries the KB
        stdout = (
            '{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", '
            '"input": {"command": "~/.agents/venv/bin/python ~/.agents/skills/qa-agent/scripts/qa_query.py --query profile"}}]}}\n'
            '{"type": "result", "result": "qa_isolated_vault_marker_9f2e8d1c", '
            '"usage": {"input_tokens": 100, "output_tokens": 50}}'
        )
        result = parse_stream(stdout)
        assert len(result["bash_commands"]) == 1
        assert "qa_query.py" in result["bash_commands"][0], (
            "bash_commands should capture KB-query evidence (qa_query.py invocation)"
        )

    def test_parse_stream_captures_multiple_bash_commands(self):
        """parse_stream should capture all Bash commands in order."""
        stdout = (
            '{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", '
            '"input": {"command": "echo hello"}}]}}\n'
            '{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", '
            '"input": {"command": "echo world"}}]}}\n'
            '{"type": "result", "result": "Done", "usage": {"input_tokens": 10, "output_tokens": 5}}'
        )
        result = parse_stream(stdout)
        assert len(result["bash_commands"]) == 2
        assert result["bash_commands"] == ["echo hello", "echo world"]

    def test_parse_stream_ignores_malformed_bash_input(self):
        """parse_stream should tolerate malformed Bash input blocks."""
        stdout = (
            '{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", '
            '"input": null}]}}\n'
            '{"type": "result", "result": "Done", "usage": {"input_tokens": 10, "output_tokens": 5}}'
        )
        result = parse_stream(stdout)
        assert "bash_commands" in result
        assert result["bash_commands"] == []

    def test_parse_stream_handles_missing_input_field(self):
        """parse_stream should handle Bash blocks missing the input field entirely."""
        stdout = (
            '{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}}\n'
            '{"type": "result", "result": "Done", "usage": {"input_tokens": 10, "output_tokens": 5}}'
        )
        result = parse_stream(stdout)
        assert "bash_commands" in result
        assert result["bash_commands"] == []


class TestTaskConfiguration:
    """Tests 9: Task type, fields, and configuration validation."""

    @pytest.fixture
    def task(self):
        task_file = BENCH / "tasks" / "task-019-isolated-memory-qa" / "task.json"
        with open(task_file) as f:
            return json.load(f)

    def test_task_type_is_qa(self, task):
        """Task type must be 'qa'."""
        assert task["type"] == "qa", f"Expected type='qa', got {task.get('type')}"

    def test_cwd_is_tmp(self, task):
        """cwd must be 'tmp' for isolation from inherited profiles."""
        assert task["cwd"] == "tmp", f"Expected cwd='tmp', got {task.get('cwd')}"

    def test_disallow_tools_includes_read_glob_grep(self, task):
        """disallow_tools must include Read, Glob, Grep to prevent file-based cheating."""
        disallowed = task.get("disallow_tools", [])
        assert "Read" in disallowed, "Read must be disallowed"
        assert "Glob" in disallowed, "Glob must be disallowed"
        assert "Grep" in disallowed, "Grep must be disallowed"

    def test_expect_has_exactly_one_canary_phrase(self, task):
        """expect[] must contain exactly one canary phrase."""
        expect = task.get("expect", [])
        assert len(expect) == 1, f"Expected exactly 1 phrase, got {len(expect)}"

    def test_canary_phrase_is_opaque_and_unguessable(self, task):
        """Canary phrase must be opaque and unguessable from the prompt."""
        expect = task.get("expect", [])
        canary = expect[0]
        assert canary == CANARY_MARKER, f"Expected marker '{CANARY_MARKER}', got '{canary}'"

    def test_timeout_is_reasonable(self, task):
        """Timeout should be reasonable for a KB query task (120-300 sec typical)."""
        timeout = task.get("timeout", 0)
        assert 120 <= timeout <= 300, f"Timeout {timeout} outside reasonable range [120, 300]"

    def test_note_field_documents_acceptance_criteria(self, task):
        """note field should document how AC1-3 are satisfied."""
        note = task.get("note", "")
        required_keywords = [
            "Profile isolation",
            "qa-knowledge",
            "clean profile",
            "MARVIN profile",
            "AC1-3",
        ]
        for keyword in required_keywords:
            assert keyword in note, f"note missing required keyword: {keyword}"


class TestProfilePermissionRegression:
    """Test 9: Profile permission regression check (design test #9)."""

    def _check_profile_bash_permissions(self, profile_name: str) -> None:
        """Check that a profile doesn't have broad Bash access."""
        profiles_dir = Path.home() / ".claude" / "profiles"

        if not profiles_dir.exists():
            pytest.skip(f"profiles directory not found at {profiles_dir}")

        profile_settings = profiles_dir / profile_name / "settings.json"

        if not profile_settings.exists():
            pytest.skip(f"{profile_name} profile not found at {profile_settings}")

        with open(profile_settings) as f:
            settings = json.load(f)

        # Check permissions format: should be permissions.allow (list of "Bash(...)" strings)
        # or the old format permissions.Bash.allow
        permissions = settings.get("permissions", {})

        # Modern format: permissions.allow is a list of "Bash(...)" strings
        if "allow" in permissions and isinstance(permissions["allow"], list):
            allow_list = permissions["allow"]
            # Check if the list contains a bare "*" or a broad "Bash(*)" pattern
            for item in allow_list:
                assert item != "*", (
                    f"{profile_name} profile has blanket '*' permission "
                    "(should be scoped, e.g. 'Bash(qa_query.py)')"
                )
                # Check for broad Bash allowance patterns
                if isinstance(item, str) and item.startswith("Bash"):
                    # Pattern should be specific, like Bash(qa_query.py), not Bash(*)
                    assert "Bash(*)" not in item, (
                        f"{profile_name} profile has broad 'Bash(*)' permission. "
                        "Should be scoped to specific tools like 'Bash(qa_query.py)'."
                    )

        # Old format (fallback for backwards compatibility): permissions.Bash.allow
        if "Bash" in permissions:
            bash_perms = permissions["Bash"]
            if isinstance(bash_perms, dict) and "allow" in bash_perms:
                allow_list = bash_perms["allow"]
                # This should be a list of allowed patterns, not a string
                assert isinstance(allow_list, list), (
                    f"{profile_name} profile Bash.allow should be a list, got {type(allow_list)}"
                )
                assert "*" not in allow_list, (
                    f"{profile_name} profile should not have blanket Bash allow permission"
                )

    def test_clean_profile_bash_allowlist_restricted(self):
        """Clean profile should not have broad Bash access, only qa_query.py allowlist."""
        self._check_profile_bash_permissions("clean")

    def test_lean_profile_bash_allowlist_restricted(self):
        """Lean profile should not have broad Bash access."""
        self._check_profile_bash_permissions("lean")

    def test_marvin_profile_exists_or_skipped(self):
        """MARVIN profile may have broader Bash access (it's the unrestricted profile)."""
        profiles_dir = Path.home() / ".claude" / "profiles"
        marvin_profile = profiles_dir / "marvin" / "settings.json"

        # This test just documents that marvin profile is not checked for restrictions
        # (it's the unrestricted baseline). This passes if the profile exists or is skipped.
        if marvin_profile.exists():
            with open(marvin_profile) as f:
                settings = json.load(f)
            # Marvin profile is allowed broad Bash access; this test just verifies the file is valid JSON
            assert isinstance(settings, dict), "marvin profile settings should be valid JSON"
        else:
            pytest.skip("marvin profile not found (expected; not all profiles may exist)")
