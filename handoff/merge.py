"""Turn a model's output (summary text or worker JSON) into one update, and merge it into a state.

Both writers go through here, so they share one record model. Rules:
- a section the model omitted or left empty keeps its prior value (nothing is wiped);
- a task leaves only when it is explicitly done or dropped, a missing row means carried forward;
- 'done' without evidence is kept as 'in progress (unverified)'; a misaligned ask is never archived.
"""

from __future__ import annotations

import re

from . import config, ledger, record
from .util import clean, oneline

FINISHED = ("done", "dropped")
UNVERIFIED = "in progress (unverified)"


_ENUMERATOR = re.compile(r"^\s*(?:T-?\d{1,4}\s*[.:)]|\d{1,3}[.:)](?=\s))\s*", re.I)


def task_row(task: object, status: object, evidence: object, tid: object = "") -> dict | None:
    name = _ENUMERATOR.sub("", clean(task, 160, table=True))
    if not name:
        return None
    state = ledger.enum(status, ledger.TASK_STATUSES, "in progress")
    proof = clean(evidence, 200, table=True) or "-"
    if state in FINISHED and not ledger.has_evidence(proof):
        state = UNVERIFIED
    num = re.fullmatch(r"[*`]*T-(\d+)[*`]*", str(tid or "").strip(), re.I)
    return {
        "id": f"T-{num.group(1)}" if num else "",
        "task": name,
        "status": state,
        "evidence": proof,
    }


def decision_row(what: object, why: object, who: object) -> dict | None:
    text = clean(what, 200, table=True)
    if not text:
        return None
    return {
        "what": text,
        "why": clean(why, 200, table=True) or "-",
        "who": clean(who, 40, table=True) or "-",
    }


def deadline_row(text: object, source: object) -> dict | None:
    body = clean(text, 200, table=True)
    return {"text": body, "source": clean(source, 20, table=True) or "-"} if body else None


def align_row(ask_id: object, status: object, did: object, aligned: object, dev: object):
    state = ledger.enum(status, ledger.ASK_STATUSES, "in progress")
    no = aligned is False or str(aligned).strip().lower() in ("no", "false", "n")
    return {
        "ask_id": clean(ask_id, 20, table=True),
        "status": state,
        "did": clean(did, 300, table=True) or "-",
        "aligned": "no" if no else "yes",
        "deviation": clean(dev, 300, table=True) or "-",
    }


def empty_update() -> dict:
    return {
        "status_line": "",
        "tasks": [],
        "decisions": [],
        "alignment": [],
        "alignment_present": False,
        "needs_you": [],
        "deadlines": [],
        "next_action": "",
        "unknown": [],
    }


def from_text(summary: str) -> dict:
    """The five requested sections of a compaction summary as an update."""
    parts = record.parse_summary(summary)
    upd = empty_update()
    cells = record.table_rows
    pad = lambda row, n: (row + [""] * n)[:n]  # noqa: E731
    for r in cells(parts.get("Task matrix", "")):
        i, t, s, e = pad(r, 4) if len(r) >= 4 else ["", *pad(r, 3)]  # id | task | status | evidence
        if row := task_row(t, s, e, i):
            upd["tasks"].append(row)
    for r in record.bullet_cells(parts.get("Decisions", "")):
        w, y, o = pad(r, 3)
        if row := decision_row(w, y, o):
            upd["decisions"].append(row)
    for r in record.bullet_cells(parts.get("Deadlines", "")):
        t, s = pad(r, 2)
        if row := deadline_row(t, s):
            upd["deadlines"].append(row)
    if "Alignment" in parts:
        upd["alignment_present"] = True
        for r in cells(parts["Alignment"]):
            i, s, e, a, d = pad(r, 5)
            upd["alignment"].append(align_row(re.sub(r"[*`]", "", i), s, e, a, d))
    upd["next_action"] = clean(record.first_line(parts.get("Next action", "")), 300)
    upd["found"] = bool(parts)
    return upd


# ---------- merge ----------


_STOP = {"an", "the", "of", "for", "to", "and", "in", "on", "is", "we", "it", "with"}


def _key(text: str) -> str:
    """Lowercase words (keeping + # . - inside them), no enumerators or stop words."""
    words = re.findall(r"\w[\w+#.\-]*", _ENUMERATOR.sub("", text).lower())
    return " ".join(w for w in (w.rstrip(".-") for w in words) if w not in _STOP)


def _merge_rows(old: list[dict], new: list[dict], field: str, cap: int) -> list[dict]:
    index = {_key(r[field]): i for i, r in enumerate(old)}
    out = list(old)
    for row in new:
        k = _key(row[field])
        if k in index:
            out[index[k]] = row
        else:
            index[k] = len(out)
            out.append(row)
    return out[-cap:] if len(out) > cap else out


