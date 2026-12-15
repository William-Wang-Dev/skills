# claude-delegate

A skill that lets Google Antigravity (`agy`) or any other agent run the external Claude Code CLI (`claude -p`) safely and auditably for read-only consultations (`ask`) or scoped edits in one git work tree (`task`).

## Why
- Gives `agy` (or other agents) a structured way to get a second opinion, review, or web-backed research from Claude without shell/Bash access or permission bypasses.
- Lets a caller delegate scoped file edits in an existing git folder while keeping commits in the caller's hands and auditing every call.

## Requirements
- Python 3.8+ (stdlib only)
- `claude` CLI on `PATH` (or set `CLAUDE_BIN`), already logged in, with network access (will not work inside network-isolated sandboxes such as an `agy-delegate` job)
- `git` (for `task`)

## Install
```sh
# For Google Antigravity (agy)
ln -s "$PWD/claude-delegate" ~/.gemini/config/skills/claude-delegate

# For Claude Code
ln -s "$PWD/claude-delegate" ~/.claude/skills/claude-delegate
```

## Quick examples
```sh
S=~/.gemini/config/skills/claude-delegate/scripts/claude_job.py

# Read-only opinion / review / web research
python3 "$S" ask --prompt "Review this architecture" --context-dir ./src --json

# Scoped edits: in place (no commits) or --worktree --job X (own branch, each round committed)
python3 "$S" task --workdir ./my-repo --prompt-file /tmp/task.md --json
```

## Environment variables
- `CLAUDE_BIN`: path to `claude` binary (default: `claude` on `PATH`)
- `CLAUDE_DELEGATE_LOG`: JSONL audit log path (default: `~/.local/state/claude-delegate/calls.jsonl`)
- `DELEGATION_DEPTH`: loop-guard depth counter (refuses at `>= 1`: a hired helper may not delegate)

## Tests
```sh
python3 -m unittest discover -s claude-delegate/tests -v   # uses tests/fake_claude.py, no network or quota
```
