## What and why

<!-- One or two sentences. Link the issue if there is one. -->

## Checks

- [ ] `python -m ruff check .` and `python -m ruff format --check .` pass
- [ ] `python -m pytest -q tests` passes, with a test that fails without this change
- [ ] Standard library only; hooks still exit 0 on any error
- [ ] README, `docs/design.md` and `CHANGELOG.md` updated if behavior or files on disk changed
- [ ] No real transcripts, records, paths or secrets in tests, docs or this description
