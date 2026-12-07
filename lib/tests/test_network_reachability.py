"""Tests for network_reachability.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_network_reachability.py -v
"""
from __future__ import annotations
import sys
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import network_reachability as nr  # noqa: E402


# ── current_network_id ──────────────────────────────────────────────────────

def test_current_network_id_prefers_gateway_mac(monkeypatch):
    monkeypatch.setattr(nr, "_default_gateway", lambda: "10.54.24.1")
    monkeypatch.setattr(nr, "_arp_mac", lambda ip: "b4:0c:25:e2:80:19")
    assert nr.current_network_id() == "b4:0c:25:e2:80:19"


def test_current_network_id_falls_back_to_gateway_ip_when_no_arp_entry(monkeypatch):
    monkeypatch.setattr(nr, "_default_gateway", lambda: "10.54.24.1")
    monkeypatch.setattr(nr, "_arp_mac", lambda ip: None)
    assert nr.current_network_id() == "10.54.24.1"


def test_current_network_id_is_unknown_when_offline(monkeypatch):
    monkeypatch.setattr(nr, "_default_gateway", lambda: None)
    assert nr.current_network_id() == "unknown"


# ── _arp_mac parsing (real macOS output shapes) ─────────────────────────────

class _FakeCompleted:
    def __init__(self, stdout):
        self.stdout = stdout


def test_arp_mac_parses_non_zero_padded_octets(monkeypatch):
    # Real macOS arp output does NOT zero-pad single-digit octets -- this
    # exact line is what broke the original 17-char-fixed regex live.
    monkeypatch.setattr(
        nr.subprocess, "run",
        lambda *a, **k: _FakeCompleted("? (10.54.24.1) at b4:c:25:e2:80:19 on en0 ifscope [ethernet]\n"),
    )
    assert nr._arp_mac("10.54.24.1") == "b4:c:25:e2:80:19"


def test_arp_mac_parses_zero_padded_octets(monkeypatch):
    monkeypatch.setattr(
        nr.subprocess, "run",
        lambda *a, **k: _FakeCompleted("? (10.54.24.1) at b4:0c:25:e2:80:19 on en0 ifscope [ethernet]\n"),
    )
    assert nr._arp_mac("10.54.24.1") == "b4:0c:25:e2:80:19"


def test_arp_mac_returns_none_when_no_entry(monkeypatch):
    monkeypatch.setattr(
        nr.subprocess, "run",
        lambda *a, **k: _FakeCompleted("? (10.54.24.1) at (incomplete) on en0 ifscope [ethernet]\n"),
    )
    assert nr._arp_mac("10.54.24.1") is None


# ── record / known_status round-trip ────────────────────────────────────────

def test_known_status_is_none_before_anything_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(nr, "STORE_PATH", tmp_path / "network-reachability.json")
    assert nr.known_status("huggingface.co", network_id="work-net") is None


def test_record_then_known_status_round_trips_true_and_false(tmp_path, monkeypatch):
    monkeypatch.setattr(nr, "STORE_PATH", tmp_path / "network-reachability.json")
    nr.record("huggingface.co", False, network_id="work-net")
    nr.record("api.semanticscholar.org", True, network_id="work-net")

    assert nr.known_status("huggingface.co", network_id="work-net") is False
    assert nr.known_status("api.semanticscholar.org", network_id="work-net") is True


def test_record_is_scoped_per_network_not_global(tmp_path, monkeypatch):
    monkeypatch.setattr(nr, "STORE_PATH", tmp_path / "network-reachability.json")
    nr.record("huggingface.co", False, network_id="work-net")
    nr.record("huggingface.co", True, network_id="home-net")

    assert nr.known_status("huggingface.co", network_id="work-net") is False
    assert nr.known_status("huggingface.co", network_id="home-net") is True


def test_record_overwrites_prior_entry_for_same_network_and_domain(tmp_path, monkeypatch):
    monkeypatch.setattr(nr, "STORE_PATH", tmp_path / "network-reachability.json")
    nr.record("huggingface.co", False, network_id="work-net")
    nr.record("huggingface.co", True, network_id="work-net")

    assert nr.known_status("huggingface.co", network_id="work-net") is True


# ── check_domain (real TLS-layer check, mocked at the socket/ssl boundary) ──

def test_check_domain_true_when_handshake_succeeds(monkeypatch):
    class _FakeSSLSock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _FakeSock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _FakeContext:
        def wrap_socket(self, sock, server_hostname=None):
            return _FakeSSLSock()

    monkeypatch.setattr(nr.socket, "create_connection", lambda *a, **k: _FakeSock())
    monkeypatch.setattr(nr.ssl, "create_default_context", lambda: _FakeContext())

    assert nr.check_domain("api.semanticscholar.org") is True


