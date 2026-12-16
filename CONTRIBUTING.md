# Contributing

Bug reports, ideas and pull requests are welcome. For anything larger than a small fix, open an issue first so we can agree on the approach.

## Setup

You need Python 3.10 or newer and `git`. The plugin itself uses only the standard library; the development tools are pinned in `requirements-dev.txt`.

```bash
git clone https://github.com/ankitkpandey1/handoff.git
cd handoff
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
```

## Checks

CI runs these on Python 3.10 and 3.13. Run them before you push:

```bash
python -m ruff check .
python -m ruff format --check .
python -m pytest -q tests
```

The tests run the real hooks as subprocesses against synthetic transcripts and a temporary git repository. They never call a model. Please keep it that way: a new behaviour gets a test that fails without the change.

To try the plugin in Claude Code while you work, start it from your checkout:

```bash
claude --plugin-dir "$PWD"
```

For manifest or hook changes, also run `claude plugin validate .`.

## Pull requests

- Branch from `main`. Keep one change per pull request.
- Standard library only in `handoff/`. No new runtime dependency.
- Hooks must never block Claude Code: any error is logged and the hook exits 0.
- Tunables go in `handoff/config.py`, not inline.
- If a change alters what users see or the files on disk, update `README.md`, `docs/design.md` and `CHANGELOG.md` in the same pull request.
- Use made-up data in tests, docs and issues. Never paste a real transcript or record.

## Reporting bugs

Use the bug template. Include the hook or command, the contents of `handoff.log` (look for secrets first), your Claude Code and Python versions, and your OS. Report security problems as described in [SECURITY.md](SECURITY.md), not in public issues.

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md). Contributions are licensed under [Apache 2.0](LICENSE).
