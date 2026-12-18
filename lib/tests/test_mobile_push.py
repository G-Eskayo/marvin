"""Tests for mobile_push.py (deliver_push function).

Run: ~/.agents/venv/bin/python -m pytest lib/tests/test_mobile_push.py -v"""
from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import mobile_push  # noqa: E402


def test_deliver_push_posts_to_deliver_server():
  """Successful push sends JSON and returns 'sent'."""
  mock_response = MagicMock()
  mock_response.read.return_value = json.dumps({'ok': True, 'data': {'sent': 1}}).encode('utf-8')

  with patch('urllib.request.urlopen') as mock_urlopen:
    mock_urlopen.return_value.__enter__.return_value = mock_response

    result = mobile_push.deliver_push('Test Title', 'Test Body', 'http://example.com')

    assert result == 'sent'
    # Verify the request was made
    assert mock_urlopen.called
    request = mock_urlopen.call_args[0][0]
    assert request.full_url == 'http://127.0.0.1:7882/deliver'
    assert request.get_method() == 'POST'


def test_deliver_push_truncates_title_and_body():
  """Title and body are truncated to 200 chars."""
  long_title = 'x' * 300
  long_body = 'y' * 300

  mock_response = MagicMock()
  mock_response.read.return_value = json.dumps({'ok': True, 'data': {'sent': 1}}).encode('utf-8')

  with patch('urllib.request.urlopen') as mock_urlopen:
    mock_urlopen.return_value.__enter__.return_value = mock_response

    mobile_push.deliver_push(long_title, long_body)

    request = mock_urlopen.call_args[0][0]
    payload = json.loads(request.data.decode('utf-8'))

    assert len(payload['title']) == 200
    assert len(payload['body']) == 200


def test_deliver_push_includes_collapse_id_as_collapse_id():
  """open_target is sent as collapseId in payload, truncated to 64 chars."""
  mock_response = MagicMock()
  mock_response.read.return_value = json.dumps({'ok': True, 'data': {'sent': 1}}).encode('utf-8')

  with patch('urllib.request.urlopen') as mock_urlopen:
    mock_urlopen.return_value.__enter__.return_value = mock_response

    mobile_push.deliver_push('Title', 'Body', 'http://example.com/pr/123')

    request = mock_urlopen.call_args[0][0]
    payload = json.loads(request.data.decode('utf-8'))

    assert 'collapseId' in payload
    assert payload['collapseId'] == 'http://example.com/pr/123'[:64]
    assert len(payload['collapseId']) <= 64


def test_deliver_push_truncates_long_collapse_id_to_64():
  """Long open_target is truncated to 64 chars for APNs limit."""
  mock_response = MagicMock()
  mock_response.read.return_value = json.dumps({'ok': True, 'data': {'sent': 1}}).encode('utf-8')

  long_url = 'https://example.com/very/long/url/' + 'x' * 100

  with patch('urllib.request.urlopen') as mock_urlopen:
    mock_urlopen.return_value.__enter__.return_value = mock_response

    mobile_push.deliver_push('Title', 'Body', long_url)

    request = mock_urlopen.call_args[0][0]
    payload = json.loads(request.data.decode('utf-8'))

    assert 'collapseId' in payload
    assert len(payload['collapseId']) == 64


def test_deliver_push_raises_on_http_error():
  """HTTP error (e.g., 400 when sent=0) is handled gracefully."""
  mock_response = MagicMock()
  mock_response.read.return_value = json.dumps({'ok': False, 'error': 'No tokens reached'}).encode('utf-8')

  error = urllib.error.HTTPError('http://localhost:7882/deliver', 400, 'Bad Request', {}, None)
  error.read = mock_response.read

  with patch('urllib.request.urlopen') as mock_urlopen:
    mock_urlopen.side_effect = error

    with pytest.raises(RuntimeError, match='No tokens reached'):
      mobile_push.deliver_push('Title', 'Body')


def test_deliver_push_raises_on_ok_false():
  """Non-ok response raises error from the response."""
  mock_response = MagicMock()
  mock_response.read.return_value = json.dumps({'ok': False, 'error': 'invalid token'}).encode('utf-8')

  with patch('urllib.request.urlopen') as mock_urlopen:
    mock_urlopen.return_value.__enter__.return_value = mock_response

    with pytest.raises(RuntimeError, match='invalid token'):
      mobile_push.deliver_push('Title', 'Body')


