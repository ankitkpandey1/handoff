"""Hook entry point: python3 hook.py <PreCompact|PostCompact|SessionStart|SessionEnd>.

Any failure is logged; the process always exits 0 and prints nothing on failure,
so a compaction or a session start is never blocked.
"""

from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != HERE]
sys.path.insert(0, os.path.dirname(HERE))


def run(event: str, raw: str) -> str:
    from handoff import events

    inp = json.loads(raw)
    if not isinstance(inp, dict):
        raise ValueError("stdin is not a JSON object")
    if event == "PreCompact":
        return events.precompact(inp)
    if event == "PostCompact":
        events.postcompact(inp)
        return ""
    if event == "SessionStart":
        return events.session_start(inp)
    if event == "SessionEnd":
        events.session_end(inp)
        return ""
    raise ValueError(f"unknown event {event!r}")


def main(argv: list[str]) -> int:
    event = argv[1] if len(argv) > 1 else ""
    os.umask(0o077)  # the store holds your prompts: private to you
    try:
        out = run(event, sys.stdin.buffer.read().decode("utf-8", "replace"))
        if out:  # bytes, so a non-UTF-8 stdout encoding cannot make the write fail
            sys.stdout.buffer.write(out.encode("utf-8", "replace"))
            sys.stdout.buffer.flush()
    except BaseException as exc:  # noqa: BLE001  never block Claude Code
        try:
            from handoff import util

            util.log(f"{event}: {type(exc).__name__}: {exc}")
        except BaseException:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
