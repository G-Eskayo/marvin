"""The Dot's timers: they ring once, on time, and survive cancels, a dropped link and a restart (marvin #1816)."""
import asyncio
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import marvin_satellite as ms  # noqa: E402
from wait_until import wait_until  # noqa: E402


async def until(cond):
    assert await asyncio.to_thread(wait_until, cond, 5.0, 0.01)


def timer(tid="a", in_s=0.05, seconds=60):
    return {"id": tid, "seconds": seconds, "name": None, "endsAt": (time.time() + in_s) * 1000}


def rig(connected=True, rang_fails=False):
    sent, told = [], []

    async def rang(tid):
        told.append(tid)
        if rang_fails:
            raise OSError("down")
    clock = ms.TimerClock(lambda e, t: sent.append((e, t["id"])), rang)
    if connected:
        clock.connected.set()
    return clock, sent, told


def test_it_rings_once_and_the_endpoint_is_told():
    async def go():
        clock, sent, told = rig()
        t = timer()
        clock.update([t])
        clock.update([t])
        await until(lambda: told)
        clock.update([t])   # a stale list naming one that already rang
        assert clock._tasks == {}
        assert sent == [("STARTED", "a"), ("FINISHED", "a")] and told == ["a"]
    asyncio.run(go())


def test_a_cancelled_timer_never_rings_and_the_other_still_does():
    async def go():
        clock, sent, _ = rig()
        a, b = timer("a", 0.05), timer("b", 0.15)
        clock.update([a, b])
        clock.update([b])
        await until(lambda: ("FINISHED", "b") in sent)
        assert ("CANCELLED", "a") in sent and ("FINISHED", "a") not in sent and ("FINISHED", "b") in sent
    asyncio.run(go())


def test_one_that_ends_while_the_dot_is_away_rings_when_it_is_back():
    async def go():
        clock, sent, _ = rig(connected=False)
        t = timer()
        clock.update([t])
        await until(lambda: time.time() * 1000 > t["endsAt"] + 50)
        assert ("FINISHED", "a") not in sent
        clock.connected.set()
        await until(lambda: ("FINISHED", "a") in sent)
        assert sent[-1] == ("FINISHED", "a")
    asyncio.run(go())


def test_a_ring_that_cannot_be_sent_is_tried_again():
    async def go():
        clock, _, told = rig()
        tries = []

        def send(event, t):
            if event == "FINISHED":
                tries.append(event)
                if len(tries) == 1:
                    raise ConnectionError("gone")
        clock.send = send
        clock.update([timer(in_s=0)])
        await until(lambda: told)
        assert len(tries) == 2 and told == ["a"]
    asyncio.run(go())


def test_it_still_counts_as_rung_when_the_endpoint_is_down():
    async def go():
        clock, sent, told = rig(rang_fails=True)
        t = timer(in_s=0)
        clock.update([t])
        await until(lambda: told)
        clock.update([t])
        assert clock._tasks == {}
        assert [e for e, _ in sent].count("FINISHED") == 1
    asyncio.run(go())


def test_after_a_restart_running_timers_are_picked_up_once_the_endpoint_answers(monkeypatch):
    async def go():
        clock, sent, _ = rig()
        calls = []

        async def fetch():
            calls.append(1)
            if len(calls) < 3:
                raise OSError("starting")
            return [timer(in_s=0)]
        real = asyncio.sleep
        monkeypatch.setattr(ms.asyncio, "sleep", lambda s: real(0))
        assert await ms.restore_timers(clock, fetch)
        await until(lambda: ("FINISHED", "a") in sent)
        assert ("FINISHED", "a") in sent
    asyncio.run(go())


def test_the_turn_reply_and_timer_calls_over_real_http():
    seen = []

    class H(BaseHTTPRequestHandler):
        def _reply(self, data):
            body = json.dumps({"ok": True, "data": data}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            seen.append(self.path)
            self._reply({"timers": [{"id": "x"}]})

        def do_POST(self):
            seen.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            if self.path == "/voice":
                self.send_response(200)
                self.end_headers()
                for e in ({"type": "sentence", "text": "Timer set."}, {"type": "done", "timers": [{"id": "x"}]}):
                    self.wfile.write(json.dumps(e).encode() + b"\n")
            else:
                self._reply({"found": True})

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/voice"
    got = []

    async def go():
        said = [s async for s in ms.voice_endpoint(url, "dot", on_timers=got.append)("set a timer")]
        assert said == ["Timer set."]
        fetch, rang = ms.timer_calls(url, "dot kitchen")
        assert await fetch() == [{"id": "x"}]
        await rang("x")
    asyncio.run(go())
    srv.shutdown()
    assert got == [[{"id": "x"}]]
    assert seen[1:] == ["/voice/timers?source=dot%20kitchen", ("/voice/timers/rang", {"source": "dot kitchen", "id": "x"})]
