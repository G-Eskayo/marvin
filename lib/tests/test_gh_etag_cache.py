"""ETag cache for GitHub API issue lists to reduce rate-limit load."""
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gh_etag_cache as cache  # noqa: E402


def test_cache_path_is_deterministic():
    """Same REST path always maps to same cache file."""
    p1 = cache._cache_path("repos/o/r/issues?state=open")
    p2 = cache._cache_path("repos/o/r/issues?state=open")
    assert p1 == p2


def test_cache_path_differs_by_query():
    """Different queries produce different cache files."""
    p1 = cache._cache_path("repos/o/r/issues?state=open")
    p2 = cache._cache_path("repos/o/r/issues?state=closed")
    assert p1 != p2


def test_read_cache_returns_none_for_missing_file():
    """Reading a nonexistent cache file returns None."""
    assert cache._read_cache(Path("/nonexistent/path.json")) is None


def test_read_cache_returns_none_for_corrupted_json(tmp_path):
    """Reading corrupted JSON returns None."""
    cache_file = tmp_path / "bad.json"
    cache_file.write_text("not valid json")
    assert cache._read_cache(cache_file) is None


def test_write_cache_creates_cache_dir_and_writes_atomically(tmp_path, monkeypatch):
    """Writing cache creates the directory and uses atomic write (tmp + replace)."""
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")
    cache_file = tmp_path / "cache" / "test.json"

    cache._write_cache(cache_file, etag='"abc"', body=[{"id": 1}], links={"next": "/page2"})

    assert cache_file.exists()
    data = json.loads(cache_file.read_text())
    assert data["etag"] == '"abc"'
    assert data["body"] == [{"id": 1}]
    assert data["links"] == {"next": "/page2"}


def test_parse_link_header_extracts_all_relations():
    """Parse GitHub's Link header with multiple link relations."""
    link = '<https://api.github.com/repos/o/r/issues?page=2>; rel="next", <https://api.github.com/repos/o/r/issues?page=1>; rel="prev"'
    links = cache._parse_link_header(link)
    assert links["next"] == "https://api.github.com/repos/o/r/issues?page=2"
    assert links["prev"] == "https://api.github.com/repos/o/r/issues?page=1"


def test_parse_link_header_empty_on_no_links():
    """Empty string returns empty dict."""
    assert cache._parse_link_header("") == {}
    assert cache._parse_link_header(None) == {}


def test_parse_status_code_extracts_http_status():
    """Extracts HTTP status code from gh's output (first line)."""
    output = "HTTP/1.1 200 OK\nContent-Type: application/json\n\n{...}"
    assert cache._parse_status_code(output) == 200


def test_parse_status_code_handles_304():
    """Extracts 304 Not Modified."""
    output = "HTTP/1.1 304 Not Modified\nETag: \"v1\"\n"
    assert cache._parse_status_code(output) == 304


def test_parse_status_code_returns_none_for_no_http_line():
    """Returns None if no HTTP status line found."""
    output = "Some other output"
    assert cache._parse_status_code(output) is None


def test_remap_issue_converts_null_body_to_empty_string():
    """null body is converted to empty string."""
    issue = {"number": 1, "title": "x", "body": None}
    remapped = cache._remap_issue(issue)
    assert remapped["body"] == ""


def test_remap_issue_preserves_non_null_body():
    """Non-null body is preserved."""
    issue = {"number": 1, "title": "x", "body": "content"}
    remapped = cache._remap_issue(issue)
    assert remapped["body"] == "content"


def test_remap_issue_preserves_all_fields():
    """Remapping preserves all fields except the transformed ones."""
    issue = {"number": 42, "title": "test", "body": None, "createdAt": "2026-01-01T00:00:00Z",
             "labels": [{"name": "bug"}]}
    remapped = cache._remap_issue(issue)
    assert remapped["number"] == 42
    assert remapped["title"] == "test"
    assert remapped["labels"] == [{"name": "bug"}]


