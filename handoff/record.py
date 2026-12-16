"""Parse model summary text into structured updates; render a state as the markdown record.

The record file is a rendering of the session state (sessions/<sid>.json). It is never parsed back.
"""

from __future__ import annotations

import json
import re

from . import config
from .util import clean, oneline

SECTIONS = ("Decisions", "Task matrix", "Deadlines", "Alignment", "Next action")


# ---------- model summary text -> sections ----------


def _headings(text: str) -> list[tuple[int, int, int, str | None]]:
    """(start, end, level, section name or None) for each heading line."""
    out = []
    names = "|".join(SECTIONS)
    named = re.compile(
        rf"^(?:\d+[.)]\s*)?(?:\*\*)?({names})(?:\*\*)?:?(?:\s*[-–—:(].*)?\s*$", re.IGNORECASE
    )
    for m in re.finditer(
        r"^(#{1,6})[ \t]*(.+?)[ \t]*$|^\*\*(.+?)\*\*:?[ \t]*$", text, re.MULTILINE
    ):
        raw = m.group(2) or m.group(3)
        level = len(m.group(1)) if m.group(1) else 9
        hit = named.match(raw.strip())
        name = None
        if hit:
            name = next(s for s in SECTIONS if s.lower() == hit.group(1).lower())
        out.append((m.start(), m.end(), level, name))
    return out


def parse_summary(text: str) -> dict[str, str]:
    """Pull the five requested sections out of a compaction summary."""
    text = re.sub(r"</?summary>|</?analysis>", "", text)
    heads = _headings(text)
    found: dict[str, str] = {}
    for i, (_, end, level, name) in enumerate(heads):
        if name is None or name in found:
            continue
        stop = len(text)
        for nxt in heads[i + 1 :]:
            if nxt[3] is not None or nxt[2] <= level:
                stop = nxt[0]
                break
        body = text[end:stop].strip()
        if body:
            found[name] = body
    return found


def split_cells(line: str) -> list[str]:
    """Cells of a `a | b | c` line; an escaped pipe stays inside its cell."""
    return [c.strip().replace("\\|", "/") for c in re.split(r"(?<!\\)\|", line)]


def table_rows(body: str) -> list[list[str]]:
    """Data rows of the first markdown table in body (header and rule rows skipped)."""
    rows = []
    for line in body.split("\n"):
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = split_cells(line.strip("|"))
        if all(re.fullmatch(r":?-+:?", c) or not c for c in cells):
            continue
        rows.append(cells)
    return rows[1:]  # first row is the header


def first_line(body: str) -> str:
    for line in body.split("\n"):
        line = re.sub(r"^[\s>*\-\d.)]+", "", line).strip()
        if line:
            return line
    return ""


def bullet_cells(body: str) -> list[list[str]]:
    """'- a | b | c' lines as cell lists."""
    rows = []
    for line in body.split("\n"):
        line = re.sub(r"^\s*(?:[-*]|\d+[.)])\s+", "", line).strip()
        if line and not line.startswith("|"):
            rows.append(split_cells(line))
    return rows


# ---------- state -> markdown ----------


def fmt_ask(ask: dict, sid: str) -> str:
    text = ask["text"]
    if len(text) > config.ASK_RECORD_CAP:
        cut = len(text) - config.ASK_RECORD_CAP
        text = (
            text[: config.ASK_RECORD_CAP]
            + f"\n[… {cut} of {len(ask['text'])} chars omitted; full: sessions/{sid}.json]"
        )
    lines = [f"- **{ask['id']}** [{ask['status']}] {clean(ask['ts'], 40)}"]
    lines += ["  > " + ln if ln else "  >" for ln in text.split("\n")]
    if ask.get("assessment"):
        lines.append("  assessment: " + oneline(ask["assessment"], config.ASSESSMENT_CAP))
    return "\n".join(lines)


