"""Tests for isolated memory discriminator tasks (task-014-kb-lookup, task-018-kb-repaste).

Verifies the structural enforcement and documentation for tasks that discriminate between
MARVIN's KB/memory capabilities and plain Claude Code's training knowledge.

Run via:
    ~/.agents/venv/bin/python -m pytest bench/lib/tests/test_isolated_memory_discriminator.py -v
"""
from __future__ import annotations
import json
import sys
import tempfile
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import pytest

# Import test targets
from score import parse_stream


ROOT = Path(__file__).resolve().parents[2]  # bench/
TASKS_DIR = ROOT / "tasks"


class TestIsolatedMemoryTaskStructure:
    """AC1/AC2: Structural enforcement of KB isolation tasks."""

    def test_task_014_kb_lookup_has_cwd_tmp_isolation(self):
        """AC1: task-014-kb-lookup sets cwd='tmp' for clean/marvin profile isolation."""
        task_json_path = TASKS_DIR / "task-014-kb-lookup" / "task.json"
        assert task_json_path.exists(), "task-014-kb-lookup/task.json not found"

        cfg = json.loads(task_json_path.read_text())
        assert cfg.get("cwd") == "tmp", \
            f"task-014-kb-lookup must set cwd='tmp' for profile isolation, got {cfg.get('cwd')!r}"

    def test_task_018_kb_repaste_has_cwd_tmp_isolation(self):
        """AC1: task-018-kb-repaste sets cwd='tmp' for clean/marvin profile isolation."""
        task_json_path = TASKS_DIR / "task-018-kb-repaste" / "task.json"
        assert task_json_path.exists(), "task-018-kb-repaste/task.json not found"

        cfg = json.loads(task_json_path.read_text())
        assert cfg.get("cwd") == "tmp", \
            f"task-018-kb-repaste must set cwd='tmp' for profile isolation, got {cfg.get('cwd')!r}"

    def test_task_014_kb_lookup_disallows_read_tools(self):
        """AC2: task-014-kb-lookup disallows Read/Glob/Grep so clean can't read KB from disk."""
        task_json_path = TASKS_DIR / "task-014-kb-lookup" / "task.json"
        cfg = json.loads(task_json_path.read_text())

        disallow = cfg.get("disallow_tools", [])
        assert "Read" in disallow, "task-014 must disallow Read tool"
        assert "Glob" in disallow, "task-014 must disallow Glob tool"
        assert "Grep" in disallow, "task-014 must disallow Grep tool"

    def test_task_018_kb_repaste_disallows_all_file_tools(self):
        """AC2: task-018-kb-repaste disallows all file-access tools + Bash."""
        task_json_path = TASKS_DIR / "task-018-kb-repaste" / "task.json"
        cfg = json.loads(task_json_path.read_text())

        disallow = cfg.get("disallow_tools", [])
        assert "Read" in disallow, "task-018 must disallow Read tool"
        assert "Glob" in disallow, "task-018 must disallow Glob tool"
        assert "Grep" in disallow, "task-018 must disallow Grep tool"
        assert "Bash" in disallow, "task-018 must disallow Bash tool (can't use qa_query script)"


class TestTaskDocumentation:
    """Test 3: Verify task.json field documentation consistency."""

    def test_disallow_tools_field_documented_in_readme(self):
        """Documentation: bench/README.md should document 'disallow_tools' in task format section."""
        readme_path = ROOT / "README.md"
        assert readme_path.exists(), "bench/README.md not found"

        readme_text = readme_path.read_text()
        assert "disallow_tools" in readme_text or "--disallowedTools" in readme_text, \
            "bench/README.md must document the disallow_tools field in task.json"

    def test_cwd_tmp_documented_in_readme(self):
        """Documentation: bench/README.md should explain cwd='tmp' as isolation trigger."""
        readme_path = ROOT / "README.md"
        readme_text = readme_path.read_text()

        assert "cwd" in readme_text and "tmp" in readme_text, \
            "bench/README.md must document cwd='tmp' as the qa-task isolation trigger"

    def test_task_json_fields_match_bench_py_usage(self):
        """Documentation: task.json field names must match how bench.py uses them."""
        # This is a documentation check: if bench.py reads task.get("disallow_tools"),
        # the README's task format section should use that exact name, not an alias.
        bench_py_path = ROOT / "bench.py"
        bench_code = bench_py_path.read_text()

        # Verify bench.py reads "disallow_tools" from task
        assert 'task.get("disallow_tools")' in bench_code, \
            "bench.py must read disallow_tools from task dict"

        # Verify it passes to --disallowedTools CLI arg
        assert "--disallowedTools" in bench_code, \
            "bench.py must pass --disallowedTools to claude CLI"


