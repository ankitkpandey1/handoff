# handoff - design (as built, 0.3.0)

A Claude Code plugin (hooks + skill) that writes a handoff record before every context compaction, puts it
back into context after compaction, on resume and at session start, and keeps history: newest record in
full, older ones as one index line each.

## Problem

Compaction replaces the conversation with a model-written summary. What leaks: the user's exact words,
decisions and their reasons, task states, deadlines, and whether the work still matches the asks. "Read
SESSION.md after compaction" is followed only sometimes (anthropics/claude-code#43733), so the content is
injected inline.

## Platform facts (verified on Claude Code 2.1.348 with a real pilot run)

- PreCompact input: `custom_instructions, cwd, hook_event_name, prompt_id, session_id, transcript_path,
  trigger (manual|auto)`. Its stdout is added to the compaction-summary instructions (cap 10,000 chars).
- PostCompact input adds `compact_summary` (starts `<summary>`).
- Order: PreCompact -> SessionStart(source=compact) -> PostCompact. The compact injection therefore comes
  from what PreCompact wrote; PostCompact only enriches the record for later reads.
- SessionStart: `source` startup|resume|clear|compact|fork; stdout reaches the model; over 10,000 chars it is
  replaced by a file path.
- Resume keeps the session id. Real prompts are `type=user` rows with string or text-block content, excluding
  `isMeta`, `isCompactSummary`, `isSidechain`, `tool_result` blocks and wrappers starting `<command-`,
  `<local-command-`, `<system-reminder>`, `Caveat:`.

## Store

```
${HANDOFF_ROOT:-~/.claude/handoff}/
  handoff.log
  .worker/                     empty working directory of the end-of-session worker
  <project>-<hash>/            project name + sha1 of the git toplevel (else cwd), first 10 hex chars
    LATEST.md, LATEST.json     newest record of any session (rendered record, state)
    sessions/<sid>.json        session state: the single source of truth (asks, cursor, summary)
    sessions/<sid>.md          the rendered record
    sessions/<sid>.end-*       worker markers: pending, failed, stale, rerun
    history/<UTC-ts>-<sid>-<trigger>[-N].md superseded records (90 days / 200 files)
    INDEX.md, INDEX-archive.md one line per record, newest first, 200 lines
    .lock
```

Writes are atomic (tmp + `os.replace`). Writers take an `fcntl` lock with a 2 s deadline; on timeout the hook
logs and skips. All tunables are constants in `handoff/config.py`.

## Ask ledger

Each real user prompt gets a stable id (A-1, A-2...) with verbatim text, timestamp, status
(open|done|waived|unverified) and last assessment. The transcript is read from a stored cursor (last row
uuid); the cursor advances only after the record is written. Open asks carry forward across compactions until
assessed done or waived. The ledger lives in `sessions/<sid>.json`. Deadline candidates are regexes over the asks (dates, times, "by <day>",
"deadline", "EOD", "in N hours"), one line per ask id, labelled candidates.

## Record

`sessions/<sid>.json` is the source of truth. The Markdown record (`##` sections: Facts, Asks ledger,
Deadline candidates, Summary (`pending`, or `###` Decisions / Task matrix / Deadlines / Alignment / Next
action), Notes) and the injection are rendered from it and never parsed back. One merge path
(`handoff/merge.py`, `events.write_record`) serves every writer. The file on disk is complete; only the
rendered injection is budgeted (`handoff/view.py`).

## Hooks

- PreCompact: rotates the previous session record to history, writes the snapshot (Summary `pending`),
  updates LATEST and INDEX, and prints only the steering text (about 700 chars plus the open asks, each
  cut at 300).
- PostCompact: idempotent per `prompt_id`. Parses the five sections; Alignment rows with unknown ids are
  dropped and noted; open asks without a row become `unverified`; rewrites the session record, LATEST (only
  if it is this session's) and the INDEX line.
- SessionStart: compact -> this session's snapshot plus "check your next action against the open asks";
  resume -> this session's record; startup/clear/fork -> LATEST, labelled "may be unrelated". The
  injection is lean: open asks verbatim, finished asks as ids, empty sections omitted. Capped at 9,000
  chars: oldest finished asks go first, then long ask texts and summary text; open asks are dropped only as a
  last resort. Omission counts and the file path are printed.
- Every hook exits 0 with no stdout on any error; errors go to `handoff.log`.

## Phase 2 (0.2.0): lifecycle and end-of-session update

start (inject active tasks, decisions, status) -> work -> session end (update statuses and decisions, flag
deviations, evict finished items, keep a history copy).

- SessionEnd hook (timeout 2 s; also fires on /clear). Does nothing when `HANDOFF_WORKER=1` (the worker is
  itself a Claude session) or `HANDOFF_END_MODEL=off`, or when the transcript tail has no real prompt or
  assistant text after the record's cursor. Otherwise it writes `sessions/<sid>.end-pending` (started_at,
  pid), spawns `python3 -m handoff endworker` detached (`start_new_session`) and exits. No git call, no
  transcript parse beyond a 256 KB tail. The project key walks up to `.git` instead of calling git.
- endworker: builds a prompt from all asks (verbatim, with ids), assistant text replies (no tool_use or
  tool_result; oldest dropped first past 600,000 chars, with the omission count stated) and the current
  record's task matrix and decisions (not its alignment table: in the e2e run the small model copied a stale wrong
  verdict from it instead of re-judging). Runs `claude -p --model $HANDOFF_END_MODEL --output-format
  json --setting-sources project --no-session-persistence --tools "" --disable-slash-commands
  --strict-mcp-config` with `HANDOFF_WORKER=1`, cwd an empty `$HANDOFF_ROOT/.worker`, 240 s timeout.
- The model returns strict JSON (status_line, tasks, decisions, alignment, deviations_needing_user,
  deadlines, next_action); each field is trimmed to 15 words (status_line 20), enums are normalised, unknown
  ask ids are dropped and noted. `endjob.validate` turns it into the same update the compaction path builds from summary text, and
  `events.write_record(..., evict=True)` writes it: one record model, two writers.
- Eviction: done/dropped task rows leave the Task matrix, done/waived asks become `archived` in the session state
  and leave the ledger and Alignment table; their names go to the "Done since last session" section, which
  the next SessionStart prints once and clears (also from LATEST). The prior record is rotated to history.
- Failure: the marker becomes `sessions/<sid>.end-failed` (reason) and the record stays as it was.
- SessionStart extras: Status, Needs you, open tasks only, deadlines as written (no countdown is
  computed), drift from the stored HEAD (2 s git budget), marker lines (pending under 10 min,
  failed). No UserPromptSubmit hook: asks come from the transcript, which Claude Code appends per message.

## Limits

- Deadlines whose source ask was archived stay in the record until the model drops them.
- Git facts are collected inside the 2 s lock; a slow `git status` can make a parallel session skip.
- Alignment verdicts and end-of-session statuses are a model's judgment, validated for ids, enums and
  length only.
