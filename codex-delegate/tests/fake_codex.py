#!/usr/bin/env python3
"""Fake `codex` CLI for unit tests. Behaviour via FAKE_CODEX_MODE:
  ok     emit thread.started / agent_message ($FAKE_CODEX_ANSWER, default "391") / turn.completed
  empty  no agent_message
  error  emit turn.failed and exit 1
  sleep  sleep $FAKE_CODEX_SLEEP seconds (default 30) first
  write  write files from $FAKE_CODEX_WRITE ("rel=content;rel2=c2") relative to -C dir first
  touch  append a line to absolute path $FAKE_CODEX_TOUCH first
  commit run `git commit --allow-empty` in the -C dir first
Each call appends {argv, stdin, cwd, depth} to $FAKE_CODEX_LOG.
"""
import json, os, subprocess, sys, time

argv = sys.argv[1:]
stdin = sys.stdin.read() if "-" in argv else ""
cdir = argv[argv.index("-C") + 1] if "-C" in argv else os.getcwd()
if os.environ.get("FAKE_CODEX_LOG"):
    with open(os.environ["FAKE_CODEX_LOG"], "a") as fh:
        fh.write(json.dumps({"argv": argv, "stdin": stdin, "cwd": os.getcwd(), "depth": os.environ.get("DELEGATION_DEPTH")}) + "\n")
mode = os.environ.get("FAKE_CODEX_MODE", "ok")
tid = argv[argv.index("resume") + 1] if "resume" in argv else "01aaaaaa-0000-7000-8000-000000000001"
if mode == "sleep":
    time.sleep(float(os.environ.get("FAKE_CODEX_SLEEP", "30")))
if mode == "write":
    for spec in filter(None, os.environ.get("FAKE_CODEX_WRITE", "").split(";")):
        rel, content = spec.split("=", 1)
        p = os.path.join(cdir, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(content)
if mode == "touch":
    open(os.environ["FAKE_CODEX_TOUCH"], "a").write("tampered\n")
if mode == "commit":
    subprocess.run(["git", "-C", cdir, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
print(json.dumps({"type": "thread.started", "thread_id": tid}))
print(json.dumps({"type": "turn.started"}))
if mode == "error":
    print(json.dumps({"type": "turn.failed", "error": {"message": "model overloaded"}}))
    sys.exit(1)
if mode != "empty":
    print(json.dumps({"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": os.environ.get("FAKE_CODEX_ANSWER", "391")}}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 2}}))
