"""Render a state for injection, inside a character budget. One pass per degradation level."""

from __future__ import annotations

from itertools import accumulate
from pathlib import Path

from . import config
from .ledger import deadline_candidates, unresolved
from .record import facts_lines, needs_lines
from .util import oneline

DONE = ("done", "waived")
# (ask text cap, summary cap, short facts, ask detail): later levels give up more
LEVELS = (
    (None, None, False, 0),
    (300, None, False, 0),
    (150, None, False, 0),
    (150, 600, False, 0),
    (150, 200, False, 0),
    (150, 200, True, 0),
    (80, 200, True, 0),
    (40, 200, True, 0),
    (40, 200, True, 1),
    (40, 200, True, 2),
)
NOTE_ROOM = 90  # room kept for the "Omitted to fit" line


def _ask_line(ask: dict, cap: int | None, detail: int) -> str:
    if detail >= 2:
        return f"- {ask['id']} {ask['status']}"
    text = " ".join(ask["text"].split())
    if cap is not None and len(text) > cap:
        text = text[:cap] + f"… [{len(text) - cap} chars omitted]"
    line = f'- {ask["id"]} {ask["status"]}: "{text}"'
    if ask.get("assessment") and detail == 0:
        line += f" => {oneline(ask['assessment'], 200 if cap else config.ASSESSMENT_CAP)}"
    return line


def _clip(body: str, cap: int | None) -> str:
    if cap and len(body) > cap:
        return body[:cap] + f"… [{len(body) - cap} chars omitted]"
    return body


def _task_lines(tasks: list[dict]) -> list[str]:
    return [
        f"- {t['id']}: {t['task']} | {t['status']} | {t['evidence']}"
        for t in tasks
        if t["status"] not in ("done", "dropped")
    ]


def _deadline_lines(st: dict) -> list[str]:
    lines = [f"{d['text']} | {d['source']}" for d in st["summary"]["deadlines"]]
    return lines or deadline_candidates(unresolved(st))


def _compose(
    st: dict, level: tuple, header: str, footer: str, summary: bool, extra: list[str]
) -> tuple[list[str], int, list[str]]:
    """(lines without the finished-asks line, index where it goes, what was shortened)."""
    ask_cap, sum_cap, short_facts, detail = level
    s = st["summary"]
    opened = [a for a in st["asks"] if a["status"] not in (*DONE, "archived")]
    shortened = sum(1 for a in opened if ask_cap and len(" ".join(a["text"].split())) > ask_cap)
    out = [header]
    if st.get("status"):
        out.append(f"Status: {oneline(st['status'], 300)}")
    if st["needs"]:
        out += ["Needs you:", *needs_lines(st)]
    if opened:
        out += ["Open asks (verbatim):", *(_ask_line(a, ask_cap, detail) for a in opened)]
    slot = len(out)
    tasks = _task_lines(s["tasks"]) if summary else []
    if tasks:
        out += ["Open tasks:", _clip("\n".join(tasks), sum_cap)]
    if summary and s["decisions"]:
        body = "\n".join(f"- {d['what']} | {d['why']} | {d['who']}" for d in s["decisions"])
        out += ["Decisions:", _clip(body, sum_cap)]
    dls = _deadline_lines(st) if summary else []
    if dls:
        out += ["Deadlines:", *dls]
    if summary and s["next_action"]:
        out += ["Next action:", s["next_action"]]
    if summary and st.get("raw") and not (s["decisions"] or s["tasks"] or s["next_action"]):
        out += ["Summary:", _clip(st["raw"], sum_cap)]
    facts = [ln[2:] for ln in facts_lines(st["facts"])] if st["facts"] else []
    facts = [ln for ln in facts if not ln.startswith("cwd:") and not ln.endswith(": none")]
    out += [oneline(ln, 160) for ln in (facts[:1] if short_facts else facts)]
    out += extra
    out += [n for n in st["notes"] if n]
    if st["done_since"]:
        out.append("Done since last session: " + "; ".join(st["done_since"]))
    if footer:
        out.append(footer)
    omitted = []
    if detail == 1:
        omitted.append("assessments")
    if detail >= 2:
        omitted.append("ask texts (ids only)")
    if shortened:
        omitted.append(f"{shortened} ask texts shortened")
    if short_facts:
        omitted.append("facts")
    if sum_cap:
        omitted.append("summary text shortened")
    return out, slot, omitted


def _finished_line(labels: list[str], room: int) -> tuple[str, str]:
    """(line, omission note): as many finished ask ids as fit in `room` chars."""
    if not labels:
        return "", ""
    head = "Finished asks: "
    costs = list(accumulate(len(x) + 2 for x in labels))
    fit = sum(1 for c in costs if len(head) + c + 40 <= room)
    if fit == len(labels):
        return head + ", ".join(labels), ""
    line = head + ", ".join(labels[:fit]) + (", " if fit else "")
    line += f"(+{len(labels) - fit} older finished asks omitted)"
    if len(line) + 1 > room:
        return "", f"{len(labels)} finished asks"
    return line, f"{len(labels) - fit} finished asks"


def render(
    st: dict,
    header: str,
    footer: str = "",
    path: Path | None = None,
    include_summary: bool = True,
    cap: int = config.INJECT_CAP,
    extra: list[str] | None = None,
) -> str:
    finished = [f"{a['id']} ({a['status']})" for a in st["asks"] if a["status"] in DONE]
    last: list[str] = []
    for level in LEVELS:
        lines, slot, omitted = _compose(st, level, header, footer, include_summary, extra or [])
        tail = [f"Full record: {path}"] if path else []
        base = "\n".join(lines + tail)
        last = lines
        if len(base) + NOTE_ROOM <= cap:
            line, note = _finished_line(finished, cap - len(base) - NOTE_ROOM)
            if line:
                lines.insert(slot, line)
            if note:
                omitted = [*omitted, note]
            if omitted:
                tail.insert(0, "Omitted to fit: " + ", ".join(omitted) + ".")
            return "\n".join(lines + tail)
    cut = f"\n[… cut at {cap} chars; full record: {path}]"
    return "\n".join(last)[: cap - len(cut)] + cut
