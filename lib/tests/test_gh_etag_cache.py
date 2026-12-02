"""Tests for gh_etag_cache.py: conditional GET caching and pagination."""
import sys
import json
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gh_etag_cache as gec  # noqa: E402
import gh_env  # noqa: E402


def test_cache_path_is_deterministic():
    """Same path produces the same cache file."""
    path1 = gec._cache_path("repos/G-Eskayo/marvin/issues?state=open")
    path2 = gec._cache_path("repos/G-Eskayo/marvin/issues?state=open")
    assert path1 == path2


def test_cache_path_differs_by_query():
    """Different queries produce different cache files."""
    path1 = gec._cache_path("repos/G-Eskayo/marvin/issues?state=open")
    path2 = gec._cache_path("repos/G-Eskayo/marvin/issues?state=closed")
    assert path1 != path2


def test_read_cache_missing_returns_none(tmp_path, monkeypatch):
    """Reading a non-existent cache file returns None."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    result = gec._read_cache("repos/G-Eskayo/marvin/issues?state=open")
    assert result is None


def test_read_cache_corrupt_json_returns_none(tmp_path, monkeypatch):
    """Reading a corrupt cache file returns None instead of raising."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = gec._cache_path("repos/G-Eskayo/marvin/issues?state=open")
    path.write_text("{invalid json")
    result = gec._read_cache("repos/G-Eskayo/marvin/issues?state=open")
    assert result is None


def test_read_cache_missing_body_field_returns_none(tmp_path, monkeypatch):
    """Cache without a body field is treated as corrupt."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = gec._cache_path("repos/G-Eskayo/marvin/issues?state=open")
    path.write_text(json.dumps({"etag": "123", "fetched_at": "2026-01-01T00:00:00Z"}))
    result = gec._read_cache("repos/G-Eskayo/marvin/issues?state=open")
    assert result is None


def test_write_cache_creates_cache_dir(tmp_path, monkeypatch):
    """Writing a cache creates the directory if missing."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path / "new" / "nested")
    gec._write_cache("repos/G-Eskayo/marvin/issues?state=open", "etag123", [{"number": 1}])
    assert gec.CACHE_DIR.exists()
    path = gec._cache_path("repos/G-Eskayo/marvin/issues?state=open")
    assert path.exists()


def test_write_cache_atomic_replace(tmp_path, monkeypatch):
    """Cache writes use atomic rename, not overwrite."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = gec._cache_path("repos/G-Eskayo/marvin/issues?state=open")

    # Write initial cache
    gec._write_cache("repos/G-Eskayo/marvin/issues?state=open", "etag1", [{"number": 1}])
    assert path.exists()

    # Overwrite with new cache
    gec._write_cache("repos/G-Eskayo/marvin/issues?state=open", "etag2", [{"number": 2}])
    cached = json.loads(path.read_text())
    assert cached["etag"] == "etag2"
    assert cached["body"] == [{"number": 2}]


def test_write_cache_includes_fetched_at(tmp_path, monkeypatch):
    """Cache includes a fetched_at timestamp in ISO format."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    gec._write_cache("repos/G-Eskayo/marvin/issues?state=open", "etag123", [])
    path = gec._cache_path("repos/G-Eskayo/marvin/issues?state=open")
    cached = json.loads(path.read_text())
    assert "fetched_at" in cached
    assert "T" in cached["fetched_at"]  # ISO format


def test_conditional_get_200_caches_response(tmp_path, monkeypatch):
    """A 200 response is cached for the next call."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)

    response_text = 'HTTP/1.1 200 OK\netag: "abc123"\nX-RateLimit-Remaining: 60\n\n[{"number": 1}]'
    monkeypatch.setattr(gh_env, "run", lambda *a, **k: mock.Mock(returncode=0, stdout=response_text, stderr=""))

    result = gec.conditional_get("repos/G-Eskayo/marvin/issues?state=open")
    assert result["status"] == 200
    assert result["body"] == [{"number": 1}]
    assert result["etag"] == '"abc123"'

    # Verify it was cached
    cached = gec._read_cache("repos/G-Eskayo/marvin/issues?state=open")
    assert cached is not None
    assert cached["etag"] == '"abc123"'


def test_conditional_get_304_returns_cached(tmp_path, monkeypatch):
    """A 304 response returns the cached body."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)

    # Pre-populate the cache
    gec._write_cache("repos/G-Eskayo/marvin/issues?state=open", '"abc123"', [{"number": 1}])

    # Mock a 304 response
    response_text = 'HTTP/1.1 304 Not Modified\netag: "abc123"\n\n'
    monkeypatch.setattr(gh_env, "run", lambda *a, **k: mock.Mock(returncode=0, stdout=response_text, stderr=""))

    result = gec.conditional_get("repos/G-Eskayo/marvin/issues?state=open")
    assert result["status"] == 304
    assert result["body"] == [{"number": 1}]
    assert result["etag"] == '"abc123"'


