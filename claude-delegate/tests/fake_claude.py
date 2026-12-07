#!/usr/bin/env python3
"""Fake `claude` CLI for unit tests. Behaviour via FAKE_CLAUDE_MODE:
  ok       print a success JSON result whose `result` is $FAKE_CLAUDE_ANSWER (default "391")
  empty    success JSON with result ""
  error    is_error true, subtype error_during_execution, exit 1
  denied   success JSON, result "", permission_denials non-empty
  sleep    sleep $FAKE_CLAUDE_SLEEP seconds (default 30) then print ok
  write    like ok, but first write files from $FAKE_CLAUDE_WRITE ("rel/path=content;p2=c2") relative to cwd
  touch    like ok, but first append a line to the absolute path $FAKE_CLAUDE_TOUCH
Each call appends one JSON line to $FAKE_CLAUDE_LOG (if set) with argv, stdin, cwd and DELEGATION_DEPTH.
"""
import json
import os
import sys
import time

argv = sys.argv[1:]
stdin = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
if os.environ.get("FAKE_CLAUDE_LOG"):
    with open(os.environ["FAKE_CLAUDE_LOG"], "a") as fh:
        fh.write(json.dumps({"argv": argv, "stdin": stdin, "cwd": os.getcwd(),
                             "depth": os.environ.get("DELEGATION_DEPTH")}) + "\n")
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
sid = argv[argv.index("--resume") + 1] if "--resume" in argv else "11111111-2222-3333-4444-555555555555"
model = argv[argv.index("--model") + 1] if "--model" in argv else "default"


def out(result, is_error=False, subtype="success", denials=None, code=0):
    print(json.dumps({"type": "result", "subtype": subtype, "is_error": is_error, "result": result,
                      "session_id": sid, "total_cost_usd": 0.0123, "duration_ms": 1500, "num_turns": 1,
                      "permission_denials": denials or [], "terminal_reason": "completed",
                      "modelUsage": {model: {"costUSD": 0.0123}}}))
    sys.exit(code)


if mode == "sleep":
    time.sleep(float(os.environ.get("FAKE_CLAUDE_SLEEP", "30")))
if mode == "write":
    for spec in filter(None, os.environ.get("FAKE_CLAUDE_WRITE", "").split(";")):
        path, content = spec.split("=", 1)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w") as fh:
            fh.write(content)
if mode == "touch":
    with open(os.environ["FAKE_CLAUDE_TOUCH"], "a") as fh:
        fh.write("tampered\n")
if mode == "empty":
    out("")
if mode == "error":
    out("", is_error=True, subtype="error_during_execution", code=1)
if mode == "denied":
    out("", denials=[{"tool_name": "Write", "tool_use_id": "x", "tool_input": {"file_path": "/etc/x"}}])
out(os.environ.get("FAKE_CLAUDE_ANSWER", "391"))
