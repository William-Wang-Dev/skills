# codex-delegate

Hire OpenAI Codex CLI (`codex exec`, default `gpt-6.3-astra`) as a helper from Claude Code, agy, or any agent that reads `SKILL.md`: a read-only `ask` (opinion, review, web research) or a scoped `task` edit in a git work tree that never commits.

- Requirements: Python 3.8+, git, a logged-in `codex` CLI.
- Safety: one-hop rule via `DELEGATION_DEPTH` (a hired helper can't hire), sandboxed (`read-only` / `workspace-write`), audited, timeout kills the process group.
- Tests: `python3 -m unittest discover -s codex-delegate/tests` (offline, fake codex) and `bash codex-delegate/tests/acceptance.sh` (live).

See [SKILL.md](SKILL.md) for usage, exit codes and the acceptance standard.
