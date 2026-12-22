"""Whether a program on this Mac is using a microphone right now: dictating, or on a call.

    mac_mic.py        prints yes or no

The Dot asks before it speaks, so MARVIN doesn't talk over the owner or into what they're dictating (marvin #1842). It
only asks macOS whether some program has a microphone open; it never opens one and hears nothing. Off a Mac, or on a
macOS too old to say (before 14), the answer is always no.
"""
from __future__ import annotations

import ctypes
import sys

_CORE_AUDIO = "/System/Library/Frameworks/CoreAudio.framework/CoreAudio"


class _Address(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


def _code(name: str) -> int:
    return int.from_bytes(name.encode(), "big")


def _read(lib, obj: int, selector: str) -> list[int]:
    address, size = _Address(_code(selector), _code("glob"), 0), ctypes.c_uint32(0)
    if lib.AudioObjectGetPropertyDataSize(obj, ctypes.byref(address), 0, None, ctypes.byref(size)) or not size.value:
        return []
    out = (ctypes.c_uint32 * (size.value // 4))()
    if lib.AudioObjectGetPropertyData(obj, ctypes.byref(address), 0, None, ctypes.byref(size), out):
        return []
    return list(out)


def in_use(read=None) -> bool:
    """True while any program is recording. False when it can't be told: then the Dot speaks as it always did."""
    try:
        if read is None:
            if sys.platform != "darwin":
                return False
            lib = ctypes.CDLL(_CORE_AUDIO)
            read = lambda obj, selector: _read(lib, obj, selector)  # noqa: E731
        return any(read(process, "piri") == [1] for process in read(1, "prs#"))   # each program: is it taking input?
    except (OSError, AttributeError, ValueError):
        return False


if __name__ == "__main__":
    print("yes" if in_use() else "no")
