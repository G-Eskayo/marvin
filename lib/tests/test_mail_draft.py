"""mail_draft.py (#1805): open a ready-to-send compose window in Apple Mail, never send.

Adversarial: quotes, newlines and unicode in the subject and body, a missing or non-UTF-8 body file, an unknown or
path-like account, a plus-addressed recipient, a missing attachment, an osascript failure. A fake osascript records
its argv and stdin, so no Mail window opens. The addresses here are fake; real ones live only in the private instance.
Run: ~/.agents/venv/bin/python -m pytest lib/tests/test_mail_draft.py -v"""
from __future__ import annotations

import ast
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
REPO = LIB.parent
sys.path.insert(0, str(LIB))

import mail_draft as md  # noqa: E402

FROM_GMAIL = "owner.test@example.com"
FROM_ICLOUD = "owner.test@example.org"


@pytest.fixture
def config(tmp_path):
    d = tmp_path / "mail"
    d.mkdir()
    (d / "gmail.json").write_text(json.dumps({"address": FROM_GMAIL, "host": "imap.example.com"}))
    (d / "icloud.json").write_text(json.dumps({"address": FROM_ICLOUD, "host": "imap.example.org"}))
    (d / "rules.json").write_text(json.dumps({"rules": []}))
    return d


@pytest.fixture
def body(tmp_path):
    p = tmp_path / "body.txt"
    p.write_text('Hi "Kaggle" team,\n\nIt\'s me — שלום, 你好 🙂\n\\n stays literal; end with "quote"\n', "utf-8")
    return p


@pytest.fixture
def fake_osascript(tmp_path):
    """An osascript stand-in: records argv (NUL-separated) and stdin, exits with $FAKE_RC."""
    rec = tmp_path / "rec"
    rec.mkdir()
    exe = tmp_path / "osascript"
    exe.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        f"rec = {str(rec)!r}\n"
        "open(os.path.join(rec, 'argv'), 'wb').write(b'\\0'.join(a.encode() for a in sys.argv[1:]))\n"
        "open(os.path.join(rec, 'stdin'), 'wb').write(sys.stdin.buffer.read())\n"
        "rc = int(os.environ.get('FAKE_RC', '0'))\n"
        "if rc: sys.stderr.write('execution error: Mail got an error (-1743)\\n')\n"
        "sys.exit(rc)\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)

    class Fake:
        path = exe

        @staticmethod
        def argv():
            return (rec / "argv").read_bytes().decode().split("\0")

        @staticmethod
        def stdin():
            return (rec / "stdin").read_text("utf-8")

        @staticmethod
        def called():
            return (rec / "argv").exists()
    return Fake


def _draft(config, **kw):
    base = dict(account="gmail", to=["someone@example.net"], subject="Hello", config_dir=config)
    base.update(kw)
    return md.Draft.build(**base)


# ---------- building a draft ----------

def test_sender_comes_from_the_instance_config(config, body):
    assert _draft(config, body_file=body).sender == FROM_GMAIL
    assert _draft(config, account="icloud", body_file=body).sender == FROM_ICLOUD


def test_account_name_is_case_insensitive(config, body):
    assert _draft(config, account="GMail", body_file=body).sender == FROM_GMAIL


@pytest.mark.parametrize("account", ["outlook", "rules", "watch", "../mail/gmail", "gmail.json", "", "g mail"])
def test_unknown_or_path_like_account_is_refused_with_the_known_ones_named(config, body, account):
    with pytest.raises(md.DraftError) as e:
        _draft(config, account=account, body_file=body)
    assert "gmail" in str(e.value) and "icloud" in str(e.value)


def test_account_file_without_an_address_is_refused(config, body):
    (config / "work.json").write_text(json.dumps({"host": "x"}))
    with pytest.raises(md.DraftError, match="address"):
        _draft(config, account="work", body_file=body)


def test_corrupt_account_file_is_refused_not_a_crash(config, body):
    (config / "gmail.json").write_text("{not json")
    with pytest.raises(md.DraftError, match="gmail"):
        _draft(config, body_file=body)


def test_missing_config_dir_is_refused(tmp_path, body):
    with pytest.raises(md.DraftError):
        _draft(tmp_path / "nope", body_file=body)


def test_missing_body_file_is_refused(config, tmp_path):
    with pytest.raises(md.DraftError, match="body file"):
        _draft(config, body_file=tmp_path / "missing.txt")


def test_body_file_that_is_a_directory_is_refused(config, tmp_path):
    with pytest.raises(md.DraftError, match="body file"):
        _draft(config, body_file=tmp_path)


def test_non_utf8_body_is_refused(config, tmp_path):
    p = tmp_path / "latin1.txt"
    p.write_bytes("café".encode("latin-1"))
    with pytest.raises(md.DraftError, match="UTF-8"):
        _draft(config, body_file=p)


def test_no_body_file_means_an_empty_body(config):
    assert _draft(config).body_file is None


def test_plus_addressed_recipients_are_kept_exactly(config, body):
    d = _draft(config, to=["first.last+kaggle@example.net"], cc=["a+b+c@example.net"], body_file=body)
    assert d.to == ["first.last+kaggle@example.net"] and d.cc == ["a+b+c@example.net"]


