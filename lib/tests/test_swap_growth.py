"""Tests for swap_growth.py (marvin#1788): the Health card that fires when swap grows fast enough to eat the disk.

2026-12-17 on the Mac mini: free disk fell 6.4 -> 1.2 GB in ~20 min with no folder growing. The cause was swap
(/System/Volumes/VM gained a 1 GB swapfile every few minutes, 10.6 GB in all), fed by a helper's research script
calling Ollama's qwen2.5:7b every ~10 s. These tests try to make the check cry wolf on steady swap, miss a burst, or
crash on what a real Mac prints.

    ~/.agents/venv/bin/python -m pytest lib/tests/test_swap_growth.py -v
"""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import health_checks as hc  # noqa: E402
import swap_growth as sg  # noqa: E402

NOW = datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)
GiB = 2**30
MiB = 2**20


def _usage(used_gb: float, total_gb: float | None = None) -> str:
    total_gb = used_gb + 1 if total_gb is None else total_gb
    return (f"total = {total_gb * 1024:.2f}M  used = {used_gb * 1024:.2f}M  "
            f"free = {(total_gb - used_gb) * 1024:.2f}M  (encrypted)")


def _sample(minutes_ago: float, used_gb: float, total_gb: float | None = None) -> str:
    total_gb = used_gb + 1 if total_gb is None else total_gb
    return f"{int((NOW - timedelta(minutes=minutes_ago)).timestamp())} {int(used_gb * GiB)} {int(total_gb * GiB)}"


def _state(used_gb, samples=(), free_gb=50.0, total_gb=None, swapfiles="", top_rss="", ollama=""):
    text = (f"swapusage={_usage(used_gb, total_gb)}\n"
            f"swap_samples={'|'.join(samples)}\n"
            f"swapfiles={swapfiles}\n"
            f"top_rss={top_rss}\n"
            f"ollama_clients={ollama}\n")
    st = sg.parse(text)
    st["disk_free_kb"] = int(free_gb * 1048576)
    return st


# ── parsing what a real Mac prints ──────────────────────────────────────────────────────────────────────────────

def test_parse_swapusage_reads_the_sysctl_line():
    assert sg.parse_swapusage("total = 4096.00M  used = 2425.44M  free = 1670.56M  (encrypted)") == (
        int(2425.44 * MiB), 4096 * MiB)


@pytest.mark.parametrize("text", ["", "garbage", "total = M used = M", "vm.swapusage: unknown oid", None])
def test_parse_swapusage_garbage_is_none(text):
    assert sg.parse_swapusage(text) is None


def test_parse_swapusage_reads_gigabyte_and_kilobyte_units():
    assert sg.parse_swapusage("total = 2.00G  used = 512.00K  free = 1.99G") == (512 * 1024, 2 * GiB)


def test_parse_skips_bad_sample_lines_instead_of_failing():
    st = sg.parse("swap_samples=1797539000 100 200|not a sample|1797539100 x y||1797539200 300 400\n")
    assert st["swap_samples"] == [(1797539000, 100, 200), (1797539200, 300, 400)]


def test_parse_reads_swapfiles_top_rss_and_ollama_clients():
    st = sg.parse("swapfiles=swapfile0:1797171844:1073741824,swapfile1:1797539348:1073741824,bad,\n"
                  "top_rss=9332736 2201 /Applications/Ollama.app/Contents/Resources/llama-server\x1f"
                  "2097152 88 /System/Library/Frameworks/Virtualization.framework/Versions/A/XPCServices/"
                  "com.apple.Virtualization.VirtualMachine.xpc/Contents/MacOS/com.apple.Virtualization.VirtualMachine\x1f"
                  "junk\x1f\n"
                  "ollama_clients=4242\tpython3\t/usr/bin/python3 research/run.py --model qwen2.5:7b --every 10\x1f"
                  "1570\tollama\t/Applications/Ollama.app/Contents/Resources/ollama serve\x1f\n")
    assert st["swapfiles"] == [("swapfile0", 1797171844, GiB), ("swapfile1", 1797539348, GiB)]
    assert st["top_rss"][0] == (9332736 * 1024, 2201, "llama-server")
    assert st["top_rss"][1][2] == "com.apple.Virtualization.VirtualMachine"
    assert len(st["top_rss"]) == 2
    # the Ollama server itself is never named as the "client" hitting Ollama
    assert st["ollama_clients"] == [(4242, "/usr/bin/python3 research/run.py --model qwen2.5:7b --every 10")]