def test_check_domain_false_when_handshake_is_reset(monkeypatch):
    class _FakeSock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _FakeContext:
        def wrap_socket(self, sock, server_hostname=None):
            raise ConnectionResetError("connection reset during TLS handshake")

    monkeypatch.setattr(nr.socket, "create_connection", lambda *a, **k: _FakeSock())
    monkeypatch.setattr(nr.ssl, "create_default_context", lambda: _FakeContext())

    assert nr.check_domain("huggingface.co") is False


def test_check_domain_false_when_connection_cannot_be_established(monkeypatch):
    def raise_timeout(*a, **k):
        raise TimeoutError("no route")

    monkeypatch.setattr(nr.socket, "create_connection", raise_timeout)
    assert nr.check_domain("huggingface.co") is False


# ── check_and_record (the combined entry point) ─────────────────────────────

def test_check_and_record_persists_the_live_result(tmp_path, monkeypatch):
    monkeypatch.setattr(nr, "STORE_PATH", tmp_path / "network-reachability.json")
    monkeypatch.setattr(nr, "check_domain", lambda domain, **k: False)

    result = nr.check_and_record("huggingface.co", network_id="work-net")

    assert result is False
    assert nr.known_status("huggingface.co", network_id="work-net") is False


# ── _dns_and_connect_ok (DNS + TCP, no TLS) ────────────────────────────────

def test_dns_and_connect_ok_true_on_successful_dns_and_connect(monkeypatch):
    def fake_getaddrinfo(host, port, *a, **k):
        return [(None, None, None, None, None)]

    class _FakeSock:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(nr.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(nr.socket, "create_connection", lambda *a, **k: _FakeSock())

    assert nr._dns_and_connect_ok("github.com", 443, 5.0) is True


def test_dns_and_connect_ok_false_on_dns_failure(monkeypatch):
    monkeypatch.setattr(nr.socket, "getaddrinfo", lambda *a, **k: (_ for _ in ()).throw(nr.socket.gaierror("Name or service not known")))

    assert nr._dns_and_connect_ok("github.com", 443, 5.0) is False


def test_dns_and_connect_ok_false_on_tcp_failure(monkeypatch):
    def fake_getaddrinfo(host, port, *a, **k):
        return [(None, None, None, None, None)]

    def raise_connection_refused(*a, **k):
        raise ConnectionRefusedError("connection refused")

    monkeypatch.setattr(nr.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(nr.socket, "create_connection", raise_connection_refused)

    assert nr._dns_and_connect_ok("github.com", 443, 5.0) is False


# ── ready (poll until reachable or timeout) ─────────────────────────────────

def test_ready_true_on_first_check(monkeypatch):
    monkeypatch.setattr(nr, "_dns_and_connect_ok", lambda *a, **k: True)

    assert nr.ready(timeout_s=10, hosts=[("github.com", 443)], poll_interval_s=1,
                    sleep=lambda x: None, now=lambda: 0) is True


def test_ready_false_after_timeout(monkeypatch):
    monkeypatch.setattr(nr, "_dns_and_connect_ok", lambda *a, **k: False)
    times = iter([0, 1, 2, 3, 4, 5])  # Advance time past deadline

    assert nr.ready(timeout_s=5, hosts=[("github.com", 443)], poll_interval_s=1,
                    sleep=lambda x: None, now=lambda: next(times)) is False


def test_ready_retries_until_success(monkeypatch):
    attempts = iter([False, False, True])
    monkeypatch.setattr(nr, "_dns_and_connect_ok", lambda *a, **k: next(attempts))
    times = iter([0, 1, 2, 3, 4, 5])  # Enough time for 3 attempts

    assert nr.ready(timeout_s=10, hosts=[("github.com", 443)], poll_interval_s=1,
                    sleep=lambda x: None, now=lambda: next(times)) is True


def test_ready_requires_all_hosts_not_just_one(monkeypatch):
    hosts_checked = []

    def fake_dns_connect(host, port, timeout):
        hosts_checked.append((host, port))
        return host == "api.anthropic.com"  # Only succeeds on Anthropic API, fails on GitHub

    monkeypatch.setattr(nr, "_dns_and_connect_ok", fake_dns_connect)
    times = iter([0, 1, 2, 3, 4, 5])  # Advance time past deadline

    result = nr.ready(timeout_s=5, hosts=[("github.com", 443), ("api.anthropic.com", 443)],
                      poll_interval_s=1, sleep=lambda x: None, now=lambda: next(times))

    assert result is False  # Even though Anthropic API succeeds, GitHub fails, so overall is False
    # Both hosts should have been checked
    assert ("github.com", 443) in hosts_checked
    assert ("api.anthropic.com", 443) in hosts_checked


def test_ready_true_only_when_all_hosts_succeed(monkeypatch):
    def fake_dns_connect(host, port, timeout):
        return True  # Both hosts succeed

    monkeypatch.setattr(nr, "_dns_and_connect_ok", fake_dns_connect)
    times = iter([0, 1])

    result = nr.ready(timeout_s=10, hosts=[("github.com", 443), ("api.anthropic.com", 443)],
                      poll_interval_s=1, sleep=lambda x: None, now=lambda: next(times))

    assert result is True
