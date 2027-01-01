"""Terminal access for the current campaign. Ordinary offline CPython and Bash.

Use screen() for plain text and grid() for rows, cursor, colors and the event ID.
Example:
    from lcs import screen, play
    if "Continue" in screen():
        print(play(["Enter"], guard="Continue"))

Use normal files for records and tests. Files under software/ can transfer to a
new game. Keep world-specific data outside that directory. The game lives on
Windows and accepts keys only while this shell command is running.
"""

import json as _json
import socket as _socket
import sys as _sys


def _call(method, **arguments):
    if _sys.platform != "linux":
        raise RuntimeError("Use the lcs package in the campaign shell")
    request = _json.dumps({"op": method, "args": arguments}, ensure_ascii=False, allow_nan=False)
    with _socket.socket(_socket.AF_UNIX) as channel:
        channel.connect("/tmp/lcs.sock")
        channel.sendall(request.encode() + b"\n")
        with channel.makefile("rb") as reply:
            result = _json.loads(reply.readline())
    if "error" in result:
        raise RuntimeError(result["error"])
    return result["value"]


def grid(at=None):
    """Return a dict with id, lines, width, cursor and runs [row,col,len,color], zero-based. at is a recorded screen ID."""
    return _call("grid", at=at)


def screen(at=None):
    """Return the current or previously observed screen as a multiline string. No key is sent."""
    return "\n".join(grid(at)["lines"])


def play(keys, guard=None, *, after=None, stop_on=(), checks=(), inspect=(), details=False):
    """Press keys, returning the resulting plain text. Pass a single key or a list.

    guard must be visible before, after at the end. Matching ignores case.
    checks=[{"at":1,"expect":"Name"}] checks after key 1. stop_on=["Warning"]
    halts on any match. details=True returns a dict including sent, inspected,
    start_screen, end_screen and final. inspect=[1,3] selects intermediate screens.
    Interrupted batches raise RuntimeError and halt further input for this command.
    Maximum 128 individual keys across calls. Special names include Enter, Space,
    Esc, Tab, Backspace, Up, Down, Left, Right, PageUp, PageDown and F1 to F12.
    """
    result = _call(
        "play",
        keys=[keys] if isinstance(keys, str) else list(keys),
        guard=guard,
        after=after,
        stop_on=list(stop_on),
        checks=list(checks),
        inspect=list(inspect),
    )
    return result if details else result["text"]


def history(query="", *, before=None, limit=10):
    """List prior terminal observations newest first, up to 20. Read full details with grid(at=id)."""
    return _call("history", query=query, before=before, limit=limit)


def memory(action, **kwargs):
    """Use the memory tool, e.g. memory('read', name='scratchpad') or memory('list', query='docs/')."""
    return _call("memory", action=action, **kwargs)
