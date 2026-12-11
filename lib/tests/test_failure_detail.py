"""Failed runs say why, and the pipeline's error log says when (marvin#240)."""
import io
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import failure_detail as fd  # noqa: E402

ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?[+-]\d{2}:\d{2} ")


# ── describe(): the reason a command failed, not the command line ──

def _cpe(stderr, cmd=None, code=1):
    return subprocess.CalledProcessError(code, cmd or ["gh", "pr", "create", "--title", "T", "--body", "x" * 5000], stderr=stderr)


def test_a_failed_command_is_described_by_its_stderr_not_its_arguments():
    out = fd.describe(_cpe("GraphQL: was submitted too quickly (createPullRequest)\n"))
    assert "submitted too quickly" in out and "gh pr create" in out and "exit 1" in out
    assert "xxxx" not in out and "--body" not in out


def test_stderr_as_bytes_is_decoded():
    assert "HTTP 403" in fd.describe(_cpe(b"error: HTTP 403\n"))


def test_undecodable_bytes_never_crash():
    assert "HTTP" in fd.describe(_cpe(b"\xff\xfe HTTP 500"))


def test_long_stderr_keeps_its_last_lines_where_the_reason_is():
    lines = [f"progress line {i}" for i in range(200)] + ["fatal: the real reason"]
    out = fd.describe(_cpe("\n".join(lines)))
    assert out.endswith("fatal: the real reason") and "progress line 0\n" not in out
    assert len(out) <= fd.MAX_CHARS


def test_one_enormous_line_is_cut_from_the_front():
    out = fd.describe(_cpe("y" * 10_000 + " the end"))
    assert out.endswith("the end") and len(out) <= fd.MAX_CHARS


@pytest.mark.parametrize("stderr", [None, "", "   \n\n"])
def test_no_stderr_falls_back_to_stdout_then_to_the_exit_code(stderr):
    e = _cpe(stderr); e.output = "printed to stdout instead\n"
    assert "printed to stdout instead" in fd.describe(e)
    e.output = None
    out = fd.describe(e)
    assert "exit 1" in out and "no error output" in out


def test_a_timeout_names_the_program_and_the_limit():
    out = fd.describe(subprocess.TimeoutExpired(["claude", "-p", "a long prompt" * 100], 300, stderr=b"partial"))
    assert "claude" in out and "300" in out and "a long prompt" not in out and "partial" in out


def test_a_string_command_is_shortened_to_its_first_words():
    out = fd.describe(_cpe("boom", cmd="git commit -m 'a very long message' --author=x"))
    assert out.startswith("`git commit`")


def test_any_other_exception_keeps_its_type_and_message():
    assert fd.describe(ValueError("bad plan")) == "ValueError: bad plan"
    assert fd.describe(RuntimeError()) == "RuntimeError"


def test_a_multi_line_message_is_one_readable_block_capped():
    out = fd.describe(RuntimeError("a\n" * 5000))
    assert len(out) <= fd.MAX_CHARS


# ── stamp(): every line of the error log starts with when ──

def test_each_line_written_starts_with_an_iso_timestamp():
    buf = io.StringIO()
    s = fd.StampedStream(buf)
    s.write("[ticket-pipeline] one\n[ticket-pipeline] two\n")
    s.write("partial ")
    s.write("line\n")
    lines = buf.getvalue().splitlines()
    assert len(lines) == 3 and all(ISO.match(l) for l in lines)
    assert lines[2].endswith("partial line")


def test_print_through_the_stream_is_stamped_once():
    buf = io.StringIO()
    print("hello", file=fd.StampedStream(buf))
    assert ISO.match(buf.getvalue()) and buf.getvalue().count("hello") == 1 and buf.getvalue().endswith("hello\n")


def test_install_wraps_stderr_once_and_never_twice(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stderr", buf)
    fd.stamp_stderr(); fd.stamp_stderr()
    print("x", file=sys.stderr)
    assert len(ISO.findall(buf.getvalue())) == 1


def test_a_terminal_is_left_alone(monkeypatch):
    class Tty(io.StringIO):
        def isatty(self):
            return True
    t = Tty()
    monkeypatch.setattr(sys, "stderr", t)
    fd.stamp_stderr()
    assert sys.stderr is t


def test_the_wrapped_stream_passes_everything_else_through(tmp_path):
    with open(tmp_path / "err.log", "w") as f:
        s = fd.StampedStream(f)
        s.write("a\n"); s.flush()
        assert s.fileno() == f.fileno() and s.encoding == f.encoding
        assert ISO.match((tmp_path / "err.log").read_text())


def test_an_empty_write_writes_nothing():
    buf = io.StringIO()
    assert fd.StampedStream(buf).write("") == 0 and buf.getvalue() == ""


def test_ticket_pipeline_and_run_ticket_install_it(monkeypatch):
    src = {m: (Path(fd.__file__).parent / f"{m}.py").read_text() for m in ("ticket_pipeline", "run_ticket")}
    for m, text in src.items():
        main = text[text.index("def main("):]
        assert "stamp_stderr()" in main, m
