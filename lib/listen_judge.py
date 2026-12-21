"""Asks an add-on whether something heard was meant for MARVIN. The engine has the socket; the judgement is the add-on's.

`judge_command` in the satellite's config is a program that stays open: one JSON line in, one out.
    {"id": 1, "said": "what MARVIN just said", "heard": "what the mic heard"}
    {"id": 1, "verdict": "answer" | "unsure" | "quiet", "question": "..."}
Anything else (no program, a crash, too slow, nonsense) means quiet: MARVIN never speaks up because something broke.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path

log = logging.getLogger("marvin.satellite")
QUIET = ("quiet", "")


class Judge:
    def __init__(self, command: list[str], timeout_s: float = 2.0, retry_s: float = 60.0):
        self.command = [str(Path(command[0]).expanduser()), *command[1:]]
        self.timeout_s, self.retry_s = timeout_s, retry_s
        self._proc: asyncio.subprocess.Process | None = None
        self._ready = False
        self._reader: asyncio.Task | None = None
        self._asked: dict[int, asyncio.Future] = {}
        self._n = 0
        self._not_before = 0.0

    @property
    def ready(self) -> bool:
        return self._ready and self._proc is not None and self._proc.returncode is None

    async def open(self) -> None:
        """Starts the program if it isn't running. It says when it's ready, which can take a while the first time."""
        if (self._proc and self._proc.returncode is None) or time.monotonic() < self._not_before:
            return
        self._not_before = time.monotonic() + self.retry_s
        self._ready = False
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self.command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        except OSError as err:
            log.warning("the listening add-on didn't start: %s", err)
            return
        self._reader = asyncio.create_task(self._read(self._proc))

    async def _read(self, proc: asyncio.subprocess.Process) -> None:
        try:
            while line := await proc.stdout.readline():
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("ready") is True:
                    self._ready = True
                waiting = self._asked.pop(msg.get("id"), None) if isinstance(msg.get("id"), int) else None
                if waiting and not waiting.done():
                    waiting.set_result(msg)
        except ValueError:   # a line too long to be ours
            proc.kill()
        finally:
            if proc is self._proc:
                self._ready = False
                for waiting in self._asked.values():
                    if not waiting.done():
                        waiting.set_result({})
                self._asked.clear()

    async def __call__(self, said: str, heard: str) -> tuple[str, str]:
        if not self.ready:
            await self.open()
            return QUIET
        self._n += 1
        n, answer = self._n, asyncio.get_running_loop().create_future()
        self._asked[n] = answer
        try:
            self._proc.stdin.write(json.dumps({"id": n, "said": said, "heard": heard}).encode() + b"\n")
            await self._proc.stdin.drain()
            msg = await asyncio.wait_for(answer, self.timeout_s)
        except (OSError, asyncio.TimeoutError) as err:
            log.warning("the listening add-on didn't answer (%s)", type(err).__name__)
            return QUIET
        finally:
            self._asked.pop(n, None)
        verdict, question = msg.get("verdict"), msg.get("question")
        if verdict == "answer" and isinstance(question, str) and question.strip():
            return "answer", question
        return ("unsure", "") if verdict == "unsure" else QUIET

    async def close(self) -> None:
        if self._proc and self._proc.returncode is None:
            self._proc.kill()
            await self._proc.wait()
        if self._reader:
            await self._reader
