---
name: handoff
description: Write a handoff record now, or show past ones. The record keeps the user's asks verbatim, decisions, a task matrix, deadlines and an alignment check, and is put back into context after compaction, on resume and at session start. Use for "/handoff", "write a handoff", "save state before I stop", "show the last handoff", "what was open".
argument-hint: "[show|list]"
---

# handoff

The hooks already write a record before each compaction. This skill writes one on demand (for example
before you stop on purpose) and shows what is stored.

Run the CLI from the plugin root: `cd "${CLAUDE_SKILL_DIR}/../.." && python3 -m handoff --cwd "<project dir>" ...`.
Below, `handoff` stands for `python3 -m handoff --cwd "<project dir>"`.

## Write a record now (`/handoff`)

1. Look at the user's open asks: `handoff show --session "$CLAUDE_CODE_SESSION_ID"` lists them as A-1, A-2...
   If it says no record, you will see them in the output of step 3.
2. Write the summary below, one line per item, no prose. Check each ask against the work you actually did.
   Never mark an ask done without evidence (a file, command or test result).
3. Pipe it in: `handoff write --stdin --session "$CLAUDE_CODE_SESSION_ID" <<'EOF' ... EOF`
4. Tell the user the path it printed. One line.

Summary format (exact headings):

```
## Decisions
- what | why | who decided (user or you)
## Task matrix
| task | status (done, in progress, blocked, not started, dropped) | evidence |
|---|---|---|
## Deadlines
- text | source ask id
## Alignment
| ask id | status (done, in progress, not started, waived) | evidence | aligned (yes/no) | deviation (- if none) |
|---|---|---|---|---|
## Next action
one line
```

One Alignment row per open ask, using its id exactly. Unknown ids are dropped and asks without a row
become `unverified`; the script validates, it does not judge.

## Show

- `/handoff show`: `handoff show` (latest for the project) or `handoff show --session ID`.
- `/handoff list`: `handoff list` prints the index, newest first.
- `handoff path` prints the store directory; `handoff prune` applies retention.

If `CLAUDE_CODE_SESSION_ID` is empty, ask the user for the session id or run `handoff list` and pick the
newest line for this project.
