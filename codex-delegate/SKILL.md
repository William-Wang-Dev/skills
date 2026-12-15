---
name: codex-delegate
description: Run OpenAI Codex CLI (`codex exec`, default model gpt-6.3-astra) safely as a helper from Claude Code, agy, or another agent. Use for a second opinion from the OpenAI family, code/design review, live web research (`ask`, read-only sandbox), or scoped edits in one git folder (`task`: in place, or `--worktree` on its own traced branch). Only a top-level agent may use it; a hired helper is refused. Not for small tasks you can do yourself.
---

# codex-delegate

All commands go through `scripts/codex_job.py`. Below, `J` means `python3 <this skill dir>/scripts/codex_job.py`. Add `--json` for structured output.

## When to use / not use

- **Use `ask`** for a second opinion, blind review, cabinet seat, or web research. Read-only sandbox; runs in a throwaway temp directory.
- **Use `task`** for a careful, self-contained edit in one git work tree (`--workdir`). Codex edits and may run local commands (no network); you review the diff and own any commit.
- **Do not use** for trivial work, when you are yourself a hired helper (`DELEGATION_DEPTH >= 1`; you will be refused), or for long multi-file jobs that need a gate (use `agy-delegate start` instead).

## `ask`

```sh
J ask --prompt "SQLite vs DuckDB for local analytics? Verdict first, max 5 bullets."
J ask --prompt-file /tmp/review.md --context-dir ./src --effort high --json
J ask --prompt "Follow-up: check edge cases." --session <session_id>
```

- Flags: `--prompt TEXT` or `--prompt-file FILE` (exactly one; sent on STDIN), `--model` (default `gpt-6.3-astra`), `--effort` (`low`, `medium` default, `high`, `xhigh`, `max`, `ultra`, `persistent`), `--context-dir DIR` (repeatable, `--add-dir`), `--web`, `--session ID` (`codex exec resume`), `--timeout SEC` (default 900), `--json`, `--team` (see below).
- Web: live web search is on without `--context-dir`, and off with it unless you pass `--web`. Context dirs are hashed before and after; any change exits `2`.
- Note: Codex's read-only sandbox can still *read* any file the user can read. Don't put secrets in the prompt, and keep `--web` off when private context matters.
- Prompts must be self-contained: Codex sees nothing of your conversation.

Effort guide: `low` quick checks, `medium` normal asks, `high`/`xhigh` hard reviews and cabinet seats, `max`/`ultra` the hardest questions (slow), `persistent` long autonomous work (Astra 6.3 only, use rarely).

## `task`

```sh
J task --workdir ./repo --prompt-file /tmp/task.md --effort high --json
```

- `--workdir` is required and must be inside a git work tree (else exit `3`). Sandbox `workspace-write`, cwd = workdir, no network.
- **In place** (default): Codex edits your work tree directly and must not commit (if `HEAD` moves, `state` = `failed`). Good for small edits you will review as one diff.
- **Reviewer duty** in both modes: read `changed_files`, run `git diff` and the tests yourself before accepting.

### Worktree mode (traceable jobs)

```sh
J task --workdir ./repo --worktree --job fix-parser --prompt-file /tmp/task.md --json   # round 1
J task --workdir ./repo --worktree --job fix-parser --prompt "Now add tests." --json     # round 2, same worktree
J jobs                                            # list jobs
J cleanup --job fix-parser [--delete-branch]      # when you are done with it
```

- Runs in its own worktree (`~/.local/state/codex-delegate/worktrees/`) on branch `helper/codex/<job>`. Your folder and branch are untouched.
- Each round becomes one commit with trailers `Helper`, `Job`, `Round`, `Session`, `State`; the helper may also commit itself. The job card (`.../jobs/*.json`, mode 600) keeps each round's brief, model, session id and result.
- JSON adds `worktree`, `branch`, `base`, `round`, `commit`, `commits`, `job_card`.
- Review with `git -C <worktree> log` and `git diff <base>...helper/codex/<job>`, run the tests, then **you judge**: merge (keep commits or squash), cherry-pick, ask for another round, or drop it. Clean up when the job no longer helps you trace anything.