@pytest.mark.parametrize("bad", ["", "nobody", "two@@example.net", "a b@example.net", "a@b", "x@example.net\nBcc: y@z.io",
                                 "-x@example.net"])
def test_malformed_address_is_refused(config, body, bad):
    with pytest.raises(md.DraftError, match="address"):
        _draft(config, to=[bad], body_file=body)
    with pytest.raises(md.DraftError, match="address"):
        _draft(config, cc=[bad], body_file=body)


def test_at_least_one_to_is_required(config, body):
    with pytest.raises(md.DraftError, match="--to"):
        _draft(config, to=[], body_file=body)


def test_missing_attachment_is_refused(config, body, tmp_path):
    with pytest.raises(md.DraftError, match="attachment"):
        _draft(config, body_file=body, attach=[tmp_path / "no.pdf"])


def test_attachments_are_absolute_paths(config, body, tmp_path, monkeypatch):
    (tmp_path / "cv.pdf").write_bytes(b"%PDF")
    monkeypatch.chdir(tmp_path)
    d = _draft(config, body_file=body, attach=[Path("cv.pdf")])
    assert d.attach == [str(tmp_path.resolve() / "cv.pdf")]


def test_subject_with_a_newline_is_refused(config, body):
    with pytest.raises(md.DraftError, match="subject"):
        _draft(config, subject="Hi\nBcc: x@example.net", body_file=body)


# ---------- the osascript call ----------

def test_every_value_is_argv_and_the_script_goes_on_stdin(config, body, tmp_path, fake_osascript):
    (tmp_path / "a b.pdf").write_bytes(b"%PDF")
    subject = 'Re: "Kaggle" account — שלום \\ it\'s urgent'
    d = _draft(config, to=["x+1@example.net", "y@example.net"], cc=["c@example.net"], bcc=["b@example.net"],
               subject=subject, body_file=body, attach=[tmp_path / "a b.pdf"])
    md.open_draft(d, osascript=str(fake_osascript.path))
    argv = fake_osascript.argv()
    assert argv == ["-", FROM_GMAIL, subject, str(body.resolve()),
                    "to", "x+1@example.net", "to", "y@example.net", "cc", "c@example.net",
                    "bcc", "b@example.net", "attach", str((tmp_path / "a b.pdf").resolve())]
    assert fake_osascript.stdin() == md.SCRIPT
    # nothing the caller gave reached the script text
    for value in (subject, FROM_GMAIL, "x+1@example.net", str(body)):
        assert value not in fake_osascript.stdin()


def test_no_body_file_passes_an_empty_path(config, fake_osascript):
    md.open_draft(_draft(config), osascript=str(fake_osascript.path))
    assert fake_osascript.argv()[3] == ""


def test_osascript_failure_raises_with_its_message(config, body, fake_osascript, monkeypatch):
    monkeypatch.setenv("FAKE_RC", "1")
    with pytest.raises(md.DraftError, match="-1743"):
        md.open_draft(_draft(config, body_file=body), osascript=str(fake_osascript.path))


def test_osascript_not_found_raises(config, body, tmp_path):
    with pytest.raises(md.DraftError, match="osascript"):
        md.open_draft(_draft(config, body_file=body), osascript=str(tmp_path / "no-osascript"))


# ---------- never sends (structural) ----------

def _applescript_words(script: str) -> list[str]:
    no_strings = re.sub(r'"(?:[^"\\]|\\.)*"', '""', script)
    no_comments = re.sub(r"--.*", "", no_strings)
    return re.findall(r"[A-Za-z]+", no_comments.lower())


def test_the_script_has_no_send_and_shows_the_window():
    words = _applescript_words(md.SCRIPT)
    assert "send" not in words
    # a raw Apple event code («event emsgsend») could hide a send: the only chevron allowed is the UTF-8 read
    assert re.findall(r"«[^»]*»", md.SCRIPT) == ["«class utf8»"]
    assert "visible:true" in md.SCRIPT.replace(" ", "")
    assert "activate" in words
    # it reads values only from argv, never from text spliced in
    assert "argv" in words and "do shell script" not in md.SCRIPT


def test_the_module_runs_one_subprocess_and_only_with_the_fixed_script():
    tree = ast.parse((LIB / "mail_draft.py").read_text("utf-8"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
             and n.func.value.id in ("subprocess", "os")]
    names = sorted(f"{c.func.value.id}.{c.func.attr}" for c in calls)
    assert names == ["subprocess.run"], names
    (run,) = calls
    kw = {k.arg: k.value for k in run.keywords}
    assert isinstance(kw.get("input"), ast.Name) and kw["input"].id == "SCRIPT"
    # nothing else that could hand mail off: no smtplib, no Gmail send, no other AppleScript
    src = (LIB / "mail_draft.py").read_text("utf-8")
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                for a in (n.names if isinstance(n, ast.Import) else [ast.alias(n.module or "")])}
    assert not imported & {"smtplib", "imaplib", "email", "urllib", "http", "requests", "socket"}
    assert src.count("osascript") >= 1 and "-e" not in [getattr(e, "value", None) for e in ast.walk(tree)
                                                         if isinstance(e, ast.Constant)]


