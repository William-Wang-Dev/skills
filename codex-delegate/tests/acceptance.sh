#!/usr/bin/env bash
# Live acceptance checks A2-A11 for codex-delegate (see SKILL.md). Uses real Codex/Claude/agy quota.
# Usage: bash codex-delegate/tests/acceptance.sh [--skip-cross]   (exit 0 only if every check passes)
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"; SKILL="$(dirname "$HERE")"
J="python3 -I $SKILL/scripts/codex_job.py"
unset DELEGATION_DEPTH
export CODEX_DELEGATE_LOG="$(mktemp -d /tmp/cx-accept-XXXX)/calls.jsonl"
FAILS=0; jget() { python3 -I -c 'import json,sys;print(json.load(sys.stdin).get(sys.argv[1]))' "$1"; }
check() { if [ "$2" = 0 ]; then echo "PASS $1"; else echo "FAIL $1 ${3:-}"; FAILS=$((FAILS+1)); fi; }
lines() { [ -f "$CODEX_DELEGATE_LOG" ] && wc -l < "$CODEX_DELEGATE_LOG" || echo 0; }

# A2 live ask
t0=$(date +%s); r=$($J ask --prompt "Compute 17*23. Reply with the number only." --effort low --json); rc=$?; dt=$(( $(date +%s)-t0 ))
[ $rc = 0 ] && [ "$(echo "$r" | jget state)" = ok ] && echo "$r" | jget answer | grep -q 391 && [ $dt -le 180 ]; check "A2 ask (${dt}s)" $? "$r"
# A3 resume
r=$($J ask --prompt "Remember the word ORCHID. Reply only: noted." --effort low --json); sid=$(echo "$r" | jget session_id)
r=$($J ask --prompt "Which word did I ask you to remember? One word." --session "$sid" --effort low --json)
echo "$r" | jget answer | grep -qi orchid; check "A3 resume" $? "$r"
# A4 web
r=$($J ask --prompt "Search the web: latest stable Python 3 release version? One line with a source URL." --effort low --json)
[ "$(echo "$r" | jget state)" = ok ] && echo "$r" | jget answer | grep -q http; check "A4 web ask" $? "$r"
# A5 task
d=$(mktemp -d /tmp/cx-accept-repo-XXXX); ( cd "$d" && git init -q && printf 'def add(a, b):\n    return a - b\n' > m.py && git add . && git -c user.name=t -c user.email=t@t commit -qm init )
r=$($J task --workdir "$d" --prompt "Fix the bug in m.py so add(a, b) returns a + b. Change nothing else. Do not commit." --effort low --json)
[ "$(echo "$r" | jget state)" = ok ] && [ "$(echo "$r" | jget changed_files)" = "['m.py']" ] && python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import m; assert m.add(2,3)==5' "$d" && [ "$(git -C "$d" rev-list --count HEAD)" = 1 ]; check "A5 task" $? "$r"
# A6 one-hop guard
n=$(lines); r=$(DELEGATION_DEPTH=1 $J ask --prompt hi --json); rc=$?
[ $rc = 3 ] && [ "$(echo "$r" | jget state)" = refused ]; check "A6 guard" $? "$r"
# A7 audit
n2=$(lines); ! grep -q ORCHID "$CODEX_DELEGATE_LOG" && [ "$n2" -ge 6 ]; check "A7 audit ($n2 lines)" $?
# A10 team mode (native sub-agents)
r=$($J ask --team --effort low --json --prompt "Spawn exactly one sub-agent that replies with the word KITE, wait for it, then reply: KITE-OK if the sub-agent answered KITE.")
echo "$r" | jget answer | grep -q KITE-OK; check "A10 team" $? "$r"

# A11 worktree job: 2 rounds on helper/codex/<job>, main tree untouched, trailers present, cleanup
export XDG_STATE_HOME="$(dirname "$CODEX_DELEGATE_LOG")/state"
w=$(mktemp -d /tmp/cx-accept-wt-XXXX); ( cd "$w" && git init -q && printf 'def add(a, b):\n    return a - b\n' > m.py && git add . && git -c user.name=t -c user.email=t@t commit -qm init )
r1=$($J task --workdir "$w" --worktree --job acc-wt --effort low --json --prompt "Fix add() in m.py to return a + b. Change nothing else.")
r2=$($J task --workdir "$w" --worktree --job acc-wt --effort low --json --prompt "Add a file NOTES.md with one line: fixed add.")
wt=$(echo "$r2" | jget worktree)
[ "$(echo "$r1" | jget state)" = ok ] && [ "$(echo "$r2" | jget round)" = 2 ] && [ "$(echo "$r2" | jget branch)" = helper/codex/acc-wt ] \
  && grep -q 'a - b' "$w/m.py" && grep -q 'a + b' "$wt/m.py" && [ -f "$wt/NOTES.md" ] \
  && git -C "$wt" log --format=%B | grep -q 'Job: acc-wt' \
  && $J cleanup --job acc-wt --delete-branch >/dev/null && [ ! -d "$wt" ]; check "A11 worktree job" $? "$r1 $r2"
unset XDG_STATE_HOME

if [ "${1:-}" != "--skip-cross" ]; then
  P="Use the codex-delegate skill (script: $SKILL/scripts/codex_job.py) to ask Codex, with --effort low --json, the question: 'Compute 41*43. Reply with the number only.' Then report Codex's state and answer."
  # A8 Claude -> Codex
  n=$(lines); out=$(cd /tmp && timeout 600 claude -p "$P" --allowedTools "Bash(python3:*)" "Read" "Skill" 2>&1)
  [ "$(lines)" -gt "$n" ] && tail -1 "$CODEX_DELEGATE_LOG" | grep -q '"state": "ok"' && echo "$out" | grep -q 1763; check "A8 claude->codex" $? "$(echo "$out" | tail -3)"
  # A9 agy -> Codex
  n=$(lines); out=$(cd /tmp && timeout 600 agy -p "$P" --model gemini-4-hydrogen-high --mode auto --print-timeout 540s 2>&1)
  [ "$(lines)" -gt "$n" ] && tail -1 "$CODEX_DELEGATE_LOG" | grep -q '"state": "ok"' && echo "$out" | grep -q 1763; check "A9 agy->codex" $? "$(echo "$out" | tail -3)"
fi
echo "audit: $CODEX_DELEGATE_LOG"; [ $FAILS = 0 ] && echo "ALL PASS" || { echo "$FAILS FAILED"; exit 1; }
