"""marvin#1072: links.lua's hyperlink rules, run for real (review finding: the old tests only grepped the file).

The rules are loaded through the real WezTerm binary, which compiles every regex when the config loads (a bad one is a
config error), then printed as JSON and matched here. WezTerm's engine (fancy-regex) and Python's `re` agree on the
constructs these rules use (classes, bounded repeats, fixed-width lookarounds). Skipped where WezTerm isn't installed.
"""
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _wezterm():
    for c in (Path.home() / ".local/bin/wezterm", Path("/Applications/WezTerm.app/Contents/MacOS/wezterm")):
        if c.exists():
            return str(c)
    found = shutil.which("wezterm")
    if not found:
        pytest.skip("WezTerm isn't installed on this machine")
    return found


def _run(tmp_path, body):
    cfg = tmp_path / "wezterm.lua"
    cfg.write_text("local wezterm = require 'wezterm'\nlocal config = wezterm.config_builder()\n"
                   f"package.path = package.path .. ';{REPO}/config/wezterm/?.lua'\n{body}\nreturn config\n")
    r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts", "--text", "I"],
                       capture_output=True, text=True, timeout=60)
    return r.stdout + r.stderr


@pytest.fixture(scope="module")
def rules(tmp_path_factory):
    out = _run(tmp_path_factory.mktemp("links"), """
local links = require('links')
local defaults = wezterm.default_hyperlink_rules()
local rules = links.rules(defaults)
config.hyperlink_rules = rules          -- WezTerm compiles every regex here: a bad one is a config error
config.quick_select_patterns = links.quick_select_patterns()
wezterm.log_info('RULES=' .. wezterm.json_encode({ n_defaults = #defaults, rules = rules }))
""")
    assert "error converting Lua table to Config" not in out and "Parsing error" not in out, out[-1500:]
    m = re.search(r"RULES=(\{.*\})", out)
    assert m, out[-1500:]
    return json.loads(m.group(1))


def _marvin(rules):
    return [r for r in rules["rules"][rules["n_defaults"]:]]


def _links(rules, text):
    """The marvin:// links MARVIN's rules make in this text: (matched span, expanded format)."""
    found = []
    for r in _marvin(rules):
        for m in re.finditer(r["regex"], text):
            fmt = re.sub(r"\$(\d)", lambda g: m.group(int(g.group(1))) or "", r["format"])
            found.append((m.group(0), fmt))
    return found


def test_wezterm_accepts_every_rule_and_puts_its_own_defaults_first(rules):
    assert rules["n_defaults"] > 0
    assert len(rules["rules"]) == rules["n_defaults"] + 3
    assert all(r["format"].startswith("marvin://") for r in _marvin(rules))


@pytest.mark.parametrize("text,ticket", [("see #1", "1"), ("(#12)", "12"), ("#99999 done", "99999"), ("#1234567", "1234567"),
                                         ("#123456789", "123456789")])
def test_a_bare_ticket_number_becomes_a_ticket_link(rules, text, ticket):
    assert ("marvin://ticket/" + ticket) in [f for _, f in _links(rules, text)]


@pytest.mark.parametrize("text", ["color: #808080;", "#12345678", "fill=#000000", "abc#12", "x_#5"])
def test_colours_and_numbers_glued_to_a_word_are_not_tickets(rules, text):
    assert not [f for _, f in _links(rules, text) if f.startswith("marvin://ticket/") and "/" not in f[len("marvin://ticket/"):]]


def test_owner_repo_number_links_to_that_repo(rules):
    assert ("marvin://ticket/G-Eskayo/marvin-voice/42") in [f for _, f in _links(rules, "fixed in G-Eskayo/marvin-voice#42.")]


@pytest.mark.parametrize("text,link", [("lib/run_ticket.py:394", "marvin://file/lib/run_ticket.py/394"),
                                       ("~/notes.md:7 here", "marvin://file/~/notes.md/7")])
def test_file_and_line_becomes_a_file_link(rules, text, link):
    assert link in [f for _, f in _links(rules, text)]


@pytest.mark.parametrize("text", ["localhost:8080", "10.0.0.1:22", "at 12:30"])
def test_host_ports_and_times_are_not_file_links(rules, text):
    assert not [f for _, f in _links(rules, text) if f.startswith("marvin://file/")]


def test_a_huge_line_of_hash_numbers_matches_in_linear_time(rules):
    line = ",".join(f'"#{i}":{i}' for i in range(20000)) + "#" + "1" * 5000
    start = time.monotonic()
    _links(rules, line)
    assert time.monotonic() - start < 2.0


def test_resolve_uri_refuses_malformed_uris_without_crashing(tmp_path):
    out = _run(tmp_path, """
local links = require('links')
for _, u in ipairs({ 'marvin://', 'marvin://ticket/', 'marvin://ticket/abc', 'marvin://file/nolinenumber',
                     'marvin://other/1', 'https://example.com/#12', 'marvin://ticket/a/b/c/1', '' }) do
  local ok, r = pcall(links.resolve_uri, u, '/tmp')
  assert(ok and r.intercept == false, 'not ours: ' .. u)
end
local r = links.resolve_uri('marvin://ticket/G-Eskayo/marvin/7', '/tmp')
assert(r.intercept and r.argv[3] == '7' and r.argv[5] == 'G-Eskayo/marvin')
wezterm.log_info('RESOLVE OK')
""")
    assert "RESOLVE OK" in out, out[-1500:]