def facts_lines(facts: dict) -> list[str]:
    dirty, edited = facts.get("dirty", []), facts.get("edited", [])
    more = f" (+{len(dirty) - config.DIRTY_LIST} more)" if len(dirty) > config.DIRTY_LIST else ""
    shown = ", ".join(dirty[: config.DIRTY_LIST]) or "none"
    ed = edited[: config.EDITED_LIST]
    more_e = f" (+{len(edited) - len(ed)} more)" if len(edited) > len(ed) else ""
    return [
        f"- cwd: {facts.get('cwd', '-')}",
        f"- branch: {facts.get('branch', '-')}; HEAD: {facts.get('head', '-')}",
        f"- dirty files ({len(dirty)}): {shown}{more}",
        f"- files edited since last record ({len(edited)}): {', '.join(ed) or 'none'}{more_e}",
    ]


def _cell(value: object) -> str:
    return clean(value, 200, table=True)


def summary_md(st: dict) -> str:
    s = st["summary"]
    if not st.get("summary_seen"):
        return "pending"
    if st.get("raw") and not (s["decisions"] or s["tasks"] or s["deadlines"] or s["next_action"]):
        note = st["raw"]
        return "### Raw summary (none of the requested sections found)\n" + note
    parts = ["### Decisions"]
    parts += [
        f"- {_cell(d['what'])} | {_cell(d['why'])} | {_cell(d['who'])}" for d in s["decisions"]
    ]
    if not s["decisions"]:
        parts.append("(none)")
    parts += ["", "### Task matrix", "| id | task | status | evidence |", "|---|---|---|---|"]
    parts += [
        f"| {t['id']} | {_cell(t['task'])} | {t['status']} | {_cell(t['evidence'])} |"
        for t in s["tasks"]
    ]
    parts += ["", "### Deadlines"]
    parts += [f"- {_cell(d['text'])} | {_cell(d['source'])}" for d in s["deadlines"]] or ["(none)"]
    parts += [
        "",
        "### Alignment",
        "| ask id | status | evidence | aligned | deviation |",
        "|---|---|---|---|---|",
    ]
    parts += [
        f"| {a['ask_id']} | {a['status']} | {_cell(a['did'])} | {a['aligned']} "
        f"| {_cell(a['deviation'])} |"
        for a in s["alignment"]
    ]
    parts += ["", "### Next action", _cell(s["next_action"]) or "-"]
    return "\n".join(parts)


def render_md(st: dict, deadline_lines: list[str]) -> str:
    from .ledger import visible

    m = st["meta"]
    title = (
        f"# Handoff {m['project']} — {m['ts']} — session {m['sid'][:8]} — trigger {m['trigger']}"
    )
    meta = json.dumps(m, ensure_ascii=False).replace(">", "\\u003e")
    sections: dict[str, str] = {}
    if st.get("status"):
        sections["Status"] = clean(st["status"], 300)
    if st["needs"]:
        sections["Needs you"] = "\n".join(needs_lines(st))
    sections["Facts"] = "\n".join(facts_lines(st["facts"]))
    asks = visible(st)
    sections["Asks ledger"] = "\n".join(fmt_ask(a, m["sid"]) for a in asks) or "(no asks recorded)"
    sections["Deadline candidates"] = (
        "(candidates, from your asks)\n" + "\n".join(deadline_lines)
        if deadline_lines
        else "(none found)"
    )
    sections["Summary"] = summary_md(st)
    sections["Notes"] = "\n".join(clean(n, 300) for n in st["notes"]) or "(none)"
    if st["done_since"]:
        sections["Done since last session"] = "; ".join(st["done_since"])
    parts = [title, f"<!-- handoff {meta} -->", ""]
    for name, body in sections.items():
        parts += [f"## {name}", body.rstrip("\n"), ""]
    return "\n".join(parts)


def needs_lines(st: dict) -> list[str]:
    return [
        f"- {n['ask_id']}: {clean(n['text'], config.NEEDS_ITEM_CAP)}"
        for n in st["needs"][: config.NEEDS_MAX]
    ]
