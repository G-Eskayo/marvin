"""Auto-resolution of brief conflicts based on which machine claims 'primary' (ADR 0084)."""
import subprocess
from pathlib import Path
import code_sync as cs


def test_brief_day_re_matches_valid_paths():
    """BRIEF_DAY_RE matches briefs/YYYY-MM-DD.md and briefs/YYYY-MM-DD.built-by."""
    assert cs.BRIEF_DAY_RE.match("briefs/2026-10-09.md")
    assert cs.BRIEF_DAY_RE.match("briefs/2026-10-09.built-by")
    assert not cs.BRIEF_DAY_RE.match("briefs/2026-10-09.read")
    assert not cs.BRIEF_DAY_RE.match("other/2026-10-09.md")


def test_auto_resolvable_includes_briefs(tmp_path):
    """_auto_resolvable returns True for briefs in .claude repo."""
    repo = tmp_path / ".claude"
    repo.mkdir()
    assert cs._auto_resolvable(repo, "briefs/2026-10-09.md")
    assert cs._auto_resolvable(repo, "briefs/2026-10-09.built-by")


def test_auto_resolvable_excludes_briefs_outside_claude(tmp_path):
    """_auto_resolvable returns False for briefs outside .claude repo."""
    repo = tmp_path / ".agents"
    repo.mkdir()
    assert not cs._auto_resolvable(repo, "briefs/2026-10-09.md")


def test_brief_pick_side_exists():
    """_brief_pick_side function is defined and callable."""
    assert hasattr(cs, '_brief_pick_side')
    assert callable(cs._brief_pick_side)


def test_brief_pick_side_parses_reason_field_not_substring_match(tmp_path):
    """_brief_pick_side parses the reason field, not substring match."""
    repo = tmp_path / ".claude"
    repo.mkdir()
    (repo / ".git").mkdir()

    # Create a mock repo with git
    subprocess.run(["git", "init"], cwd=repo, capture_output=True)

    # Create a brief conflict: .built-by exists on both sides
    # Ours says "primary", theirs says "fallback: covering for the primary"
    builtin_path = "briefs/2026-10-09.built-by"
    (repo / "briefs").mkdir(parents=True)

    # Set up unmerged index stages (simulated via git update-index)
    ours_content = b"mac-mini: primary\n"
    theirs_content = b"macbook: fallback: covering for the primary\n"
    base_content = b"unset-yet: primary\n"

    # Stage the base, ours, theirs versions
    subprocess.run(["git", "update-index", "--cacheinfo", "100644,0000000000000000000000000000000000000000,briefs/2026-10-09.built-by"],
                   cwd=repo, capture_output=True)
    subprocess.run(["git", "hash-object", "-w", "--stdin"], input=base_content, cwd=repo, capture_output=True)

    # For this test, we'll mock _blob directly
    blobs = {
        f":1:{builtin_path}": base_content.decode(),
        f":2:{builtin_path}": ours_content.decode(),
        f":3:{builtin_path}": theirs_content.decode(),
    }

    def mock_blob(repo, spec):
        return blobs.get(spec)

    original_blob = cs._blob
    cs._blob = mock_blob
    try:
        # _brief_pick_side should return "ours" because only ours has "primary" as the reason
        result = cs._brief_pick_side(repo, "2026-10-09")
        assert result == "ours", f"Expected 'ours' but got {result}"
    finally:
        cs._blob = original_blob


def test_brief_pick_side_falls_back_to_head_when_stages_missing(tmp_path):
    """_brief_pick_side falls back to HEAD and MERGE_HEAD when stage blobs missing."""
    repo = tmp_path / ".claude"
    repo.mkdir()
    (repo / ".git").mkdir()

    builtin_path = "briefs/2026-10-09.built-by"
    (repo / "briefs").mkdir(parents=True)

    ours_content = "mac-mini: primary\n"
    theirs_content = "macbook: fallback: reason\n"

    # Mock _blob to return None for stages (they don't exist)
    # but return fallback content for HEAD/MERGE_HEAD
    blobs = {
        f":2:{builtin_path}": None,
        f":3:{builtin_path}": None,
        f"HEAD:{builtin_path}": ours_content,
        f"MERGE_HEAD:{builtin_path}": theirs_content,
    }

    def mock_blob(repo, spec):
        return blobs.get(spec)

    original_blob = cs._blob
    cs._blob = mock_blob
    try:
        result = cs._brief_pick_side(repo, "2026-10-09")
        assert result == "ours"
    finally:
        cs._blob = original_blob


