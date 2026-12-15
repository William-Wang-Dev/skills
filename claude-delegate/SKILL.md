---
name: claude-delegate
description: Run external Claude Code CLI (`claude -p`) safely as a helper from `agy` or another agent. Use when you want Claude's second opinion, code/design review, web-backed research (`ask`, read-only with WebSearch/WebFetch), or careful scoped edits inside a single git folder (`task`), while keeping all changes uncommitted for your own diff review. Not for small tasks you can do yourself or inside network-isolated sandboxes.
---

# claude-delegate

All commands go through `scripts/claude_job.py`. Below, `J` means `python3 <this skill dir>/scripts/claude_job.py`. Add `--json` for structured output.

## When to use / not use

- **Use `ask`** for a second opinion, blind review, architecture check, or research requiring `WebSearch` / `WebFetch`. Read-only; runs in a throwaway temp directory.
- **Use `task`** for careful, self-contained edits inside one existing git work tree (`--workdir`). Claude edits files; you review the diff and own any commits.
- **Do not use** for trivial lookups/edits you can do faster yourself, when you need `Bash`/test execution by the helper (Claude has no Bash tool here), or inside a sandboxed/offline job.

## `ask` (read-only opinion, review, research)

```sh
J ask --prompt "SQLite vs DuckDB for local analytics? Verdict first, max 5 bullets."
J ask --prompt-file /tmp/review.md --context-dir ./src --model opus --json
J ask --prompt "Follow-up: check edge cases." --session <session_id>
```

- Flags: `--prompt TEXT` or `--prompt-file FILE` (one required; sent on STDIN, never argv), `--model` (`sonnet` default, `opus`, `haiku`, or full model id), `--context-dir DIR` (repeatable, passed as `--add-dir`), `--web` (keep web tools enabled when `--context-dir` is set), `--session ID` (passed as `--resume ID`), `--timeout SEC` (default `600`), `--json`.
- Tools: without `--context-dir`, tools are `Read,Grep,Glob,WebSearch,WebFetch`. With `--context-dir`, web tools are dropped (`Read,Grep,Glob` only) so untrusted fetched content cannot exfiltrate private context files; pass `--web` to opt back in. Every `--context-dir` is snapshotted (path, size, mtime, SHA-256) before and after; any change exits `2` (`context_changed`).
- Write a self-contained prompt: external Claude sees nothing of your conversation.

## `task` (scoped edits in one git work tree)

```sh
J task --workdir ./repo --prompt-file /tmp/task.md --json
J task --workdir ./repo --prompt "Fix edge case in parser.py" --model sonnet --timeout 300 --json
```

- Flags: `--workdir DIR` (**required**; must be inside a git work tree, else refused with exit `3`), plus `--prompt` / `--prompt-file`, `--model`, `--session`, `--timeout`, `--json`.
- Tools are pinned to `Read,Grep,Glob,Edit,Write` with `--permission-mode acceptEdits` and `cwd` set to `--workdir`.
- **In place** (default): Claude edits your work tree directly and must not commit (if `HEAD` moves, `state` = `failed`). Good for small edits you will review as one diff.
- **Reviewer duty** in both modes: inspect `changed_files`, run `git diff` and the tests yourself before accepting.

### Worktree mode (traceable jobs)

```sh
J task --workdir ./repo --worktree --job fix-parser --prompt-file /tmp/task.md --json   # round 1
J task --workdir ./repo --worktree --job fix-parser --prompt "Now add tests." --json     # round 2, same worktree
J jobs                                            # list jobs
J cleanup --job fix-parser [--delete-branch]      # when you are done with it
```

- Runs in its own worktree (`~/.local/state/claude-delegate/worktrees/`) on branch `helper/claude/<job>`. Your folder and branch are untouched.
- Each round becomes one commit with trailers `Helper`, `Job`, `Round`, `Session`, `State`; the helper may also commit itself. The job card (`.../jobs/*.json`, mode 600) keeps each round's brief, model, session id and result.
- JSON adds `worktree`, `branch`, `base`, `round`, `commit`, `commits`, `job_card`.
- Review with `git -C <worktree> log` and `git diff <base>...helper/claude/<job>`, run the tests, then **you judge**: merge (keep commits or squash), cherry-pick, ask for another round, or drop it. Clean up when the job no longer helps you trace anything.
 Pre-existing dirty files are excluded from `changed_files`.

## Individual vs whole job (`--team`)

- Default (**individual**): Claude works alone with the pinned tools.
- `--team` (**whole job**): also gives Claude its native `Agent` tool, so it can split the work across its own subagents. Works with `ask` and `task`. Pick it by fit, not cost: use it whenever the job is broad enough to split, or you want Claude to own the whole job.
- `--team` keeps Claude's native team ability; it never lets the helper hire agy or Codex (one-hop rule).

## `--json` fields and exit codes

With `--json`, every outcome (including errors and refusals) prints one JSON object on stdout:

- Common fields: `state`, `answer`, `session_id`, `model`, `duration_s`, `cost_usd`, `depth`, `reason`
- `task` also includes: `changed_files` (paths relative to `--workdir` whose `git status --porcelain` state or content hash changed)
- Without `--json`, only the answer is printed to stdout on success; errors go to stderr.

| Exit | `state` | Meaning |
|---|---|---|
| `0` | `ok` | Non-empty answer returned (`HEAD` unchanged for `task`) |
| `1` | `failed` / `timeout` | CLI error, non-zero exit, `is_error`, empty/denied result, moved `HEAD`, or `--timeout` hit |
| `2` | `context_changed` | A `--context-dir` changed during read-only `ask` (treat as alarm) |
| `3` | `refused` | `DELEGATION_DEPTH >= 1` (a hired helper may not delegate), or `task --workdir` is not inside a git work tree |

## Safety & audit

- **No Bash / no permission bypass:** never passes `--dangerously-skip-permissions` or `bypassPermissions`.
- **Loop guard:** reads `DELEGATION_DEPTH` (default `0`). Refuses at `>= 1` (exit `3`) without calling `claude`; otherwise invokes `claude` with `DELEGATION_DEPTH=1`. One-hop rule shared with `codex-delegate` and `agy-delegate`: only a top-level agent hires another CLI; a hired helper never hires one. Its own native subagents (`--team`) are allowed.
- **Timeout:** kills `claude` and its entire process group at `--timeout` seconds.
- **Audit log:** appends one JSONL line per call (including refusals) to `$CLAUDE_DELEGATE_LOG` (default `~/.local/state/claude-delegate/calls.jsonl`) with `ts`, `mode`, `model`, `prompt_sha256`, `prompt_len`, `state`, `exit`, `session_id`, `duration_s`, `cost_usd`, `depth` (+ `workdir`, `changed_files` for `task`). Never logs prompt or answer text.

## Limits & installation

- Requires a logged-in `claude` binary on `PATH` (or `$CLAUDE_BIN`) and **network access**. It will **not** work inside an `agy-delegate` fenced/sandboxed job because that terminal has no network.
- Install for `agy`: `ln -s <repo>/claude-delegate ~/.gemini/config/skills/claude-delegate`
- Install for Claude Code: `ln -s <repo>/claude-delegate ~/.claude/skills/claude-delegate`
- Install for Codex: `ln -s <repo>/claude-delegate ~/.codex/skills/claude-delegate`
