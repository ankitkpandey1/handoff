"""Shared helpers: real subprocess hook runs, synthetic transcripts, a tmp git repo."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
HOOK = REPO / "handoff" / "hook.py"


class Env:
    def __init__(self, tmp: Path) -> None:
        self.root = tmp / "store"
        self.repo = tmp / "repo"
        self.tmp = tmp
        self.repo.mkdir()
        for cmd in (
            ["git", "init", "-q", "-b", "main"],
            ["git", "config", "user.email", "t@example.com"],
            ["git", "config", "user.name", "T"],
        ):
            subprocess.run(cmd, cwd=self.repo, check=True)
        (self.repo / "a.txt").write_text("x")
        subprocess.run(["git", "add", "a.txt"], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=self.repo, check=True)
        self.n = 0

    @property
    def project(self) -> Path:
        from handoff.util import project_key

        return self.root / project_key(str(self.repo))

    def environ(self, **extra: str) -> dict:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("HANDOFF_ROOT", "CLAUDE_CODE_SESSION_ID")
        }
        env["HANDOFF_ROOT"] = str(self.root)
        env["HANDOFF_CLAUDE_BIN"] = "/nonexistent/claude"  # tests never call a model
        env.update(extra)
        return env

    def hook(self, event: str, payload: object, raw: str | None = None, **env: str):
        data = raw if raw is not None else json.dumps(payload)
        return subprocess.run(
            [sys.executable, str(HOOK), event],
            input=data,
            capture_output=True,
            text=True,
            env=self.environ(**env),
            timeout=30,
        )

    def cli(self, *args: str, stdin: str | None = None, **env: str):
        env.setdefault("PYTHONPATH", str(REPO))
        return subprocess.run(
            [sys.executable, "-m", "handoff", *args],
            input=stdin,
            capture_output=True,
            text=True,
            env=self.environ(**env),
            cwd=self.repo,
            timeout=30,
        )

    def transcript(self, name: str = "t") -> Transcript:
        return Transcript(self.tmp / f"{name}.jsonl")

    def payload(self, sid: str, tr: Transcript | None = None, **extra: object) -> dict:
        base = {"session_id": sid, "cwd": str(self.repo), "prompt_id": str(uuid.uuid4())}
        if tr is not None:
            base["transcript_path"] = str(tr.path)
        base.update(extra)
        return base


class Transcript:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.rows: list[dict] = []
        self.t = 0

    def _row(self, kind: str, message: dict | None, **extra: object) -> dict:
        self.t += 1
        row = {
            "type": kind,
            "uuid": str(uuid.uuid4()),
            "timestamp": f"2026-01-01T00:00:{self.t:02d}Z",
            "isSidechain": False,
        }
        if message is not None:
            row["message"] = message
        row.update(extra)
        self.rows.append(row)
        self.flush()
        return row

    def user(self, text: str, **extra: object) -> dict:
        return self._row("user", {"role": "user", "content": text}, **extra)

    def user_blocks(self, blocks: list[dict], **extra: object) -> dict:
        return self._row("user", {"role": "user", "content": blocks}, **extra)

    def assistant(self, blocks: list[dict]) -> dict:
        return self._row("assistant", {"role": "assistant", "content": blocks})

    def raw(self, row: dict) -> None:
        self.rows.append(row)
        self.flush()

    def flush(self) -> None:
        self.path.write_text("\n".join(json.dumps(r) for r in self.rows) + "\n")


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    e = Env(tmp_path)
    monkeypatch.setenv("HANDOFF_ROOT", str(e.root))  # for tests that import handoff in-process
    monkeypatch.setenv("HANDOFF_CLAUDE_BIN", "/nonexistent/claude")
    monkeypatch.delenv("HANDOFF_WORKER", raising=False)
    monkeypatch.delenv("HANDOFF_END_MODEL", raising=False)
    return e


SUMMARY = """<summary>
1. Primary request: demo.

## Decisions
- use sqlite | simplest | user
- skip auth | out of scope | Claude default

## Task matrix
| task | status | evidence |
|---|---|---|
| parse input | done | tests/test_parse.py passes |
| write report | in progress | draft exists |

## Deadlines
- ship by Friday 17:00 | A-1

## Alignment
| ask id | status | what Claude did / evidence | aligned | deviation |
|---|---|---|---|---|
| A-1 | in progress | report drafted | yes | - |
| A-2 | done | answered ORCHID | yes | - |
| A-99 | done | ghost row | yes | - |

## Next action
Finish the report and run the tests.
</summary>"""


def load_state(env: Env, sid: str) -> dict:
    return json.loads((env.project / "sessions" / f"{sid}.json").read_text())