def test_brief_pick_side_returns_none_when_both_primary(tmp_path):
    """_brief_pick_side returns None when both sides claim primary (ambiguous)."""
    repo = tmp_path / ".claude"
    repo.mkdir()

    builtin_path = "briefs/2026-10-09.built-by"

    blobs = {
        f":2:{builtin_path}": "mac-mini: primary\n",
        f":3:{builtin_path}": "macbook: primary\n",
    }

    def mock_blob(repo, spec):
        return blobs.get(spec)

    original_blob = cs._blob
    cs._blob = mock_blob
    try:
        result = cs._brief_pick_side(repo, "2026-10-09")
        assert result is None
    finally:
        cs._blob = original_blob


def test_brief_pick_side_returns_none_when_neither_primary(tmp_path):
    """_brief_pick_side returns None when neither side claims primary."""
    repo = tmp_path / ".claude"
    repo.mkdir()

    builtin_path = "briefs/2026-10-09.built-by"

    blobs = {
        f":2:{builtin_path}": "mac-mini: fallback: reason\n",
        f":3:{builtin_path}": "macbook: fallback: reason\n",
    }

    def mock_blob(repo, spec):
        return blobs.get(spec)

    original_blob = cs._blob
    cs._blob = mock_blob
    try:
        result = cs._brief_pick_side(repo, "2026-10-09")
        assert result is None
    finally:
        cs._blob = original_blob


def test_resolve_scoped_conflicts_computes_brief_choices_before_staging(tmp_path, monkeypatch):
    """_resolve_scoped_conflicts computes brief choices before staging any files, picking the primary builder."""
    repo = tmp_path / ".claude"
    repo.mkdir()
    (repo / "briefs").mkdir()

    # Mock UNION_REPO_NAME so _auto_resolvable returns True
    monkeypatch.setattr(cs, "UNION_REPO_NAME", ".claude")

    builtin_day = "2026-10-09"
    md_path = f"briefs/{builtin_day}.md"
    builtin_path = f"briefs/{builtin_day}.built-by"

    base_md = "# Brief\n"
    ours_md = "# Brief\nMini content\n"
    theirs_md = "# Brief\nBook content\n"

    base_builtin = "init: fallback\n"
    ours_builtin = "mac-mini: primary\n"
    theirs_builtin = "macbook: fallback: reason\n"

    # Write conflict markers to disk (as if from an in-progress merge)
    (repo / md_path).write_text(f"<<<<<<< HEAD\n{ours_md}=======\n{theirs_md}>>>>>>>\n")
    (repo / builtin_path).write_text(f"<<<<<<< HEAD\n{ours_builtin}=======\n{theirs_builtin}>>>>>>>\n")

    # Mock _unmerged to return our test files
    def mock_unmerged(r):
        return [md_path, builtin_path] if r == repo else []

    # Mock _blob to return the index stages
    def mock_blob(r, spec):
        blobs = {
            f":1:{md_path}": base_md,
            f":2:{md_path}": ours_md,
            f":3:{md_path}": theirs_md,
            f":1:{builtin_path}": base_builtin,
            f":2:{builtin_path}": ours_builtin,
            f":3:{builtin_path}": theirs_builtin,
        }
        return blobs.get(spec)

    monkeypatch.setattr(cs, "_unmerged", mock_unmerged)
    monkeypatch.setattr(cs, "_blob", mock_blob)

    # Test _resolve_scoped_conflicts
    result = cs._resolve_scoped_conflicts(repo)

    # Should return a list of review items (empty for briefs, since they're auto-resolved without human follow-up)
    assert isinstance(result, list)
    # No review items should be present for briefs
    brief_review_items = [item for item in result if item.get("file") in (md_path, builtin_path)]
    assert len(brief_review_items) == 0, f"Briefs should not generate review items, but got: {brief_review_items}"

    # Verify the ours version was picked (since ours is primary)
    assert (repo / md_path).read_text() == ours_md
    assert (repo / builtin_path).read_text() == ours_builtin