def _merge_tasks(st: dict, new: list[dict]) -> list[dict]:
    """Update a task by its id (or, for a legacy row, its name); a new task gets the next id."""
    tasks = st["summary"]["tasks"]
    for row in new:
        same = [t for t in tasks if t["id"] == row["id"]] if row["id"] else []
        same = same or [t for t in tasks if _key(t["task"]) == _key(row["task"])]
        if same:
            same[0].update({**row, "id": same[0]["id"]})
        else:
            tasks.append({**row, "id": f"T-{st['next_task']}"})
            st["next_task"] += 1
    while len(tasks) > config.TASKS_MAX:  # only finished tasks are ever dropped
        old = next((t for t in tasks if t["status"] in FINISHED), None)
        if old is None:
            break
        tasks.remove(old)
    return tasks


def _needs_text(ask: dict, row: dict) -> str:
    why = row["deviation"] if ledger.has_evidence(row["deviation"]) else row["did"]
    return f'asked "{oneline(ask["text"], 60)}"; differs: {why}'


def _merge_needs(st: dict, upd: dict) -> None:
    by_id = {a["id"]: a for a in st["asks"]}
    rows = {r["ask_id"]: r for r in upd["alignment"] if r["ask_id"] in by_id}
    needs = [n for n in st["needs"] if n["ask_id"] not in rows]
    for ask_id, row in rows.items():
        if row["aligned"] == "no" and by_id[ask_id]["status"] != "archived":
            needs.append({"ask_id": ask_id, "text": clean(_needs_text(by_id[ask_id], row), 300)})
    fresh = {n["ask_id"] for n in upd["needs_you"]}
    needs = [n for n in needs if n["ask_id"] not in fresh] + upd["needs_you"]
    live = {a["id"] for a in st["asks"] if a["status"] != "archived"}
    st["needs"] = [n for n in needs if n["ask_id"] in live][-config.NEEDS_MAX :]


def apply_update(st: dict, upd: dict, judged: set[str] | None = None) -> None:
    s = st["summary"]
    st["summary_seen"] = True
    _merge_tasks(st, upd["tasks"])
    s["decisions"] = _merge_rows(s["decisions"], upd["decisions"], "what", config.DECISIONS_MAX)
    if upd["deadlines"]:
        s["deadlines"] = upd["deadlines"]
    if upd["next_action"]:
        s["next_action"] = upd["next_action"]
    if upd["status_line"]:
        st["status"] = upd["status_line"]
    notes = [n for n in st["notes"] if not n.startswith(("Alignment:", "Unverified:", "Dropped"))]
    known = {a["id"] for a in st["asks"]}
    if upd["alignment_present"]:
        unknown, missing = ledger.apply_alignment(st, upd["alignment"], judged)
        rows = [r for r in upd["alignment"] if r["ask_id"] in known]
        s["alignment"] = _merge_rows(s["alignment"], rows, "ask_id", 10**6)
        unknown = unknown + upd["unknown"]
    else:
        unknown = list(upd["unknown"])
        missing = [a["id"] for a in ledger.unresolved(st) if judged is None or a["id"] in judged]
    for ask in st["asks"]:
        if ask["id"] in missing and ask["status"] == "open":
            ask["status"] = "unverified"
    if unknown:
        ids = ", ".join(sorted(set(unknown)))
        notes.append(f"Alignment: dropped unknown ask ids: {ids}")
    if missing:
        notes.append("Unverified: no Alignment row for " + ", ".join(missing))
    st["notes"] = notes
    _merge_needs(st, upd)
    live = {a["id"] for a in st["asks"] if a["status"] != "archived"}
    s["alignment"] = [r for r in s["alignment"] if r["ask_id"] in live]


def evict_finished(st: dict) -> list[str]:
    """Remove done/dropped tasks and done/waived aligned asks. Returns their names."""
    names: list[str] = []
    s = st["summary"]
    keep = []
    for t in s["tasks"]:
        (names.append(t["task"]) if t["status"] in FINISHED else keep.append(t))
    s["tasks"] = keep
    for ask in st["asks"]:
        if ask["status"] in ("done", "waived") and ask.get("aligned", True):
            ask["status"] = "archived"
            names.append(f'{ask["id"]} "{oneline(ask["text"], 40)}"')
    live = {a["id"] for a in st["asks"] if a["status"] != "archived"}
    s["alignment"] = [r for r in s["alignment"] if r["ask_id"] in live]
    st["needs"] = [n for n in st["needs"] if n["ask_id"] in live]
    done: dict[str, str] = {}
    for n in [*st["done_since"], *names]:
        done.setdefault(_key(n), n)
    st["done_since"] = list(done.values())
    return names