def test_deliver_push_raises_on_connection_error():
  """URLError is converted to RuntimeError."""
  with patch('urllib.request.urlopen') as mock_urlopen:
    mock_urlopen.side_effect = urllib.error.URLError('Connection refused')

    with pytest.raises(RuntimeError, match='deliver server unreachable'):
      mobile_push.deliver_push('Title', 'Body')


def test_deliver_push_raises_on_invalid_json_response():
  """Invalid JSON response raises error."""
  mock_response = MagicMock()
  mock_response.read.return_value = b'not json'

  with patch('urllib.request.urlopen') as mock_urlopen:
    mock_urlopen.return_value.__enter__.return_value = mock_response

    with pytest.raises(RuntimeError, match='invalid response'):
      mobile_push.deliver_push('Title', 'Body')


def test_deliver_push_respects_port_env_var():
  """MARVIN_MOBILE_DELIVER_PORT env var changes the port."""
  mock_response = MagicMock()
  mock_response.read.return_value = json.dumps({'ok': True, 'data': {'sent': 1}}).encode('utf-8')

  with patch.dict('os.environ', {'MARVIN_MOBILE_DELIVER_PORT': '8888'}):
    with patch('urllib.request.urlopen') as mock_urlopen:
      mock_urlopen.return_value.__enter__.return_value = mock_response

      mobile_push.deliver_push('Title', 'Body')

      request = mock_urlopen.call_args[0][0]
      assert 'localhost:8888' in request.full_url or '127.0.0.1:8888' in request.full_url


def test_deliver_push_raises_when_no_tokens_sent():
  """When sent=0 (no tokens registered), deliver_push raises 'no tokens registered'."""
  mock_response = MagicMock()
  mock_response.read.return_value = json.dumps({'ok': True, 'data': {'sent': 0}}).encode('utf-8')

  with patch('urllib.request.urlopen') as mock_urlopen:
    mock_urlopen.return_value.__enter__.return_value = mock_response

    with pytest.raises(RuntimeError, match='no tokens registered'):
      mobile_push.deliver_push('Title', 'Body')


def test_deliver_push_requires_sent_greater_than_zero():
  """Even with ok=true, failure if sent=0 (no tokens registered or all failed)."""
  mock_response = MagicMock()
  mock_response.read.return_value = json.dumps({'ok': True, 'data': {'sent': 0, 'failed': 2}}).encode('utf-8')

  with patch('urllib.request.urlopen') as mock_urlopen:
    mock_urlopen.return_value.__enter__.return_value = mock_response

    with pytest.raises(RuntimeError, match='no tokens registered'):
      mobile_push.deliver_push('Title', 'Body', 'http://example.com')


def test_a_hung_deliver_server_holds_the_alert_path_at_most_3_seconds():
  """Every alert waits on this call: a deliver server that accepts but never answers must not stall the others."""
  seen = {}

  def hang(req, timeout=None):
    seen['timeout'] = timeout
    raise urllib.error.URLError('timed out')

  with patch('urllib.request.urlopen', side_effect=hang):
    with pytest.raises(RuntimeError, match='deliver server unreachable'):
      mobile_push.deliver_push('T', 'B')
  assert seen['timeout'] is not None and 0 < seen['timeout'] <= 3


@pytest.mark.parametrize('data', [{}, {'sent': 0}, None])
def test_an_ok_reply_that_sent_to_no_phone_is_not_a_delivery(data):
  """ok:true with no sent count (or zero) means no phone got it: never report "sent"."""
  body = {'ok': True} if data is None else {'ok': True, 'data': data}
  mock_response = MagicMock()
  mock_response.read.return_value = json.dumps(body).encode('utf-8')
  with patch('urllib.request.urlopen') as mock_urlopen:
    mock_urlopen.return_value.__enter__.return_value = mock_response
    with pytest.raises(RuntimeError, match='no tokens registered'):
      mobile_push.deliver_push('T', 'B')
