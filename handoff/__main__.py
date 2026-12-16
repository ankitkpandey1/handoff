"""CLI: python3 -m handoff show|list|prune|path|write."""

from __future__ import annotations

import argparse
import glob
import os
import sys
from pathlib import Path

from . import config, events, state, util, view


def _project(cwd: str | None) -> Path:
    return util.project_dir(cwd or os.getcwd())


def _find_transcript(sid: str) -> str | None:
    return next(iter(glob.glob(str(Path.home() / ".claude/projects/*" / f"{sid}.jsonl"))), None)


def cmd_show(a: argparse.Namespace) -> int:
    pdir = _project(a.cwd)
    path = pdir / "sessions" / f"{a.session}.json" if a.session else pdir / "LATEST.json"
    st = state.load(path)
    if st is None:
        print(f"no record at {path}", file=sys.stderr)
        return 1
    meta = st["meta"]
    header = f"Handoff record, session {meta['sid'][:8]}, {util.age_text(meta['ts'])} ago"
    md = path.with_suffix(".md")
    print(view.render(st, header, "", md, cap=10**9))
    return 0


def cmd_list(a: argparse.Namespace) -> int:
    text = util.read_text(_project(a.cwd) / "INDEX.md")
    if text is None:
        print("no handoff records for this project", file=sys.stderr)
        return 1
    print(text.rstrip())
    return 0


def cmd_path(a: argparse.Namespace) -> int:
    print(_project(a.cwd))
    return 0


def cmd_prune(a: argparse.Namespace) -> int:
    total = 0
    if util.root().is_dir():
        for pdir in sorted(p for p in util.root().iterdir() if (p / "sessions").is_dir()):
            total += events.prune_project(pdir)
    print(
        f"removed {total} files older than {config.RETENTION_DAYS} days "
        f"or past {config.HISTORY_MAX_FILES} history files"
    )
    return 0


def cmd_write(a: argparse.Namespace) -> int:
    sid = a.session or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not sid:
        print("need --session (or CLAUDE_CODE_SESSION_ID)", file=sys.stderr)
        return 2
    summary = sys.stdin.read() if a.stdin else ""
    if not summary.strip():
        print("write --stdin needs the summary text on stdin", file=sys.stderr)
        return 2
    inp = {
        "session_id": sid,
        "cwd": a.cwd or os.getcwd(),
        "transcript_path": a.transcript or _find_transcript(sid),
    }
    upd = events.update_from_summary(summary)
    p, _ = events.write_record(inp, "skill", upd)
    print(f"wrote {p.md}")
    return 0


def cmd_endworker(a: argparse.Namespace) -> int:
    from . import endjob

    return endjob.run(a.session, a.transcript or "", a.cwd or os.getcwd(), a.token)


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)
    ap = argparse.ArgumentParser(prog="handoff")
    ap.add_argument("--cwd", help="project directory (default: current)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("show", help="print a record (default: latest for the project)")
    s.add_argument("--session")
    s.set_defaults(fn=cmd_show)
    sub.add_parser("list", help="print the project's INDEX").set_defaults(fn=cmd_list)
    sub.add_parser("prune", help="apply retention").set_defaults(fn=cmd_prune)
    sub.add_parser("path", help="print the project's store directory").set_defaults(fn=cmd_path)
    w = sub.add_parser("write", help="write a record now from a summary on stdin")
    w.add_argument("--stdin", action="store_true")
    w.add_argument("--session")
    w.add_argument("--transcript")
    w.set_defaults(fn=cmd_write)
    e = sub.add_parser("endworker", help="(internal) end-of-session update, run by SessionEnd")
    e.add_argument("--session", required=True)
    e.add_argument("--transcript")
    e.add_argument("--token")
    e.set_defaults(fn=cmd_endworker)
    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except util.LockTimeout as exc:
        print(f"handoff: store is busy ({exc}); try again", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