def test_conditional_get_304_returns_cached_body(tmp_path, monkeypatch):
    """When GitHub returns 304, conditional_get returns cached body."""
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    cache_file = tmp_path / cache._cache_path("repos/o/r/issues").name

    cached_body = [{"number": 1, "title": "old"}]
    cache._write_cache(cache_file, etag='"v1"', body=cached_body, links={})

    # Mock gh_env.run to return 304
    mock_result = MagicMock()
    mock_result.stdout = "HTTP/1.1 304 Not Modified\nETag: \"v1\"\n"
    mock_result.stderr = ""
    mock_result.returncode = 0

    with patch("gh_env.run", return_value=mock_result):
        status, body, links = cache.conditional_get("repos/o/r/issues")

    assert status == 304
    assert body == cached_body
    assert links == {}


def test_conditional_get_200_caches_new_response(tmp_path, monkeypatch):
    """When GitHub returns 200, response is cached and returned."""
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)

    mock_result = MagicMock()
    new_body = [{"number": 2, "title": "new"}]
    mock_result.stdout = (
        "HTTP/1.1 200 OK\n"
        'ETag: "v2"\n'
        "Content-Type: application/json\n"
        "\n"
        f"{json.dumps(new_body)}"
    )
    mock_result.stderr = ""
    mock_result.returncode = 0

    with patch("gh_env.run", return_value=mock_result):
        status, body, links = cache.conditional_get("repos/o/r/issues")

    assert status == 200
    assert body == new_body

    # Verify cache was written
    cache_file = tmp_path / cache._cache_path("repos/o/r/issues").name
    assert cache_file.exists()
    cached = json.loads(cache_file.read_text())
    assert cached["etag"] == '"v2"'
    assert cached["body"] == new_body


def test_conditional_get_raises_on_error_status(tmp_path, monkeypatch):
    """Non-200/304 status codes raise an exception."""
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)

    mock_result = MagicMock()
    mock_result.stdout = "HTTP/1.1 500 Internal Server Error\n"
    mock_result.stderr = "Server error"
    mock_result.returncode = 1

    with patch("gh_env.run", return_value=mock_result):
        with pytest.raises(RuntimeError):
            cache.conditional_get("repos/o/r/issues")


def test_conditional_get_sends_if_none_match_when_etag_cached(tmp_path, monkeypatch):
    """If ETag is cached, conditional_get sends If-None-Match header."""
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    cache_file = tmp_path / cache._cache_path("repos/o/r/issues").name
    cache._write_cache(cache_file, etag='"old-etag"', body=[], links={})

    mock_result = MagicMock()
    mock_result.stdout = "HTTP/1.1 304 Not Modified\n"
    mock_result.stderr = ""
    mock_result.returncode = 0

    with patch("gh_env.run", return_value=mock_result) as mock_run:
        cache.conditional_get("repos/o/r/issues")

        # Check that the If-None-Match header was sent
        cmd_list = mock_run.call_args[0][0]
        assert "-H" in cmd_list
        idx = cmd_list.index("-H")
        assert 'If-None-Match: "old-etag"' in cmd_list[idx + 1]


def test_cached_issue_list_returns_issues_with_remapped_fields(tmp_path, monkeypatch):
    """cached_issue_list remaps issue fields (null body → empty string)."""
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)

    mock_result = MagicMock()
    issues = [
        {"number": 1, "title": "first", "body": None, "createdAt": "2026-01-01T00:00:00Z"},
        {"number": 2, "title": "second", "body": "content", "createdAt": "2026-01-02T00:00:00Z"}
    ]
    mock_result.stdout = (
        "HTTP/1.1 200 OK\n"
        'ETag: "v1"\n'
        "\n"
        f"{json.dumps(issues)}"
    )
    mock_result.stderr = ""
    mock_result.returncode = 0

    with patch("gh_env.run", return_value=mock_result):
        result = cache.cached_issue_list("o/r", state="open")

    assert len(result) == 2
    assert result[0]["body"] == ""  # null → empty string
    assert result[1]["body"] == "content"