def test_parse_of_empty_output_is_no_card():
    st = sg.parse("")
    st["disk_free_kb"] = 10 * 1048576
    assert sg.evaluate(st, NOW) is None


# ── when it fires ──────────────────────────────────────────────────────────────────────────────────────────────

def test_steady_swap_is_green_however_large():
    st = _state(9.0, [_sample(60, 9.0), _sample(45, 9.05), _sample(30, 8.95), _sample(15, 9.0)])
    sev, detail = sg.evaluate(st, NOW)
    assert sev == "green"
    assert "9.0 GB of swap" in detail and "steady" in detail


def test_one_gigabyte_in_ten_minutes_is_yellow():
    st = _state(4.3, [_sample(10, 3.0)])
    sev, detail = sg.evaluate(st, NOW)
    assert sev == "yellow"
    assert "growing" in detail and "1.3 GB per 10 min" in detail


def test_slow_growth_over_an_hour_is_not_an_alarm():
    st = _state(4.5, [_sample(60, 3.0)])           # 1.5 GB/h = 0.25 GB per 10 min
    assert sg.evaluate(st, NOW)[0] == "green"


def test_a_burst_after_a_flat_hour_is_caught_not_averaged_away():
    st = _state(4.2, [_sample(60, 3.0), _sample(45, 3.0), _sample(30, 3.0), _sample(10, 3.0)])
    assert sg.evaluate(st, NOW)[0] == "yellow"


def test_back_to_back_sweeps_minutes_apart_do_not_amplify_noise():
    # +300 MB one minute ago would be 3 GB per 10 min if a 1-minute interval counted
    st = _state(3.3, [_sample(1, 3.0)])
    assert sg.evaluate(st, NOW)[0] == "green"


def test_a_sample_from_the_future_is_ignored():
    st = _state(3.0, [_sample(-30, 0.0)])
    assert sg.evaluate(st, NOW)[0] == "green"


def test_a_reboot_that_empties_swap_is_not_growth():
    st = _state(0.2, [_sample(15, 10.0)])
    sev, detail = sg.evaluate(st, NOW)
    assert sev == "green" and "growing" not in detail


def test_swap_projected_to_fill_free_disk_within_an_hour_is_red():
    # 0.6 GB in 15 min = 2.4 GB/h; 1.2 GB free -> full in ~30 min, though under the 1 GB/10 min rate
    st = _state(3.6, [_sample(15, 3.0)], free_gb=1.2)
    sev, detail = sg.evaluate(st, NOW)
    assert sev == "red"
    assert "1.2 GB free" in detail and "min" in detail


def test_the_same_growth_with_plenty_of_disk_is_green():
    st = _state(3.6, [_sample(15, 3.0)], free_gb=60)
    assert sg.evaluate(st, NOW)[0] == "green"


def test_swapfile_total_growth_counts_even_when_used_lags():
    # macOS adds 1 GB swapfiles before they fill: the files are what take the disk
    st = _state(3.0, [_sample(10, 3.0, total_gb=4.0)], total_gb=6.0)
    assert sg.evaluate(st, NOW)[0] == "yellow"


def test_first_reading_with_swapfiles_appearing_fast_still_fires():
    born = lambda m: int((NOW - timedelta(minutes=m)).timestamp())  # noqa: E731
    files = ",".join([f"swapfile0:{born(5000)}:{GiB}", f"swapfile1:{born(8)}:{GiB}",
                      f"swapfile2:{born(5)}:{GiB}", f"swapfile3:{born(2)}:{GiB}"])
    sev, detail = sg.evaluate(_state(3.5, [], swapfiles=files), NOW)
    assert sev == "yellow"
    assert "3 new swapfiles in the last 10 min" in detail


def test_old_swapfiles_on_a_first_reading_are_green():
    born = int((NOW - timedelta(days=3)).timestamp())
    files = ",".join(f"swapfile{i}:{born}:{GiB}" for i in range(4))
    sev, detail = sg.evaluate(_state(3.5, [], swapfiles=files), NOW)
    assert sev == "green" and "first reading" in detail


def test_one_new_swapfile_alone_is_not_an_alarm():
    files = f"swapfile0:{int((NOW - timedelta(minutes=3)).timestamp())}:{GiB}"
    assert sg.evaluate(_state(1.0, [], swapfiles=files), NOW)[0] == "green"


# ── what the message says, so the fix is obvious ───────────────────────────────────────────────────────────────

