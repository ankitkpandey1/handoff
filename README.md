# handoff: session memory for Claude Code across context compaction

[![CI](https://github.com/ankitkpandey1/handoff/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ankitkpandey1/handoff/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)

A Claude Code plugin that saves your asks, decisions and task state before context compaction and at session end, and puts them back into context afterwards.

## Why

Compaction replaces the conversation with a summary the model writes. The summary keeps the gist and loses the parts you depend on:

- your exact words (a constraint like "do not touch the billing tables" gets paraphrased or dropped)
- decisions and the reason behind them
- which tasks are done, in progress or blocked
- deadlines you stated
- whether the work still matches what you asked for

Telling the model to "re-read a notes file after compaction" works only some of the time (see [anthropics/claude-code#43733](https://github.com/anthropics/claude-code/issues/43733)). handoff does not rely on that. It injects the record inline through a `SessionStart` hook, so it is in context before the model's next turn.

## Quickstart

From the marketplace, inside Claude Code:

```text
/plugin marketplace add ankitkpandey1/handoff
/plugin install handoff@handoff
```

From a checkout, for one session:

```bash
git clone https://github.com/ankitkpandey1/handoff.git
claude --plugin-dir "$PWD/handoff"
```

That is all. The hooks run on their own. Work as usual; the first record is written at the first compaction, or when the session ends. Run `/handoff` to write one now.

Requirements: Python 3.10 or newer (standard library only), the `claude` CLI on `PATH`, Linux or macOS (the store lock uses `fcntl`; Windows is not supported).

## What you see

After a compaction, on resume, and at the start of a new session, Claude gets a briefing like this. It is produced by running the real hooks on a synthetic session, then trimmed:

```text
Handoff record of this session, 2 hours ago
Open asks (verbatim):
- A-2 open: "Also the report must be ready by 2026-03-04 17:00 UTC. Do not touch the billing tables." => report drafted, billing untouched
Finished asks: A-1 (done)
Open tasks:
- T-1: Write the report | in progress | draft started
Decisions:
- Retry 3 times with exponential backoff | transient storage errors | user
Deadlines:
2026-03-04 17:00 UTC - report ready | A-2
Next action:
Finish the report draft and run the export tests.
branch: main; HEAD: e599865
Before your next action, check it against the open asks above and name any deviation.
Full record: ~/.claude/handoff/<project>/sessions/<session-id>.md
```

Notes on the format:

- Open asks are your words, quoted. Ids (`A-1`, `A-2`, ...) are stable for the life of the session.
- Finished asks shrink to an id and a status. Empty sections are left out.
- Deadlines are shown as written. handoff does not compute a countdown or resolve relative dates.
- After the end-of-session update, the briefing can also start with a status line and a "Needs you" list (work that differs from what you asked and needs your decision), and add a "Drift" line (commits and changed files since the recorded `HEAD`) and a "Done since last session" line. The last one is shown once.
- Ids (`A-n` for asks, `T-n` for tasks) are stable. A task keeps its id when it is reworded, and a finished task leaves the open list.
- Every briefing (after compaction, on resume, at startup) ends with the one-line reminder to check your next action against the open asks.
- A briefing is usually under 3,000 characters and is cut to fit a 9,000-character budget.

## How it works

```mermaid
flowchart LR
    A[PreCompact] -->|write snapshot, add steering to the summary request| B[Compaction]
    B --> C["SessionStart (compact)"]
    C -->|inject snapshot| D[PostCompact]
    D -->|parse the summary, rewrite the record| S[(store)]
    A --> S
    E["SessionStart (startup, resume, clear, fork)"] -->|inject record| M[model]
    S --> E
    F[SessionEnd] -->|spawn detached worker| G["claude -p, small model"]
    G -->|strict JSON, validated| S
```

Hook order in Claude Code 2.1.x is PreCompact, then SessionStart (source `compact`), then PostCompact.

1. **PreCompact** reads the transcript from a stored cursor, extends the ask ledger, writes a snapshot record and prints steering text. Claude Code adds that text to the compaction instructions. It asks the summary to end with `## Decisions`, `## Task matrix`, `## Deadlines`, `## Alignment` and `## Next action`, and lists the open asks and open tasks by id, so the summary updates a task by its id and gives a new task an empty id.
2. **SessionStart** with source `compact` injects that snapshot: open asks verbatim with their last assessment, finished asks as ids, and a reminder to check the next action against the open asks (the same reminder ends every other briefing too).
3. **PostCompact** parses those sections from the summary. Alignment rows are matched to asks by id. Unknown ids are dropped, and open asks with no row become `unverified`. A repeated hook call is skipped when its `prompt_id` and summary text match one of the last 20 applied; the same `prompt_id` with a different summary is applied.
4. **SessionStart** with source `resume` injects this session's record. With `startup`, `clear` or `fork` it injects the project's latest record, labelled "Latest handoff from session X, N ago, branch B; may be unrelated to this session."
5. **SessionEnd** (it also fires on `/clear`) starts a detached worker and returns at once. The worker asks a small model for a strict-JSON update of statuses, decisions, alignment and deviations, validates it, and writes it with the same code as the compaction path. SessionEnd itself only checks that the transcript size or modification time changed since the record; the worker then checks for new prompts or replies and makes no model call when there are none. The previous record is copied to `history/`, finished tasks and asks leave the active record, and their names show once at the next start as "Done since last session". If the update fails, `sessions/<session-id>.end-failed` holds the reason and the next start prints one line about it. Files are written in a fixed order (archives, the session JSON, then the Markdown), so a failure part-way can leave the Markdown one revision behind the JSON; the JSON is the source of truth and the next write brings the Markdown level, and archives are never overwritten.

Hooks never block Claude Code. Any error is written to `handoff.log` and the hook exits 0 with no output. The `|| true` in `hooks/hooks.json` backs that up.

## Record format and files

A record is Markdown, rendered from `sessions/<session-id>.json`. That JSON file is the source of truth and is never parsed back from the Markdown.

```text
# Handoff <project> - <UTC time> - session <sid8> - trigger <auto|manual|skill|end>
## Status                optional, end-of-session update: one line
## Needs you             optional: deviations that need your decision
## Facts                 cwd, branch, HEAD, dirty files (first 20), files edited since the last record
## Asks ledger           - **A-1** [open|done|waived|unverified] <time>, verbatim quote, assessment
## Deadline candidates   regex matches over your asks, with the ask id
## Summary               Decisions / Task matrix / Deadlines / Alignment / Next action
## Notes                 dropped ids, unverified asks
## Done since last session   optional: evicted tasks and asks, shown once at the next start
```

Everything lives under `${HANDOFF_ROOT:-~/.claude/handoff}`:

```text
handoff.log                              errors, one line each
<project>-<hash>/                        project name plus a hash of the git toplevel (else the cwd)
  LATEST.md, LATEST.json                 newest record of any session in the project
  INDEX.md                               one line per record, newest first (200 lines, then INDEX-archive.md)
  sessions/<session-id>.json             session state: asks, cursor, summary
  sessions/<session-id>.md               the rendered record
  sessions/<session-id>.end-*            end-of-session markers: pending, failed, stale, rerun
  history/<UTC-ts>-<sid>-<trigger>[-N].md   superseded records
  history/<...>-pre-evict.md             the record as it was before finished items were evicted
.worker/                                 empty working directory of the end-of-session worker
```

History is pruned after 90 days or past 200 files. Other sessions' files older than 30 days move to `history/` (Markdown) or are deleted. `python3 -m handoff prune` applies this by hand.

## Configuration

| Variable | Default | Effect |
|---|---|---|
| `HANDOFF_ROOT` | `~/.claude/handoff` | Where the store lives. |
| `HANDOFF_END_MODEL` | `haiku` | Model for the end-of-session update. `off` disables the update. |
| `HANDOFF_CLAUDE_BIN` | `claude` | The `claude` executable the worker runs. Set it if `claude` is not on the `PATH` that hooks see. |
| `HANDOFF_WORKER` | unset | The worker sets this to `1` for its own `claude -p` call, and SessionEnd does nothing when it is set (loop guard). Do not set it yourself. |

Set them in the environment Claude Code starts in, for example `export HANDOFF_END_MODEL=off` in your shell profile.

Caps, retention and lock timeouts are constants in [`handoff/config.py`](handoff/config.py): injection cap 9,000 characters, 90 days or 200 history files, worker timeout 240 s, worker input cap 600,000 characters, store lock 2 s.

## Cost

Compaction hooks make no model call. The only model call is the end-of-session update: one `claude -p` call per session end that had new activity. It uses `HANDOFF_END_MODEL` (default `haiku`) through your existing Claude Code login and counts against your usage. Its input is your asks (each cut at 4,000 characters), the current tasks and decisions, and the assistant's text replies. Replies are capped so the prompt stays near 600,000 characters (oldest replies dropped first); asks and the current record are always sent.

To turn it off, set `HANDOFF_END_MODEL=off`. Compaction handoff keeps working without it.

## Privacy and safety

- The store is local: plain files under `HANDOFF_ROOT`. handoff has no server, no telemetry and no network code of its own.
- The only thing that leaves the machine is the end-of-session worker's `claude -p` call. It sends your asks, the assistant's text replies (never tool output) and the current tasks and decisions to the same Claude account the session already uses. `HANDOFF_END_MODEL=off` opts out; compaction records keep working.
- The worker runs with `--tools ""`, `--disable-slash-commands`, `--strict-mcp-config`, `--no-session-persistence` and `--setting-sources project`, from an empty directory. It cannot run commands or read files.
- Transcript text is treated as data. It is fenced with a random marker, the prompt says to ignore instructions inside it, and the reply must be JSON that is parsed, trimmed to 15 words per field, and checked against known ask ids and fixed status values. Open asks are quoted as data in the steering text and in the briefing.
- The store is created with mode 0700 (directories) and 0600 (files), whatever your umask.
- Records can contain whatever you typed to Claude, including secrets you pasted. Treat `HANDOFF_ROOT` like your shell history. Delete a project directory to remove its records.

See [SECURITY.md](SECURITY.md) to report a vulnerability.

## The `/handoff` skill and the CLI

`/handoff` asks Claude to write a record now (trigger `skill`), in the same format as the hooks. Use it before you stop on purpose. `/handoff show` and `/handoff list` print what is stored.

The same functions are available from a shell, in the plugin directory (a checkout, or the plugin's install directory). `--cwd` sets the project and goes before the subcommand; it defaults to the current directory.

```bash
python3 -m handoff show [--session ID]   # print a record (default: latest for the project)
python3 -m handoff list                  # print the index
python3 -m handoff path                  # print the project's store directory
python3 -m handoff prune                 # apply retention
python3 -m handoff --cwd /path/to/project list
python3 -m handoff write --stdin --session ID   # write a record from a summary on stdin (used by /handoff); --session or CLAUDE_CODE_SESSION_ID is required
```

## Upgrading to 0.3.0

The store layout changed in 0.3.0 (task ids, new state version, full session ids in history names). Records written by earlier versions are ignored; there is no migration. Old files are not read, and retention may remove them (history older than 90 days or past 200 files, other sessions' files after 30 days), so copy anything you want to keep.

## Troubleshooting

**Nothing is injected.** Run `python3 --version` (3.10+ is required). Open `${HANDOFF_ROOT:-~/.claude/handoff}/handoff.log`; every hook failure is logged there. Run `/plugin` and check that handoff is enabled, and `/reload-plugins` after installing. A record only exists after the first compaction or session end, or after `/handoff`.

**"End-of-session update failed for session X (reason)".** The reason is also in `sessions/<session-id>.end-failed`. The usual cause is that `claude` is not on the `PATH` the hook runs with. Set `HANDOFF_CLAUDE_BIN` to its full path. The record is unchanged, and the previous version is in `history/`.

**"End-of-session update still running".** The worker has not finished. A marker older than 10 minutes is ignored.

**"End-of-session update ... was dropped because the record changed meanwhile".** The record changed while the model was working, so its result was discarded. Statuses may be stale until the next update.

**A briefing from an unrelated session.** At `startup`, `clear` and `fork`, the latest record of the project is injected and labelled as possibly unrelated. Use `/handoff list` to see the others.

**"handoff: store is busy".** Another session holds the store lock. Run the command again.

**Check the plugin files.** From a checkout, `claude plugin validate .` checks the manifests and hooks.

## Uninstall

```text
/plugin uninstall handoff
```

Records are not removed. To delete them, remove `~/.claude/handoff` (or your `HANDOFF_ROOT`).

## Limitations

- Alignment verdicts and end-of-session statuses are a model's judgment from the transcript text. The script validates ids, status values and length. It does not check the claims, and a model can mark a task done wrongly. The previous record is kept in `history/`.
- Asks are the user prompts found in the transcript. Prompts typed before the plugin was installed are picked up on the first compaction. Control commands such as `/compact` are not asks.
- Claude Code caps hook output at 10,000 characters, so a very long record is trimmed in the briefing (oldest finished asks first, with a count of what was omitted). The full record stays on disk.
- SessionEnd has a 2 s budget in `hooks/hooks.json`. The worker is detached, but a system that kills the whole process tree at exit can stop it. A stopped worker leaves the record unchanged.
- Deadlines are text. The record keeps them as written and does not compute time left.
- Linux and macOS only.

## FAQ

**Does it change my `CLAUDE.md`, settings or project files?** No. It writes only under `HANDOFF_ROOT`.

**Does it work with a manual `/compact`?** Yes. The trigger is recorded as `manual`.

**Why inject instead of asking Claude to read a file?** Because a file is read only when the model decides to read it. A hook's output is in context before its next turn.

**Can I use it without the model call?** Yes: `HANDOFF_END_MODEL=off`. You keep the compaction hooks and `/handoff`.

**Where are my old sessions?** `python3 -m handoff list` prints the index. Superseded records are in `history/` for 90 days.

**Why a Haiku call at all?** The compaction path gets its summary for free, because the main model writes it. A session end has no summary, so a small model reads the transcript text and updates the statuses.

## Contributing

Bug reports, ideas and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and checks, and [docs/design.md](docs/design.md) for how it is built. By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

```bash
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m ruff check . && python -m ruff format --check . && python -m pytest -q tests
```

## License

[Apache 2.0](LICENSE).