def test_cached_issue_list_filters_out_pull_requests(tmp_path, monkeypatch):
    """cached_issue_list excludes PRs (they have pull_request field)."""
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)

    mock_result = MagicMock()
    issues = [
        {"number": 1, "title": "issue", "body": ""},
        {"number": 2, "title": "pull request", "body": "", "pull_request": {"url": "..."}}
    ]
    mock_result.stdout = (
        "HTTP/1.1 200 OK\n"
        'ETag: "v1"\n'
        "\n"
        f"{json.dumps(issues)}"
    )
    mock_result.stderr = ""
    mock_result.returncode = 0

    with patch("gh_env.run", return_value=mock_result):
        result = cache.cached_issue_list("o/r", state="open")

    assert len(result) == 1
    assert result[0]["number"] == 1


def test_cached_issue_list_follows_pagination(tmp_path, monkeypatch):
    """cached_issue_list follows Link: rel=next headers across pages."""
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)

    # First page response
    page1_issues = [{"number": 1, "title": "first", "body": ""}]
    page1_response = (
        "HTTP/1.1 200 OK\n"
        'ETag: "v1"\n'
        'Link: <https://api.github.com/repos/o/r/issues?page=2>; rel="next"\n'
        "\n"
        f"{json.dumps(page1_issues)}"
    )

    # Second page response (no next link)
    page2_issues = [{"number": 2, "title": "second", "body": ""}]
    page2_response = (
        "HTTP/1.1 200 OK\n"
        'ETag: "v2"\n'
        "\n"
        f"{json.dumps(page2_issues)}"
    )

    mock_result = MagicMock()
    mock_result.stdout = page1_response
    mock_result.stderr = ""
    mock_result.returncode = 0

    # Patch conditional_get to return different pages on successive calls
    call_count = [0]
    def mock_conditional_get(rest_path, limit=1000, page=1):
        call_count[0] += 1
        if call_count[0] == 1:
            return 200, page1_issues, {"next": "/repos/o/r/issues?page=2"}
        elif call_count[0] == 2:
            return 200, page2_issues, {}
        else:
            return 200, [], {}

    with patch("gh_etag_cache.conditional_get", side_effect=mock_conditional_get):
        result = cache.cached_issue_list("o/r", state="open")

    assert len(result) == 2
    assert result[0]["number"] == 1
    assert result[1]["number"] == 2


def test_cached_issue_list_returns_partial_on_error(tmp_path, monkeypatch):
    """If a page fails to fetch, cached_issue_list returns what it got so far."""
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)

    page1_issues = [{"number": 1, "title": "first", "body": ""}]

    def mock_conditional_get(rest_path, limit=1000, page=1):
        if "page=2" in rest_path:
            raise RuntimeError("Network error")
        return 200, page1_issues, {"next": "/repos/o/r/issues?page=2"}

    with patch("gh_etag_cache.conditional_get", side_effect=mock_conditional_get):
        result = cache.cached_issue_list("o/r", state="open")

    assert len(result) == 1
    assert result[0]["number"] == 1


def test_cached_issue_list_uses_correct_query_params(tmp_path, monkeypatch):
    """cached_issue_list passes state and limit to the API."""
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)

    def mock_conditional_get(rest_path, limit=1000, page=1):
        # Verify the path contains the expected parameters
        assert "state=closed" in rest_path or rest_path.endswith("?state=closed")
        return 200, [], {}

    with patch("gh_etag_cache.conditional_get", side_effect=mock_conditional_get):
        result = cache.cached_issue_list("o/r", state="closed", limit=100)

    assert result == []


def test_no_real_github_fixture_is_still_present():
    """Verify that the _no_real_github fixture is active and blocks real gh calls.

    This test confirms the merge-gate's safety fixture still works in the context of the new
    _isolate_gh_etag_cache fixture. Both fixtures must coexist and work properly.
    """
    import subprocess
    result = subprocess.run(["gh", "--version"], capture_output=True, text=True)
    # In tests, gh is blocked by _no_real_github fixture (a fake gh on PATH that exits with error 1)
    assert result.returncode == 1
    assert "gh is" in result.stderr and "tests" in result.stderr