def test_no_address_is_hardcoded_in_the_engine_files():
    real = []
    for name in ("gmail.json", "icloud.json"):
        p = Path.home() / ".agents" / "instance" / "config" / "mail" / name
        try:
            real.append(json.loads(p.read_text())["address"])
        except (OSError, ValueError, KeyError):
            pass
    files = [LIB / "mail_draft.py", REPO / "bin" / "marvin-mail-draft", REPO / "docs" / "agents" / "email-drafts.md"]
    for f in files:
        text = f.read_text("utf-8")
        for addr in real:
            assert addr not in text, f"{f.name} names a real address"
        assert not re.search(r"[\w.+-]+@(gmail|icloud|me|mac)\.com", text), f"{f.name} names a personal address"


# ---------- CLI ----------

def _cli(args, config, fake, extra_env=None):
    env = {**os.environ, "MARVIN_OSASCRIPT": str(fake.path), **(extra_env or {})}
    return subprocess.run([sys.executable, str(LIB / "mail_draft.py"), "--config", str(config), *args],
                          capture_output=True, text=True, env=env)


def test_cli_opens_a_draft_with_repeatable_flags(config, body, fake_osascript, tmp_path):
    (tmp_path / "f.txt").write_text("x")
    r = _cli(["--account", "icloud", "--to", "a+b@example.net", "--to", "c@example.net", "--cc", "d@example.net",
              "--cc", "e@example.net", "--bcc", "f@example.net", "--subject", "Ünïcode \"q\"",
              "--body-file", str(body), "--attach", str(tmp_path / "f.txt"), "--attach", str(tmp_path / "f.txt")],
             config, fake_osascript)
    assert r.returncode == 0, r.stderr
    argv = fake_osascript.argv()
    assert argv[1:3] == [FROM_ICLOUD, 'Ünïcode "q"']
    assert argv[4:] == ["to", "a+b@example.net", "to", "c@example.net", "cc", "d@example.net", "cc", "e@example.net",
                        "bcc", "f@example.net", "attach", str((tmp_path / "f.txt").resolve()),
                        "attach", str((tmp_path / "f.txt").resolve())]
    assert "not sent" in r.stdout.lower()


def test_cli_unknown_account_exits_2_and_never_calls_osascript(config, body, fake_osascript):
    r = _cli(["--account", "outlook", "--to", "a@example.net", "--body-file", str(body)], config, fake_osascript)
    assert r.returncode == 2 and "outlook" in r.stderr
    assert not fake_osascript.called()


def test_cli_missing_body_exits_2_and_never_calls_osascript(config, fake_osascript, tmp_path):
    r = _cli(["--account", "gmail", "--to", "a@example.net", "--body-file", str(tmp_path / "x")], config,
             fake_osascript)
    assert r.returncode == 2 and "body file" in r.stderr
    assert not fake_osascript.called()


def test_cli_osascript_failure_exits_1(config, body, fake_osascript):
    r = _cli(["--account", "gmail", "--to", "a@example.net", "--body-file", str(body)], config, fake_osascript,
             {"FAKE_RC": "1"})
    assert r.returncode == 1 and "-1743" in r.stderr


def test_cli_reads_the_instance_when_no_config_is_given(config, body, fake_osascript):
    env = {**os.environ, "MARVIN_OSASCRIPT": str(fake_osascript.path), "MARVIN_INSTANCE_DIR": str(config.parent)}
    (config.parent / "config").mkdir()
    config.rename(config.parent / "config" / "mail")
    r = subprocess.run([sys.executable, str(LIB / "mail_draft.py"), "--account", "gmail", "--to", "a@example.net",
                        "--body-file", str(body)], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert fake_osascript.argv()[1] == FROM_GMAIL


def test_cli_help_does_no_work(fake_osascript, config):
    r = _cli(["--help"], config, fake_osascript)
    assert r.returncode == 0 and "--body-file" in r.stdout and "never sends" in r.stdout.lower()
    assert not fake_osascript.called()


def test_bin_wrapper_execs_the_module():
    text = (REPO / "bin" / "marvin-mail-draft").read_text()
    assert "lib/mail_draft.py" in text and os.access(REPO / "bin" / "marvin-mail-draft", os.X_OK)


def test_command_catalog_lists_it():
    r = subprocess.run([sys.executable, str(LIB / "command_catalog.py"), "--json", "--repo", str(REPO)],
                       capture_output=True, text=True)
    cat = json.loads(r.stdout)
    assert cat["mail_draft"]["pack"] == "core"
    assert "marvin-mail-draft" in cat


def test_doc_says_drafts_are_never_sent():
    doc = (REPO / "docs" / "agents" / "email-drafts.md").read_text("utf-8").lower()
    assert "marvin-mail-draft" in doc and "never sent" in doc
    assert "email-drafts.md" in (REPO / "CLAUDE.md").read_text()
    assert "email-drafts.md" in (REPO / "docs" / "agents" / "showing-things.md").read_text()
