# Changelog

## 0.3.2

- SessionStart clears a "Done since last session" entry only when it was shown whole (exact match, not a substring).
- A PostCompact retry repairs the INDEX too: the dedupe key is stored after the last write. A retry never
  re-applies an older summary over a newer one.
- The end worker aborts a round when a write landed between its transcript capture and its revision read.
- SessionEnd under lock contention leaves an `end-rerun` request instead of dropping the end of the session.
- File names from git and from edits are cleaned before they are rendered, so a newline cannot inject Markdown.

## 0.3.1

- Edge-case fixes from a third review: a clipped "Done since" line keeps unshown entries; `~~~` fences and escaped pipes are neutralised; git status is read with `-z`; an identical PostCompact retry repairs a half-done write; the end worker advances only past rows it read; task keys keep `+ # . -`; marker PID updates run under the project lock.

## 0.3.0

- The store layout changed: records written by 0.2.x are ignored and there is no migration. Delete the old
  store directory if you want the space back.
- Tasks have stable ids (`T-1`, `T-2`, ...). The compaction steering and the worker prompt list the current
  tasks by id and update them by id; a reworded task no longer stays open next to its finished copy.
  Legacy keys are normalised (leading `1.` or `T3:` stripped), and "Done since last session" is deduplicated.
- Every briefing (compact, resume, startup) ends with the check-against-open-asks line.
- Unfinished tasks are never dropped by the task cap. Decisions are deduplicated on their whole normalised text.
- The session JSON is saved before the Markdown is swapped, archives are never overwritten and history names
  carry the full session id, so a retried write cannot destroy a recovery copy.
- SessionStart clears "Done since last session" only for the revision it showed, and only the entries it showed.
- Tilde fences are neutralised like backtick fences; escaped pipes stay inside decision and deadline cells.
- Git status is read with `-z`, so file names containing ` -> ` are kept whole.
- A PostCompact retry repairs a half-written record: the dedupe key is stored after every file is written.
- The end worker advances the cursor only to the transcript it read, so rows added during the model call are rerun.
- Task names keep `+ # . -` in their key (`Test C++` is not `Test C`); the end-pending marker is updated under the lock.
- A `waived` ask or `dropped` task without evidence is kept as unverified, like `done`.
- Rendered records neutralise code fences and table pipes.
- SessionEnd only checks that the transcript size or mtime changed; the worker decides whether there is new
  content before it calls the model. The 1 MiB activity window is gone.
- The end-of-session marker is claimed atomically with its content (`os.link`) and updated by atomic replace.
- Only renames and copies are split on ` -> ` in the dirty-file list. Deadline candidates scan the whole ask.
- The store is created with mode 0700 and 0600.
- Denied or failed writes are not listed as edited files; dead code removed.
- Open-source readiness: rewritten README (why, quickstart, example briefing, hook diagram, record format,
  configuration, cost, privacy, troubleshooting, FAQ), `docs/design.md` brought in line with the code,
  `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, issue and pull request templates, and plugin
  keywords and homepage.
- Documented: the per-session JSON state (`sessions/<sid>.json`) is the source of truth, and the markdown
  record and the briefing are rendered from it. The project directory is `<project>-<hash>`.
- Deadlines are shown as written. The "due in Xh" / "overdue" countdown described under 0.2.0 is removed.

## 0.2.0

- SessionEnd hook (also fires on /clear): spawns a detached worker that asks a small model
  (`HANDOFF_END_MODEL`, default `haiku`, `off` disables) for a strict-JSON update of statuses, decisions and
  alignment. The JSON is rendered into the same sections the compaction path parses and written by the same
  writer. Finished tasks and asks are evicted from the active record (the previous record is copied to
  history; evicted asks get status `archived`) and listed once as "Done since last session".
- Briefing order at start: status line, "Needs you" (deviations that need the user), open asks, open tasks,
  decisions, deadlines with "due in Xh", next action, drift since the recorded HEAD (commit count and up to
  10 changed files), marker lines for a running or failed end-of-session update.
- Leaner injections: open asks verbatim, finished asks as ids, empty sections omitted.
- The project key now comes from walking up to `.git` (no git subprocess), so SessionEnd needs no git call.

## 0.1.0

- PreCompact hook: writes a handoff record (facts, ask ledger, deadline candidates) and steers the
  compaction summary to carry decisions, a task matrix, deadlines, an alignment check and a next action.
- PostCompact hook: parses those sections, validates ask ids, marks asks without a row `unverified`;
  idempotent per `prompt_id`.
- SessionStart hook: injects the record inline after compaction, on resume, and (labelled) the latest
  record at startup, clear and fork; capped at 9,000 characters.
- Store with history, an index that rolls over at 200 lines, retention (90 days / 200 files), atomic writes
  and a lock with a deadline.
- `python3 -m handoff show|list|prune|path|write`, and the `/handoff` skill.
