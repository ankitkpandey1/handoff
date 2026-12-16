# Security policy

## Reporting a vulnerability

Please report security problems privately through GitHub: open the repository's **Security** tab and choose **Report a vulnerability** (private vulnerability reporting). Do not open a public issue or pull request for a vulnerability.

Include what you did, what you expected, what happened, the plugin version (`.claude-plugin/plugin.json`) and your Claude Code version (`claude --version`). Use made-up data in examples: handoff records can contain whatever a user typed to Claude.

You should get a reply within 7 days. This is a one-person project, so fixes are made on a best-effort basis; a confirmed issue is fixed in a new release and credited in `CHANGELOG.md` unless you ask not to be.

## Supported versions

Only the latest release receives fixes.

## Scope

In scope: the hooks, the CLI and the skill in this repository. Examples: a way for transcript text to make the end-of-session worker run commands or write outside `HANDOFF_ROOT`, a path traversal through a session id, or a store file written with unsafe permissions.

Out of scope: vulnerabilities in Claude Code itself (report those to Anthropic), and records that contain secrets because the user typed them into a session. The store is plain local files; see "Privacy and safety" in the [README](README.md).