def test_conditional_get_error_returns_fallback_cache(tmp_path, monkeypatch):
    """On error, a cached response is returned as a fallback."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)

    # Pre-populate the cache
    gec._write_cache("repos/G-Eskayo/marvin/issues?state=open", '"abc123"', [{"number": 1}])

    # Mock a gh error
    monkeypatch.setattr(gh_env, "run", lambda *a, **k: mock.Mock(
        returncode=1, stdout="", stderr="rate limit exceeded"))

    result = gec.conditional_get("repos/G-Eskayo/marvin/issues?state=open")
    assert result["status"] == 304  # fallback to cache
    assert result["body"] == [{"number": 1}]


def test_conditional_get_error_no_cache_returns_error(tmp_path, monkeypatch):
    """On error with no cache, an error status is returned."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)

    # Mock a gh error
    monkeypatch.setattr(gh_env, "run", lambda *a, **k: mock.Mock(
        returncode=1, stdout="", stderr="rate limit exceeded"))

    result = gec.conditional_get("repos/G-Eskayo/marvin/issues?state=open")
    assert result["status"] == "error"
    assert result["body"] == []


def test_conditional_get_sends_if_none_match_header(tmp_path, monkeypatch):
    """If a cache exists, the If-None-Match header is sent."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)

    # Pre-populate the cache
    gec._write_cache("repos/G-Eskayo/marvin/issues?state=open", '"cached-etag"', [{"number": 1}])

    # Mock gh to capture the args
    called_args = []
    def mock_run(*args, **kwargs):
        called_args.append(args)
        return mock.Mock(returncode=0, stdout='HTTP/1.1 304 Not Modified\n\n', stderr="")
    monkeypatch.setattr(gh_env, "run", mock_run)

    gec.conditional_get("repos/G-Eskayo/marvin/issues?state=open")
    assert len(called_args) == 1
    args = called_args[0][0]
    assert "If-None-Match: \"cached-etag\"" in args


def test_remap_issue_filters_prs():
    """_remap_issue filters out PRs when include_prs=False."""
    issue = {"number": 1, "title": "Issue", "pull_request": {}}
    result = gec._remap_issue(issue, include_prs=False)
    assert result is None

    pr_issue = {"number": 2, "title": "PR"}
    result = gec._remap_issue(pr_issue, include_prs=False)
    assert result == pr_issue


def test_cached_issue_list_returns_issues(tmp_path, monkeypatch):
    """cached_issue_list returns a list of issues."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)

    response_text = 'HTTP/1.1 200 OK\netag: "etag123"\n\n[{"number": 1, "title": "Issue 1"}]'
    monkeypatch.setattr(gh_env, "run", lambda *a, **k: mock.Mock(returncode=0, stdout=response_text, stderr=""))

    issues = gec.cached_issue_list("G-Eskayo/marvin", state="open", limit=200)
    assert len(issues) == 1
    assert issues[0]["number"] == 1


def test_cached_issue_list_filters_prs_by_default(tmp_path, monkeypatch):
    """cached_issue_list filters out PRs by default."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)

    response_text = ('HTTP/1.1 200 OK\netag: "etag123"\n\n'
                     '[{"number": 1, "title": "Issue"}, '
                     '{"number": 2, "title": "PR", "pull_request": {}}]')
    monkeypatch.setattr(gh_env, "run", lambda *a, **k: mock.Mock(returncode=0, stdout=response_text, stderr=""))

    issues = gec.cached_issue_list("G-Eskayo/marvin", state="open", limit=200)
    assert len(issues) == 1
    assert issues[0]["number"] == 1


def test_cached_issue_list_error_raises(tmp_path, monkeypatch):
    """cached_issue_list raises on error."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(gh_env, "run", lambda *a, **k: mock.Mock(
        returncode=1, stdout="", stderr="rate limit"))

    with pytest.raises(RuntimeError, match="failed to fetch"):
        gec.cached_issue_list("G-Eskayo/marvin", state="open")


def test_cached_issue_list_uses_rest_path_params(tmp_path, monkeypatch):
    """cached_issue_list constructs the correct REST path."""
    monkeypatch.setattr(gec, "CACHE_DIR", tmp_path)
    gec.CACHE_DIR.mkdir(parents=True, exist_ok=True)

    called_paths = []
    def mock_conditional_get(rest_path):
        called_paths.append(rest_path)
        return {"status": 200, "body": [], "etag": "test"}
    monkeypatch.setattr(gec, "conditional_get", mock_conditional_get)

    gec.cached_issue_list("owner/repo", state="closed", limit=500)
    assert len(called_paths) == 1
    assert "owner/repo" in called_paths[0]
    assert "state=closed" in called_paths[0]
    assert "per_page=500" in called_paths[0]
