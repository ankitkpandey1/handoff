"""Paths, atomic writes, the lock, git and the log. Stdlib only."""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import secrets
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import config


class LockTimeout(Exception):
    pass


def root() -> Path:
    return Path(os.environ.get(config.ROOT_ENV) or config.DEFAULT_ROOT).expanduser()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp(dt: datetime) -> str:
    return dt.strftime("%Y%m%dT%H%M%SZ")


def parse_iso(text: str) -> datetime | None:
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def age_text(then: str, now: datetime | None = None) -> str:
    dt = parse_iso(then)
    if dt is None:
        return "an unknown time"
    secs = max(0, int(((now or utcnow()) - dt).total_seconds()))
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if secs >= size:
            n = secs // size
            return f"{n} {unit}{'s' if n != 1 else ''}"
    return f"{secs} second{'s' if secs != 1 else ''}"


def log(message: str) -> None:
    """Best effort: logging must never raise."""
    try:
        path = root() / "handoff.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > config.LOG_MAX_BYTES:
            os.replace(path, path.with_name("handoff.log.1"))
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{iso(utcnow())} {message}\n")
    except Exception:
        pass


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.monotonic_ns()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None


@contextmanager
def locked(lockfile: Path, deadline: float):
    lockfile.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lockfile, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        end = time.monotonic() + deadline
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    raise LockTimeout(str(lockfile)) from None
                time.sleep(0.01)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


class Git:
    """A few read-only git calls sharing one time budget."""

    def __init__(self, cwd: str, budget: float = config.GIT_BUDGET) -> None:
        self.cwd = cwd
        self.end = time.monotonic() + budget

    def run(self, *args: str, strip: bool = True) -> str | None:
        left = self.end - time.monotonic()
        if left <= 0:
            return None
        env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
        try:
            out = subprocess.run(  # noqa: PLW1510
                ["git", "-C", self.cwd, *args],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=min(config.GIT_TIMEOUT, left),
                env=env,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if out.returncode != 0:
            return None
        return out.stdout.strip() if strip else out.stdout.rstrip("\n")


def project_key(cwd: str) -> str:
    """<basename>-<sha1(realpath)[:10]> of the git toplevel (found by walking up) or cwd."""
    base = Path(os.path.realpath(cwd))
    top = next((d for d in (base, *base.parents) if (d / ".git").exists()), base)
    name = re.sub(r"[^A-Za-z0-9._-]", "-", top.name or "root")
    return f"{name}-{hashlib.sha1(str(top).encode()).hexdigest()[:10]}"


def project_dir(cwd: str) -> Path:
    return root() / project_key(cwd)


FENCE = re.compile(r"```|~~~")  # neutralised wherever user text is rendered into Markdown


def clean(text: object, cap: int = 200, table: bool = False) -> str:
    """One safe line: newlines collapsed, leading #/>/- markers stripped, optional table escape."""
    flat = " ".join(str(text if text is not None else "").split())
    flat = FENCE.sub("'''", flat.lstrip("#> ").strip())
    if table:
        flat = flat.replace("|", "/")
    return oneline(flat, cap)


def safe_id(value: object) -> str:
    text = str(value or "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", text) or text.startswith("."):
        raise ValueError(f"unusable session id: {text[:40]!r}")
    return text


def oneline(text: str, cap: int) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= cap else flat[: cap - 1] + "…"


def fence(text: str) -> tuple[str, str]:
    """(open, close) marker lines with a random boundary that `text` cannot contain."""
    while True:
        token = secrets.token_hex(8)
        if token not in text:
            return f"<<<DATA {token}", f"DATA {token}>>>"


def file_mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None
