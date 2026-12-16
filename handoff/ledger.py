"""Ask ledger helpers (asks live in the session state) and deadline parsing."""

from __future__ import annotations

import re

from .util import oneline

UNRESOLVED = ("open", "unverified")
VISIBLE = ("open", "done", "waived", "unverified")


def add_asks(st: dict, found: list[dict], fallback_ts: str) -> None:
    known = {a.get("uuid") for a in st["asks"] if a.get("uuid")}
    for item in found:
        if item["uuid"] and item["uuid"] in known:
            continue
        st["asks"].append(
            {
                "id": f"A-{st['next']}",
                "uuid": item["uuid"],
                "ts": item["ts"] or fallback_ts,
                "text": item["text"],
                "status": "open",
                "assessment": "",
            }
        )
        st["next"] += 1


def unresolved(st: dict) -> list[dict]:
    return [a for a in st["asks"] if a["status"] in UNRESOLVED]


def visible(st: dict) -> list[dict]:
    return [a for a in st["asks"] if a["status"] in VISIBLE]


# ---------- deadline candidates (regex over asks) ----------

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_DAY = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?"
DEADLINE_PATTERNS = [
    r"\bdeadline\b",
    r"\bdue\b",
    r"\beod\b",
    r"\bend of (?:the )?(?:day|week|month)\b",
    r"\b\d{4}-\d{2}-\d{2}\b",
    r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b",
    rf"\b{_MONTH}\.? \d{{1,2}}(?:st|nd|rd|th)?\b",
    rf"\b\d{{1,2}}(?:st|nd|rd|th)? {_MONTH}\b",
    r"\b\d{1,2}:\d{2}\s*(?:am|pm)?\b",
    r"\b\d{1,2}\s*(?:am|pm)\b",
    rf"\b(?:by|before|until|till|on)\s+(?:next\s+)?(?:{_DAY}|tomorrow|tonight|noon|midnight|today)\b",
    r"\bin\s+\d+\s*(?:min(?:ute)?s?|hours?|hrs?|days?|weeks?)\b",
]
_DEADLINE_RE = re.compile("|".join(f"(?:{p})" for p in DEADLINE_PATTERNS), re.I)


_SENTENCE_END = re.compile(r"[.!?]+(?=\s|$)|\n")


def _sentence(text: str, hit: re.Match) -> str:
    """The sentence holding `hit`, on one line, cut on a word boundary at 160 chars."""
    ends = list(_SENTENCE_END.finditer(text))
    start = max((e.end() for e in ends if e.end() <= hit.start()), default=0)
    stop = next((e.end() for e in ends if e.start() >= hit.end()), len(text))
    lo = max(start, hit.start() - 60)  # a very long sentence: start near the match
    out = " ".join(text[lo:stop].split())
    if lo > start:
        out = out.split(" ", 1)[-1]  # drop the word the cut landed in
    return out if len(out) <= 160 else out[:159].rsplit(" ", 1)[0] + "…"


def deadline_candidates(asks: list[dict]) -> list[str]:
    """One line per ask: the sentence holding its first deadline-like phrase."""
    out = []
    for ask in asks:
        text = ask["text"]
        if hit := _DEADLINE_RE.search(text):
            out.append(f'{ask["id"]}: "{_sentence(text, hit)}"')
    return out


# ---------- normalisation shared by the compaction and worker paths ----------

TASK_STATUSES = ("done", "in progress", "blocked", "not started", "dropped")
ASK_STATUSES = ("done", "in progress", "not started", "waived")
_ALIASES = {
    "complete": "done", "completed": "done", "finished": "done", "in-progress": "in progress",
    "in_progress": "in progress", "wip": "in progress", "todo": "not started",
    "not-started": "not started", "n/a": "waived",
}  # fmt: skip


def enum(value: object, allowed: tuple[str, ...], default: str) -> str:
    """Exact match after trimming markup, case and a trailing period. 'undone' is not 'done'."""
    v = re.sub(r"[*_`]", "", str(value or "")).strip().strip(".").lower()
    v = _ALIASES.get(v, v)
    return v if v in allowed else default


def has_evidence(text: object) -> bool:
    return str(text or "").strip().strip("-").strip() != ""


def apply_alignment(st: dict, rows: list[dict], judged: set[str] | None = None):
    """Apply alignment rows to the asks. Returns (unknown ids, ids with no row).

    A row may close an ask (done/waived) only with evidence; without it the ask becomes
    'unverified'. A misaligned ask keeps its status but is flagged so eviction never archives it.
    """
    by_id = {a["id"]: a for a in st["asks"]}
    seen: set[str] = set()
    unknown: list[str] = []
    for row in rows:
        ask = by_id.get(row["ask_id"])
        if ask is None:
            unknown.append(row["ask_id"])
            continue
        seen.add(ask["id"])
        if ask["status"] == "archived":
            continue
        status = enum(row.get("status"), ASK_STATUSES, "in progress")
        if status in ("done", "waived") and not has_evidence(row.get("did")):
            status = "unverified"
        ask["status"] = {"in progress": "open", "not started": "open"}.get(status, status)
        ask["aligned"] = row.get("aligned") != "no"
        note = oneline(str(row.get("did", "")), 300)
        dev = str(row.get("deviation", "")).strip()
        if has_evidence(dev):
            note += f" (deviation: {oneline(dev, 150)})"
        ask["assessment"] = note if has_evidence(note) else ""
    pool = [a for a in unresolved(st) if judged is None or a["id"] in judged]
    missing = [a["id"] for a in pool if a["id"] not in seen]
    return unknown, missing