TOP = ("9332736 2201 /Applications/Ollama.app/Contents/Resources/llama-server\x1f"
       "2097152 88 /usr/libexec/com.apple.Virtualization.VirtualMachine\x1f"
       "1048576 310 /Applications/Claude.app/Contents/MacOS/Claude\x1f")


def test_firing_names_the_top_memory_users_and_the_ollama_client():
    st = _state(4.3, [_sample(10, 3.0)], top_rss=TOP,
                ollama="4242\tpython3\t/usr/bin/python3 research/run.py --model qwen2.5:7b\x1f"
                       "1570\tollama\t/Applications/Ollama.app/Contents/Resources/ollama serve\x1f")
    sev, detail = sg.evaluate(st, NOW)
    assert sev == "yellow"
    assert "llama-server 8.9 GB (pid 2201)" in detail
    assert "com.apple.Virtualization.VirtualMachine 2.0 GB" in detail
    assert "pid 4242: /usr/bin/python3 research/run.py --model qwen2.5:7b" in detail
    assert "ollama serve" not in detail
    assert "nothing was stopped" in detail.lower()


def test_firing_with_nothing_on_ollama_says_so():
    sev, detail = sg.evaluate(_state(4.3, [_sample(10, 3.0)], top_rss=TOP), NOW)
    assert "nothing connected to Ollama" in detail


def test_green_stays_short():
    st = _state(3.0, [_sample(15, 3.0)], top_rss=TOP, ollama="4242\tpython3\tpython3 x.py\x1f")
    sev, detail = sg.evaluate(st, NOW)
    assert sev == "green" and "llama-server" not in detail and "4242" not in detail


def test_a_huge_command_line_is_cut_short():
    st = _state(4.3, [_sample(10, 3.0)], ollama="4242\tpython3\t" + "x" * 5000 + "\x1f")
    assert len(sg.evaluate(st, NOW)[1]) < 1500


# ── wiring into the machine-state sweep ────────────────────────────────────────────────────────────────────────

def test_the_card_is_on_every_mac_and_evaluated_with_the_machine_state():
    assert "memory:swap-growth" in hc.MACHINE_STATE_LABELS
    text = f"disk_free_kb={50 * 1048576}\ndisk_total_kb={228 * 1048576}\n" \
           f"swapusage={_usage(4.3)}\nswap_samples={_sample(10, 3.0)}\n"
    st = hc.parse_machine_state(text)
    res = {k: (s, d) for k, s, d in hc.evaluate_machine_state(st, NOW)}
    assert res["memory:swap-growth"][0] == "yellow"


def test_no_swap_reading_means_no_card():
    st = hc.parse_machine_state(f"disk_free_kb={50 * 1048576}\ndisk_total_kb={228 * 1048576}\n")
    assert "memory:swap-growth" not in {k for k, _, _ in hc.evaluate_machine_state(st, NOW)}


def test_the_machine_script_reads_swap_and_remembers_a_bounded_sample():
    s = hc._MACHINE_STATE_SCRIPT
    assert sg.SCRIPT in s
    assert "vm.swapusage" in s and "11434" in s and "swap-samples" in s and "/System/Volumes/VM" in s
    assert f"tail -{sg.KEEP_SAMPLES}" in sg.SCRIPT


def test_the_script_only_reads_it_never_stops_anything():
    lowered = sg.SCRIPT.lower()
    for word in ("kill", "bootout", "docker", "ollama stop", "launchctl", "rm "):
        assert word not in lowered


@pytest.mark.skipif(sys.platform != "darwin", reason="reads macOS sysctl and /System/Volumes/VM")
def test_the_real_script_emits_parseable_lines_and_trims_its_sample_file(tmp_path):
    logs = tmp_path / ".claude" / "logs"
    logs.mkdir(parents=True)
    (logs / "swap-samples").write_text("".join(f"{1797000000 + i} {i} {i}\n" for i in range(40)))
    out = subprocess.run(["bash", "-s"], input=sg.SCRIPT, capture_output=True, text=True, timeout=60,
                         env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}).stdout
    st = sg.parse(out)
    assert st["swap"] is not None
    assert len(st["swap_samples"]) == sg.KEEP_SAMPLES          # what it read: the previous samples, bounded
    kept = (logs / "swap-samples").read_text().splitlines()
    assert len(kept) == sg.KEEP_SAMPLES and kept[-1].split()[1] == str(st["swap"][0])   # this reading appended