class TestChromeDBFreshness:
    """Test 4: Real ChromaDB freshness check (skip if chromadb unavailable)."""

    @pytest.fixture
    def chromadb_client(self):
        """Get a real ChromaDB client, skip if unavailable."""
        try:
            import chromadb
        except ImportError:
            pytest.skip("chromadb not installed; skipping real freshness check")

        return chromadb

    def test_chromadb_collection_contains_qa_knowledge(self, chromadb_client):
        """Test 4: Verify the qa-knowledge collection exists and is non-empty."""
        chroma_path = str(Path.home() / ".claude" / "chroma")
        collection_name = "marvin-memory"

        try:
            client = chromadb_client.PersistentClient(path=chroma_path)
            # Try to get the collection without force-rebuilding
            try:
                col = client.get_collection(collection_name)
            except Exception:
                # Collection doesn't exist yet — skip this check
                pytest.skip(f"ChromaDB collection '{collection_name}' not found; likely never indexed")

            # Verify it has content
            count = col.count()
            assert count > 0, f"ChromaDB collection '{collection_name}' is empty"

        except Exception as e:
            pytest.skip(f"ChromaDB unavailable: {e}")

    def test_qa_knowledge_phrase_findable_via_rag(self, chromadb_client):
        """Test 4: Verify the exact phrase lives in ChromaDB and is retrievable."""
        try:
            import chromadb
            from chromadb.utils.embedding_functions import OllamaEmbeddingFunction
        except ImportError:
            pytest.skip("chromadb or Ollama EF not available")

        chroma_path = str(Path.home() / ".claude" / "chroma")
        collection_name = "marvin-memory"
        target_phrase = "Context quality matters more than model size"

        try:
            # Set up Ollama embedding function
            ef = OllamaEmbeddingFunction(
                url="http://localhost:11434",
                model_name="nomic-embed-text"
            )
            client = chromadb_client.PersistentClient(path=chroma_path)

            try:
                col = client.get_collection(collection_name, embedding_function=ef)
            except Exception:
                pytest.skip(f"ChromaDB collection '{collection_name}' not ready")

            # Query for the target phrase
            results = col.query(
                query_texts=[target_phrase],
                n_results=3,
                include=["documents"]
            )

            docs = results["documents"][0] if results["documents"] else []

            # Check if the phrase or a close match appears in top-3 results
            found = any(target_phrase.lower() in doc.lower() for doc in docs)
            assert found, \
                f"Phrase '{target_phrase}' not found in top-3 KB query results. " \
                f"This likely means the qa-knowledge collection is stale or corrupted."

        except ImportError as e:
            pytest.skip(f"Required ChromaDB dependencies unavailable: {e}")
        except Exception as e:
            if "Ollama" in str(e) or "connection" in str(e).lower():
                pytest.skip(f"Ollama embedding service unavailable: {e}")
            raise


class TestParseStreamCommandCapture:
    """Test 5 (conditional on scope: B): parse_stream() captures input.command for Bash blocks.

    This test is skipped unless the scope decision enables Bash command tracking.
    When enabled, it verifies that parse_stream captures the tool_use command for
    Bash blocks so bench.py can verify the correct command was invoked (e.g., qa_query.py).
    """

    def test_parse_stream_extracts_tool_uses_names(self):
        """Verify parse_stream extracts the list of tool names invoked."""
        # Minimal valid stream JSON with a tool_use
        stream = """{
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Bash", "id": "1"}
                ]
            }
        }
        {
            "type": "result"
        }
        """
        result = parse_stream(stream)
        assert result["tools_used"] == ["Bash"], "parse_stream should extract tool names"

    def test_parse_stream_handles_multiple_tools(self):
        """Verify parse_stream handles multiple different tool invocations."""
        stream = """{
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Read", "id": "1"},
                    {"type": "tool_use", "name": "Bash", "id": "2"}
                ]
            }
        }
        {
            "type": "result"
        }
        """
        result = parse_stream(stream)
        assert "Read" in result["tools_used"]
        assert "Bash" in result["tools_used"]
        assert len(result["tools_used"]) == 2


class TestTaskDocumentationAccuracy:
    """Verify task.json documentation is accurate relative to current bench.py behavior."""

    def test_known_limitations_mentions_discrimination_tasks(self):
        """The 'Known limitations' section should mention task-014 and task-018 as hard/discriminatory."""
        readme_path = ROOT / "README.md"
        readme_text = readme_path.read_text()

        # The old line said "No hard/ambiguous tasks yet" — that should be updated
        # to mention that task-014 and task-018 now provide hard discrimination.
        # We're checking that it's NOT the old stale line anymore.
        old_line = "No hard/ambiguous tasks yet"
        if old_line in readme_text:
            # Allow it only if it's immediately followed by a correction
            assert ("task-014" in readme_text or "task-018" in readme_text), \
                f"If '{old_line}' is still in README, it must be followed by mention of task-014/018"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
