#!/usr/bin/env python3
"""Deliver push notifications to MARVIN Mobile via the local deliver server.

Part of ADR 0083 (#1123): one alert path, every way MARVIN tells the owner.
Plugs into mr_notification.py's phone_notify slot (#162).
"""
import json
import os
import urllib.request
import urllib.error


def deliver_push(title: str, message: str, open_target: str | None = None) -> str:
  """POST to the local deliver server and return "sent" or raise.

  Matches phone_notify(title, message, open_target=None) contract in mr_notification.py.
  """
  port = os.environ.get('MARVIN_MOBILE_DELIVER_PORT', '7882')
  url = f'http://127.0.0.1:{port}/deliver'

  payload = {
    'title': str(title or '')[:200],
    'body': str(message or '')[:200],
  }

  if open_target:
    payload['collapseId'] = str(open_target)[:64]

  try:
    req = urllib.request.Request(
      url,
      data=json.dumps(payload).encode('utf-8'),
      headers={'Content-Type': 'application/json'},
      method='POST'
    )
    with urllib.request.urlopen(req, timeout=3) as res:
      resp = json.loads(res.read().decode('utf-8'))
      if resp.get('ok'):
        sent = resp.get('data', {}).get('sent', 0)
        if sent > 0:
          return 'sent'
        raise RuntimeError('no tokens registered')
      raise RuntimeError(resp.get('error', 'unknown error'))
  except urllib.error.HTTPError as e:
    try:
      resp = json.loads(e.read().decode('utf-8'))
      raise RuntimeError(resp.get('error', f'HTTP {e.code}'))
    except (json.JSONDecodeError, AttributeError):
      raise RuntimeError(f'HTTP {e.code}: {e.reason}')
  except urllib.error.URLError as e:
    raise RuntimeError(f'deliver server unreachable: {e.reason}')
  except json.JSONDecodeError as e:
    raise RuntimeError(f'invalid response: {e}')
