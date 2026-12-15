# skills

Agent skills for daily use with Claude Code (and other agents that read `SKILL.md`).

| Skill | What it does |
|---|---|
| [delegation-routing](delegation-routing/) | Decides how much to delegate (do it yourself → Claude subagent → agy quick ask → agy whole job → cabinet) and to which model, plus briefing and review rules. |
| [agy-delegate](agy-delegate/) | The manual for Google Antigravity CLI (`agy`): a read-only quick `ask` (opinion, review, brainstorm) up to a big coding job in an isolated worktree that Claude monitors and gates. |
| [claude-delegate](claude-delegate/) | The mirror of `agy-delegate` for external Claude Code CLI (`claude -p`): a read-only `ask` (opinion, review, web research) or scoped file edits (`task`): in place, or in its own worktree branch with each round committed for tracing. |
| [codex-delegate](codex-delegate/) | The same pattern for OpenAI Codex CLI (`codex exec`, `gpt-6.3-astra`): read-only `ask` (opinion, review, web search) or a scoped `task` (in place or traced worktree branch), sandboxed and audited. Has a measurable acceptance standard. |
| [cabinet](cabinet/) | Brainstorm or decision rule: get independent, blind views from Claude, agy and Codex, then reconcile them and make the call as chair. |

`cabinet` and `delegation-routing` use `agy-delegate` and `codex-delegate`; install all of them together.

**Who can call whom:** Claude, agy and Codex can each hire the other two (`claude-delegate`, `agy-delegate`, `codex-delegate`). **One-hop rule:** only a top-level agent hires another CLI; a hired helper (`DELEGATION_DEPTH >= 1`) is refused, so there are no cross-CLI chains or loops. Each helper keeps its own native team (Claude subagents with `--team`, agy `/swarm`, Codex sub-agents with `--team`) for whole-job hand-offs.

## Install

Symlink (or copy) skill folders into `~/.claude/skills/` (all projects) or `<project>/.claude/skills/` (one project):

```sh
git clone https://github.com/William-Wang-Dev/skills.git
for s in delegation-routing agy-delegate claude-delegate codex-delegate cabinet; do ln -s "$PWD/skills/$s" ~/.claude/skills/$s; done
# agy:   ln -s "$PWD/skills/{claude,codex}-delegate" into ~/.gemini/config/skills/
# Codex: ln -s "$PWD/skills/{claude,agy}-delegate" into ~/.codex/skills/
```

Each skill's own `README.md` or `SKILL.md` lists its requirements (`agy-delegate`: Python 3.8+, git, a logged-in `agy`; `codex-delegate`: a logged-in `codex`).