## Two hiring styles: individual vs whole job

| Style | Flag | Codex does |
|---|---|---|
| **Individual** (default) | none | Works alone on one bounded question or edit. |
| **Whole job / team** | `--team` | May split the job across its own native sub-agents (`multi_agent_v2`), then returns one result. Works with `ask` and `task`. Pick it by fit, not cost: use it whenever the job is broad enough to split, or you want Codex to own the whole job. |

`--team` keeps Codex's own multi-agent ability; it does not let Codex hire Claude or agy (see the one-hop rule).

## Output and exit codes

`--json` prints one object: `state`, `answer`, `session_id`, `model`, `effort`, `duration_s`, `usage` (tokens), `depth`, `reason`; `task` adds `changed_files`.

| Exit | `state` | Meaning |
|---|---|---|
| `0` | `ok` | Non-empty answer (`HEAD` unchanged for `task`) |
| `1` | `failed` / `timeout` | CLI error, `turn.failed`, empty answer, moved `HEAD`, or timeout |
| `2` | `context_changed` | A `--context-dir` changed during `ask` (alarm) |
| `3` | `refused` | `DELEGATION_DEPTH >= 1`, or `task --workdir` not in a git work tree |

## Safety

- **One-hop rule** (shared with `claude-delegate` and `agy-delegate`): only a top-level agent (`DELEGATION_DEPTH` unset/0) may hire **another CLI**. The child runs with `DELEGATION_DEPTH=1`, so it can't hire Claude or agy. Its own native sub-agents (`--team`) are allowed: they are part of the hired helper, not a new hire.
- Never passes `--dangerously-bypass-approvals-and-sandbox`, `danger-full-access`, `--trust`, or `--approve-for-me`.
- Kills the whole process group at `--timeout`.
- Audit: one JSONL line per call (refusals included) in `$CODEX_DELEGATE_LOG` (default `~/.local/state/codex-delegate/calls.jsonl`): hashes and lengths only, never prompt or answer text.

## Acceptance standard (measurable)

The skill counts as working only when **all** of these pass. Rerun after any change to Codex CLI, model, or this script.

| # | Check | Pass when |
|---|---|---|
| A1 | Offline tests: `python3 -m unittest discover -s codex-delegate/tests` | 100% pass, 0 errors |
| A2 | Live `ask` (effort low) | exit 0, `state=ok`, answer contains the expected token, ≤ 180 s |
| A3 | Live resume (`--session`) | answer recalls the word from turn 1 |
| A4 | Live web `ask` | exit 0, answer contains an `http` URL |
| A5 | Live `task` in a throwaway repo | exit 0, `changed_files == ["m.py"]`, the fixed test passes, commit count unchanged |
| A6 | One-hop guard | with `DELEGATION_DEPTH=1`: exit 3, `state=refused`, Codex not started |
| A7 | Audit | one new line per call; no prompt text in the log |
| A8 | Claude → Codex | top-level `claude -p` uses this skill and returns `state=ok` with the expected token |
| A9 | agy → Codex | top-level `agy -p` uses this skill and returns `state=ok` with the expected token |
| A10 | Team mode (`ask --team`) | Codex spawns a native sub-agent; answer contains `KITE-OK` |
| A11 | Worktree job (2 rounds) | round 2 on `helper/codex/<job>`, main tree unchanged, `Job:` trailer in log, `cleanup` removes the worktree |

Run A2–A11 with `bash codex-delegate/tests/acceptance.sh` (prints `PASS`/`FAIL` per check and exits non-zero on any failure; uses real quota, about 2–6 minutes).

## Install

- Claude Code: `ln -s <repo>/codex-delegate ~/.claude/skills/codex-delegate`
- agy: `ln -s <repo>/codex-delegate ~/.gemini/config/skills/codex-delegate`
- Requires a logged-in `codex` (`codex login status`; on a headless server use `codex login --device-auth`) and network. It won't work inside an `agy-delegate` fenced job (no network, and depth is already 1).
