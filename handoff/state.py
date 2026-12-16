"""Per-session state: sessions/<sid>.json is the single source of truth.

Everything else (the markdown record, LATEST.md, the injection) is rendered from it, never parsed
back. One atomic replace commits the record fields, the ask ledger, the cursor and the rev counter.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import config
from .util import atomic_write, read_text


def new(sid: str, project: str, cwd: str) -> dict:
    return {
        "v": config.STATE_VERSION,
        "rev": 0,
        "meta": {"sid": sid, "project": project, "cwd": cwd},
        "cursor": None,
        "next": 1,
        "asks": [],
        "post": [],
        "seen": [],
        "next_task": 1,
        "facts": {},
        "status": "",
        "needs": [],
        "notes": [],
        "done_since": [],
        "summary": {
            "decisions": [],
            "tasks": [],
            "deadlines": [],
            "alignment": [],
            "next_action": "",
        },
        "summary_seen": False,
        "raw": "",
    }


def load(path: Path) -> dict | None:
    """The stored state, or None when absent or unreadable."""
    try:
        data = json.loads(read_text(path) or "")
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("v") != config.STATE_VERSION:
        return None
    base = new("", "", "")
    base.update(data)
    return base


def save(path: Path, st: dict, bump: bool = True) -> None:
    if bump:
        st["rev"] = int(st.get("rev", 0)) + 1
    atomic_write(path, json.dumps(st, ensure_ascii=False, indent=1))


def seed_from(st: dict, other: dict) -> None:
    """A fresh session inherits the open tasks and the decisions of the latest handoff."""
    src = other["summary"]
    st["summary"]["tasks"] = [t for t in src["tasks"] if t["status"] not in ("done", "dropped")]
    st["summary"]["decisions"] = list(src["decisions"])
    st["next_task"] = other["next_task"]
    if st["summary"]["tasks"] or st["summary"]["decisions"]:
        st["summary_seen"] = True
