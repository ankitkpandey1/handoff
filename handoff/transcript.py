"""Read user asks and edited files from a Claude Code transcript (JSONL)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

# rows that are never an ask (shapes verified against real transcripts: structure only)
SKIP_PREFIXES = (
    "<local-command-",
    "<bash-input>",
    "<bash-stdout>",
    "<bash-stderr>",
    "<task-notification>",
    "[Request interrupted by user",
)
EDIT_TOOLS = {"Edit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}
CONTROL_COMMANDS = {
    "/compact", "/clear", "/resume", "/exit", "/quit", "/help", "/model", "/cost", "/context",
    "/status", "/config", "/login", "/logout", "/mcp", "/hooks", "/plugin", "/reload-plugins",
    "/doctor", "/usage", "/permissions", "/agents", "/ide", "/vim", "/theme", "/memory",
}  # fmt: skip
_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_CMD_NAME = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.S)
_CMD_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)


@dataclass
class Scan:
    asks: list[dict] = field(default_factory=list)  # {uuid, ts, text}
    edited: list[str] = field(default_factory=list)
    last_uuid: str | None = None
    stamp: list[int] = field(default_factory=list)
    fresh: bool = False  # a real prompt or reply after the cursor


def _blocks(row: dict, kind: str) -> list[dict]:
    message = row.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [b for b in content if isinstance(b, dict) and b.get("type") == kind]


def _text_of(row: dict) -> str | None:
    message = row.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        if _blocks(row, "tool_result"):
            return None
        content = "\n".join(b.get("text", "") for b in _blocks(row, "text"))
    return content if isinstance(content, str) else None


def prompt_text(row: dict) -> str | None:
    """The user's words in a row, or None when the row is not a real prompt."""
    if row.get("type") != "user" or row.get("isMeta"):
        return None
    if row.get("isCompactSummary") or row.get("isSidechain"):
        return None
    content = _text_of(row)
    if content is None:
        return None
    text = _REMINDER.sub("", content).strip()
    if not text or text.startswith(SKIP_PREFIXES):
        return None
    name = _CMD_NAME.search(text)
    if name:
        cmd = name.group(1).strip()
        if cmd in CONTROL_COMMANDS:
            return None
        args = _CMD_ARGS.search(text)
        return f"{cmd} {args.group(1).strip()}".strip() if args else cmd
    if text.startswith(("<command-message>", "<command-args>")):
        return None
    return text


def _edits(row: dict) -> list[tuple[object, str]]:
    """(tool_use id, path) of each file-editing tool call in an assistant row."""
    if row.get("type") != "assistant" or row.get("isSidechain"):
        return []
    out = []
    for block in _blocks(row, "tool_use"):
        key = EDIT_TOOLS.get(block.get("name", ""))
        inp = block.get("input")
        if key and isinstance(inp, dict) and isinstance(inp.get(key), str):
            out.append((block.get("id"), inp[key]))
    return out


def assistant_text(row: dict) -> str | None:
    """Text blocks of an assistant reply (no tool_use, no thinking), or None."""
    if row.get("type") != "assistant" or row.get("isSidechain"):
        return None
    return (_text_of(row) or "").strip() or None


def read_rows(path: str | None) -> list[dict]:
    if not path:
        return []
    rows: list[dict] = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        pass
    return rows


def stamp(path: str | None) -> list[int]:
    """[size, mtime_ns] of the transcript; [] when it cannot be read."""
    try:
        info = os.stat(path or "")
    except OSError:
        return []
    return [info.st_size, info.st_mtime_ns]


def scan(path: str | None, cursor: str | None, rows: list[dict] | None = None) -> Scan:
    """Rows after `cursor` (a row uuid). An unknown cursor rescans everything."""
    result = Scan(last_uuid=cursor, stamp=stamp(path))
    rows = read_rows(path) if rows is None else rows
    start = 0
    if cursor:
        for i, row in enumerate(rows):
            if row.get("uuid") == cursor:
                start = i + 1
    edits, failed = [], set()
    for row in rows[start:]:
        text = prompt_text(row)
        if text is not None:
            result.asks.append({"uuid": row.get("uuid"), "ts": row.get("timestamp"), "text": text})
        result.fresh = result.fresh or text is not None or assistant_text(row) is not None
        edits += _edits(row)
        failed |= {b.get("tool_use_id") for b in _blocks(row, "tool_result") if b.get("is_error")}
    for tool_id, name in edits:  # a denied or failed write did not edit the file
        if tool_id not in failed and name not in result.edited:
            result.edited.append(name)
    for row in reversed(rows):
        if row.get("uuid"):
            result.last_uuid = row["uuid"]
            break
    return result
