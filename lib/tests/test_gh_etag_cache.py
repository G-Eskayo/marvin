"""ETag-based GitHub API caching: conditional requests, pagination, field remapping."""
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gh_etag_cache as cache  # noqa: E402


def issue(n, title="t", created="2026-10-01T00:00:00Z", is_pr=False):
    """Mock issue/PR dict."""
    return {
        "number": n,
        "title": title,
        "created_at": created,
        "updated_at": created,
        "body": f"Issue {n}",
        "labels": [],
        **({"pullRequest": {}} if is_pr else {})
    }


class TestConditionalGet:
    """conditional_get handles 200, 304, and errors correctly."""

    def test_200_response_caches_and_returns_body(self, tmp_path, monkeypatch):
        """200 response: parse body, extract ETag, cache it."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        response = "HTTP/1.1 200 OK\nETag: \"abc123\"\nContent-Type: application/json\n\n[{\"number\": 1, \"title\": \"t\"}]"
        with patch("gh_env.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = response

            body, link = cache.conditional_get("repos/o/a/issues")

        assert body == [{"number": 1, "title": "t"}]
        assert link == ""
        # Verify cache was written
        cache_file = cache._cache_path("repos/o/a/issues")
        assert cache_file.exists()
        cached = cache._read_cache(cache_file)
        assert cached["etag"] == "\"abc123\""

    def test_304_returns_cached_body(self, tmp_path, monkeypatch):
        """304 response: return cached body without overwriting it."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        # Pre-cache something
        cache_file = cache._cache_path("repos/o/a/issues")
        cache._write_cache(cache_file, "\"etag123\"", [{"number": 42}], "2026-10-01T00:00:00Z")

        response = "HTTP/1.1 304 Not Modified\nETag: \"etag123\"\n\n"
        with patch("gh_env.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = response

            body, link = cache.conditional_get("repos/o/a/issues")

        assert body == [{"number": 42}]
        assert link == ""

    def test_304_without_cache_returns_empty(self, tmp_path, monkeypatch):
        """304 response with no prior cache: return empty list (edge case)."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        response = "HTTP/1.1 304 Not Modified\nETag: \"etag123\"\n\n"
        with patch("gh_env.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = response

            body, link = cache.conditional_get("repos/o/a/issues")

        assert body == []
        assert link == ""

    def test_sends_if_none_match_header_when_cached(self, tmp_path, monkeypatch):
        """conditional_get sends If-None-Match header if cache exists."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        # Pre-cache
        cache_file = cache._cache_path("repos/o/a/issues")
        cache._write_cache(cache_file, "\"cached_etag\"", [], "2026-10-01T00:00:00Z")

        response = "HTTP/1.1 200 OK\nETag: \"new_etag\"\n\n[]"
        with patch("gh_env.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = response

            cache.conditional_get("repos/o/a/issues")

            # Check that -H If-None-Match was passed
            args = mock_run.call_args[0][0]
            assert "-H" in args
            idx = args.index("-H")
            assert 'If-None-Match: "cached_etag"' in args[idx + 1]

    def test_link_header_extraction(self, tmp_path, monkeypatch):
        """200 response with Link header: return link."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        response = ('HTTP/1.1 200 OK\nETag: "e1"\n'
                   'Link: <https://api.github.com/repos/o/a/issues?page=2>; rel="next", <https://api.github.com/repos/o/a/issues?page=5>; rel="last"\n'
                   'Content-Type: application/json\n\n'
                   '[{"number": 1}]')
        with patch("gh_env.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = response

            body, link = cache.conditional_get("repos/o/a/issues")

        assert link == '<https://api.github.com/repos/o/a/issues?page=2>; rel="next", <https://api.github.com/repos/o/a/issues?page=5>; rel="last"'

    def test_raises_on_nonzero_returncode(self, tmp_path, monkeypatch):
        """gh api failure (nonzero): raise RuntimeError."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        with patch("gh_env.run") as mock_run:
            mock_run.return_value.returncode = 1
            mock_run.return_value.stderr = "not found"

            with pytest.raises(RuntimeError, match="gh api failed"):
                cache.conditional_get("repos/o/bad/issues")

    def test_raises_on_unexpected_status_code(self, tmp_path, monkeypatch):
        """Non-200/304 status code: raise RuntimeError."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        response = "HTTP/1.1 404 Not Found\n\n"
        with patch("gh_env.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = response

            with pytest.raises(RuntimeError, match="unexpected status 404"):
                cache.conditional_get("repos/o/bad/issues")


class TestRemapIssue:
    """_remap_issue translates fields and filters PRs."""

    def test_remap_created_at_to_camelcase(self):
        """Translate created_at → createdAt."""
        result = cache._remap_issue({
            "number": 1,
            "title": "t",
            "created_at": "2026-10-01T00:00:00Z",
            "updated_at": "2026-10-02T00:00:00Z",
            "body": "text"
        })
        assert result["createdAt"] == "2026-10-01T00:00:00Z"
        assert result["updatedAt"] == "2026-10-02T00:00:00Z"

    def test_body_null_becomes_empty_string(self):
        """body: null → empty string."""
        result = cache._remap_issue({
            "number": 1,
            "title": "t",
            "created_at": "2026-10-01T00:00:00Z",
            "updated_at": "2026-10-01T00:00:00Z",
            "body": None
        })
        assert result["body"] == ""

    def test_filters_prs(self):
        """Issue with pull_request or pullRequest field: return None (filter out)."""
        result = cache._remap_issue({
            "number": 1,
            "title": "t",
            "pull_request": {}
        })
        assert result is None

        result = cache._remap_issue({
            "number": 2,
            "title": "t",
            "pullRequest": {}
        })
        assert result is None

    def test_preserves_other_fields(self):
        """All other fields preserved as-is."""
        result = cache._remap_issue({
            "number": 42,
            "title": "my issue",
            "created_at": "2026-10-01T00:00:00Z",
            "updated_at": "2026-10-01T00:00:00Z",
            "labels": [{"name": "bug"}],
            "state": "open"
        })
        assert result["number"] == 42
        assert result["title"] == "my issue"
        assert result["labels"] == [{"name": "bug"}]
        assert result["state"] == "open"


class TestExtractNextLink:
    """_extract_next_link parses Link headers for rel="next"."""

    def test_extracts_next_url(self):
        """Extract URL with rel="next"."""
        link = '<https://api.github.com/repos/o/a/issues?page=2>; rel="next", <https://api.github.com/repos/o/a/issues?page=5>; rel="last"'
        result = cache._extract_next_link(link)
        assert result == "https://api.github.com/repos/o/a/issues?page=2"

    def test_empty_string_on_no_next(self):
        """No rel="next": empty string."""
        link = '<https://api.github.com/repos/o/a/issues?page=5>; rel="last"'
        result = cache._extract_next_link(link)
        assert result == ""

    def test_empty_on_empty_input(self):
        """Empty link header: empty string."""
        result = cache._extract_next_link("")
        assert result == ""


class TestCachedIssueList:
    """cached_issue_list: pagination, remapping, filtering."""

    def test_single_page_no_next_link(self, tmp_path, monkeypatch):
        """Single page (no rel="next"): return all remapped issues."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        response = ('HTTP/1.1 200 OK\nETag: "e1"\nContent-Type: application/json\n\n'
                   '[{"number": 1, "title": "t1", "created_at": "2026-10-01T00:00:00Z", "updated_at": "2026-10-01T00:00:00Z", "body": "b1"}]')
        with patch("gh_env.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = response

            result = cache.cached_issue_list("o/a", state="open", limit=200)

        assert len(result) == 1
        assert result[0]["number"] == 1
        assert result[0]["createdAt"] == "2026-10-01T00:00:00Z"

    def test_pagination_via_link_header(self, tmp_path, monkeypatch):
        """Multiple pages via Link header: combine all results."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        page1 = ('HTTP/1.1 200 OK\nETag: "e1"\n'
                'Link: <https://api.github.com/repos/o/a/issues?state=open&per_page=100&page=2>; rel="next"\n'
                'Content-Type: application/json\n\n'
                '[{"number": 1, "title": "t1", "created_at": "2026-10-01T00:00:00Z", "updated_at": "2026-10-01T00:00:00Z", "body": ""}]')
        page2 = ('HTTP/1.1 200 OK\nETag: "e2"\n'
                'Content-Type: application/json\n\n'
                '[{"number": 2, "title": "t2", "created_at": "2026-10-02T00:00:00Z", "updated_at": "2026-10-02T00:00:00Z", "body": ""}]')

        with patch("gh_env.run") as mock_run:
            mock_run.side_effect = [
                type('Response', (), {'returncode': 0, 'stdout': page1})(),
                type('Response', (), {'returncode': 0, 'stdout': page2})(),
            ]

            result = cache.cached_issue_list("o/a", state="open", limit=200)

        assert len(result) == 2
        assert result[0]["number"] == 1
        assert result[1]["number"] == 2

    def test_filters_prs_during_list(self, tmp_path, monkeypatch):
        """Issues and PRs mixed: only issues returned."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        response = ('HTTP/1.1 200 OK\nETag: "e1"\nContent-Type: application/json\n\n'
                   '[{"number": 1, "title": "issue", "created_at": "2026-10-01T00:00:00Z", "updated_at": "2026-10-01T00:00:00Z", "body": ""},'
                   ' {"number": 2, "title": "pr", "pullRequest": {}, "created_at": "2026-10-02T00:00:00Z", "updated_at": "2026-10-02T00:00:00Z"},'
                   ' {"number": 3, "title": "issue2", "created_at": "2026-10-03T00:00:00Z", "updated_at": "2026-10-03T00:00:00Z", "body": ""}]')
        with patch("gh_env.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = response

            result = cache.cached_issue_list("o/a", state="open", limit=200)

        assert len(result) == 2
        assert result[0]["number"] == 1
        assert result[1]["number"] == 3

    def test_respects_limit(self, tmp_path, monkeypatch):
        """Stops at limit even if more pages exist."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        page1 = ('HTTP/1.1 200 OK\nETag: "e1"\n'
                'Link: <https://api.github.com/repos/o/a/issues?page=2>; rel="next"\n'
                'Content-Type: application/json\n\n'
                '[' + ','.join(f'{{"number": {i}, "title": "t", "created_at": "2026-10-01T00:00:00Z", "updated_at": "2026-10-01T00:00:00Z", "body": ""}}' for i in range(1, 101)) + ']')

        with patch("gh_env.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = page1

            result = cache.cached_issue_list("o/a", state="open", limit=50)

        assert len(result) == 50

    def test_raises_on_fetch_failure(self, tmp_path, monkeypatch):
        """GitHub error: raise RuntimeError."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        with patch("gh_env.run") as mock_run:
            mock_run.return_value.returncode = 1
            mock_run.return_value.stderr = "rate limit"

            with pytest.raises(RuntimeError, match="Failed to fetch"):
                cache.cached_issue_list("o/bad", state="open")


class TestCacheIsolation:
    """conftest's _isolate_github_usage fixture isolates cache."""

    def test_cache_dir_isolated(self, tmp_path, monkeypatch):
        """CACHE_DIR can be overridden for tests."""
        test_cache = tmp_path / "test-cache"
        monkeypatch.setattr(cache, "CACHE_DIR", test_cache)

        # Write and read
        cache_file = cache._cache_path("test/path")
        assert str(cache_file).startswith(str(test_cache))

        cache._write_cache(cache_file, "\"etag\"", [{"n": 1}], "2026-10-01T00:00:00Z")
        cached = cache._read_cache(cache_file)
        assert cached["body"] == [{"n": 1}]


class TestFakeCHIntegration:
    """Test with fake gh on PATH (from conftest's _no_real_github fixture)."""

    def test_raises_when_gh_blocked(self, tmp_path, monkeypatch):
        """Blocked gh on PATH: RuntimeError."""
        monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")

        # The conftest fixture puts a fake gh that always fails at the start of PATH.
        # This test runs with that fixture active, so gh calls fail.
        with pytest.raises(RuntimeError):
            cache.cached_issue_list("o/a", state="open")
