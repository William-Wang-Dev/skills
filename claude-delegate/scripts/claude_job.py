#!/usr/bin/env python3
"""claude_job.py - safely run external Claude Code CLI (`claude -p`) as a helper.

Python 3.8+ stdlib only; requires `claude` (or $CLAUDE_BIN) and `git` (for `task`).

Subcommands:
  ask   Read-only consultation/review/research in a fresh temp directory.
        Without --context-dir, tools are Read,Grep,Glob,WebSearch,WebFetch.
        With --context-dir, tools drop web access (Read,Grep,Glob) to prevent
        data exfiltration unless --web is passed. Context dirs are snapshotted
        before/after; any modification exits 2 (context_changed).
  task  Controlled edits inside one git work tree (`--workdir`).
        Tools pinned to Read,Grep,Glob,Edit,Write with `--permission-mode acceptEdits`.
        In place: no commits (moved HEAD -> failed). --worktree --job X: own
        branch helper/<tool>/X, each round committed (see worktree_jobs.py).

Safety & audit:
  - Enforces DELEGATION_DEPTH loop guard (refuses with exit 3 if >= 1; passes depth+1).
  - Sends prompt on STDIN (never argv); kills process group at --timeout (exit 1).
  - Never passes --dangerously-skip-permissions or bypassPermissions.
  - Appends one JSONL audit record per call (hash/len only, never prompt/answer)
    to $CLAUDE_DELEGATE_LOG (default ~/.local/state/claude-delegate/calls.jsonl).

Exit codes:
  0  ok
  1  failed or timeout
  2  context_changed (ask only)
  3  refused (DELEGATION_DEPTH >= 1, or task --workdir not in a git work tree)
"""
import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # works under python -I too
import worktree_jobs as wtj  # noqa: E402
from worktree_jobs import JobError, git_head, git_run  # noqa: E402,F401
from pathlib import Path

ASK_LOCAL_TOOLS = "Read,Grep,Glob"
ASK_WEB_TOOLS = "Read,Grep,Glob,WebSearch,WebFetch"
TASK_TOOLS = "Read,Grep,Glob,Edit,Write"
TEAM_TOOL = "Agent"  # Claude Code native subagent tool; added with --team
DEFAULT_MODEL = "sonnet"
DEFAULT_TIMEOUT = 600
MAX_DEPTH = 1  # one hop: a hired helper (depth >= 1) may not delegate
EXIT_OK, EXIT_FAIL, EXIT_CONTEXT_CHANGED, EXIT_REFUSED = 0, 1, 2, 3




def get_depth():
    """Return current DELEGATION_DEPTH as an int (default 0)."""
    raw = os.environ.get("DELEGATION_DEPTH", "").strip()
    try:
        return int(raw) if raw else 0
    except ValueError:
        return 0


def resolve_claude_bin():
    """Return path to claude binary from $CLAUDE_BIN or PATH, or None."""
    return os.environ.get("CLAUDE_BIN", "").strip() or shutil.which("claude")


def read_prompt(prompt_text, prompt_file):
    """Load prompt from --prompt or --prompt-file; require exactly one non-empty."""
    if bool(prompt_text is not None) == bool(prompt_file is not None):
        raise JobError("provide exactly one of --prompt or --prompt-file")
    if prompt_text is not None:
        text = prompt_text
    else:
        try:
            text = Path(prompt_file).read_text(encoding="utf-8")
        except OSError as exc:
            raise JobError("cannot read --prompt-file %s: %s" % (prompt_file, exc))
    if not text.strip():
        raise JobError("prompt must not be empty")
    return text


def append_audit(record):
    """Append one JSON object line to $CLAUDE_DELEGATE_LOG (creating parent dirs)."""
    override = os.environ.get("CLAUDE_DELEGATE_LOG", "").strip()
    path = Path(override).expanduser() if override else Path.home() / ".local" / "state" / "claude-delegate" / "calls.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


def make_reporter(mode, args, prompt, workdir=None):
    """Return a closure that logs audit data, prints output, and returns the exit code."""
    t0 = time.monotonic()
    depth = get_depth()
    prompt_sha256, prompt_len = hashlib.sha256(prompt.encode("utf-8")).hexdigest(), len(prompt)

    def finish(state, exit_code, answer="", session_id=None, cost_usd=None, reason="", changed_files=None, extra=None):
        duration_s = round(time.monotonic() - t0, 3)
        sid = session_id if session_id is not None else args.session
        common = {"state": state, "session_id": sid, "model": args.model, "duration_s": duration_s, "cost_usd": cost_usd, "depth": depth}
        audit_rec = dict(common, ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), mode=mode,
                         prompt_sha256=prompt_sha256, prompt_len=prompt_len, exit=exit_code)
        payload = dict(common, answer=answer, reason=reason)
        if mode == "task":
            files = changed_files if changed_files is not None else []
            audit_rec["workdir"], audit_rec["changed_files"], payload["changed_files"] = workdir, files, files
        wtj.merge_extra(payload, audit_rec, extra)
        append_audit(audit_rec)
        if args.json:
            print(json.dumps(payload, indent=2))
        elif exit_code == EXIT_OK:
            print(answer)
        else:
            print("error (%s): %s" % (state, reason or state), file=sys.stderr)
        return exit_code

    return depth, finish


def hash_file(path):
    """Return SHA-256 hex digest of a file's contents."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def path_fingerprint(path, include_stat=False):
    """Return a content (and optional size/mtime) fingerprint tuple for path."""
    try:
        if os.path.islink(path):
            return ("L", os.readlink(path))
        if os.path.isfile(path):
            if include_stat:
                st = os.lstat(path)
                return ("F", st.st_size, st.st_mtime_ns, hash_file(path))
            return ("F", hash_file(path))
        return ("D",) if os.path.isdir(path) else ("M",)
    except OSError as exc:
        return ("ERR", type(exc).__name__)


def snapshot_dir(root):
    """Snapshot a directory tree: relpath -> (kind, size, mtime_ns, content_hash)."""
    snap = {}
    for dp, dns, fns in os.walk(root, followlinks=False):
        for name in dns + fns:
            p = os.path.join(dp, name)
            snap[os.path.relpath(p, root)] = path_fingerprint(p, include_stat=True)
    return snap


def diff_snapshots(before, after):
    """Return sorted relative paths whose snapshot entry was added, removed, or changed."""
    return sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))



def git_workdir_root(workdir):
    """Return resolved git work tree root if workdir is inside one, else None."""
    p = git_run(workdir, "rev-parse", "--is-inside-work-tree")
    if p.returncode != 0 or p.stdout.decode("utf-8", "replace").strip() != "true":
        return None
    top = git_run(workdir, "rev-parse", "--show-toplevel")
    return os.path.realpath(top.stdout.decode("utf-8", "replace").strip()) if top.returncode == 0 else None



def git_status_map(workdir, repo_root):
    """Return {rel_to_workdir: (porcelain_xy, content_fingerprint)} for dirty/untracked files."""
    p = git_run(workdir, "status", "--porcelain", "-uall", "-z")
    if p.returncode != 0:
        return {}
    workdir_real = os.path.realpath(workdir)
    tokens = p.stdout.split(b"\0")
    out, i = {}, 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        text = entry.decode("utf-8", "surrogateescape")
        xy, repo_rel = text[:2], text[3:]
        abs_path = os.path.join(repo_root, repo_rel)
        rel = os.path.relpath(abs_path, workdir_real).replace(os.sep, "/")
        out[rel] = (xy, path_fingerprint(abs_path))
        if "R" in xy or "C" in xy:
            i += 1
    return out


def kill_process_group(proc):
    """Terminate and if needed kill proc's entire process group."""
    for sig, wait_s in ((signal.SIGTERM, 2), (signal.SIGKILL, None)):
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            pass
        try:
            return proc.communicate(timeout=wait_s)
        except subprocess.TimeoutExpired:
            continue
    return "", ""


def run_claude(cmd, cwd, prompt, timeout, depth):
    """Run claude in a fresh session, sending prompt on STDIN, enforcing timeout."""
    env = dict(os.environ)
    env["DELEGATION_DEPTH"] = str(depth + 1)
    proc = subprocess.Popen(
        cmd, cwd=str(cwd), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", start_new_session=True,
    )
    timed_out = False
    try:
        stdout, stderr = proc.communicate(input=prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        stdout, stderr = kill_process_group(proc)
    return proc.returncode, stdout or "", stderr or "", timed_out


def parse_claude_json(stdout):
    """Parse one JSON result object from claude `--output-format json` stdout."""
    text = (stdout or "").strip()
    if not text:
        return None
    candidates = [text] + [ln.strip() for ln in reversed(text.splitlines()) if ln.strip().startswith("{")]
    fallback = None
    for s in candidates:
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if isinstance(obj, dict):
            if obj.get("type") == "result" or s is text:
                return obj
            if fallback is None:
                fallback = obj
    return fallback


def denied_tool_names(denials):
    """Extract readable tool names from claude's `permission_denials` list."""
    names = []
    for item in denials or []:
        if isinstance(item, dict):
            name = item.get("tool_name") or item.get("tool") or item.get("name")
            if name:
                names.append(str(name))
        elif item:
            names.append(str(item))
    return names


def evaluate_claude_result(rc, stdout, stderr, timed_out, timeout, fallback_session):
    """Map claude output to (state, exit_code, answer, session_id, cost_usd, reason)."""
    if timed_out:
        return "timeout", EXIT_FAIL, "", fallback_session, None, "timed out after %ss" % timeout

    parsed = parse_claude_json(stdout)
    if parsed is None:
        tail = (stderr or stdout).strip().splitlines()[-1:] or [""]
        msg = "unparsable claude output (exit %s)%s" % (rc, ": " + tail[0][:200] if tail[0] else "")
        return "failed", EXIT_FAIL, "", fallback_session, None, msg

    session_id = parsed.get("session_id") or fallback_session
    cost_usd = parsed.get("total_cost_usd")
    raw_result = parsed.get("result")
    answer = raw_result.strip() if isinstance(raw_result, str) else ""
    denials = parsed.get("permission_denials") or []
    denied = denied_tool_names(denials)

    if rc != 0 or parsed.get("is_error"):
        parts = []
        if denials:
            parts.append("permission denied (%s)" % (", ".join(denied) or "unknown tool"))
        if parsed.get("subtype") and parsed.get("subtype") != "success":
            parts.append(str(parsed["subtype"]))
        if answer:
            parts.append(answer[:200])
        elif stderr.strip():
            parts.append(stderr.strip().splitlines()[-1][:200])
        return "failed", EXIT_FAIL, "", session_id, cost_usd, "; ".join(parts) or ("claude exited with code %s" % rc)

    if not answer:
        reason = ("permission denied for tool(s): %s" % (", ".join(denied) or "unknown")) if denials else "claude returned an empty result"
        return "failed", EXIT_FAIL, "", session_id, cost_usd, reason

    return "ok", EXIT_OK, answer, session_id, cost_usd, ""


def build_claude_cmd(binary, model, tools, session=None, context_dirs=None, permission_mode=None):
    """Build argv for `claude -p --output-format json` without unsafe permission bypass."""
    cmd = [binary, "-p", "--output-format", "json", "--model", model, "--tools", tools]
    if permission_mode:
        cmd += ["--permission-mode", permission_mode]
    if "WebSearch" in tools:  # headless: --tools alone offers web tools, but every call is denied
        cmd += ["--allowedTools", "WebSearch,WebFetch"]
    for ctx in context_dirs or []:
        cmd += ["--add-dir", ctx]
    if session:
        cmd += ["--resume", session]
    return cmd


def cmd_ask(args):
    """Execute read-only `ask` subcommand."""
    prompt = read_prompt(args.prompt, args.prompt_file)
    depth, finish = make_reporter("ask", args, prompt)
    if depth >= MAX_DEPTH:
        return finish("refused", EXIT_REFUSED, reason="refused: DELEGATION_DEPTH=%d >= %d" % (depth, MAX_DEPTH))

    ctxs = []
    for raw_dir in args.context_dir or []:
        resolved = os.path.realpath(os.path.expanduser(raw_dir))
        if not os.path.isdir(resolved):
            return finish("failed", EXIT_FAIL, reason="context dir not found: %s" % raw_dir)
        ctxs.append(resolved)

    binary = resolve_claude_bin()
    if not binary:
        return finish("failed", EXIT_FAIL, reason="claude binary not found on PATH (set CLAUDE_BIN)")

    # Restrict web tools whenever local context is shared unless --web is explicitly enabled.
    tools = ASK_WEB_TOOLS if (args.web or not ctxs) else ASK_LOCAL_TOOLS
    if args.team:
        tools += "," + TEAM_TOOL
    cmd = build_claude_cmd(binary, args.model, tools, session=args.session, context_dirs=ctxs)
    before = {c: snapshot_dir(c) for c in ctxs}
    temp_cwd = tempfile.mkdtemp(prefix="claude-ask-")
    try:
        rc, stdout, stderr, timed_out = run_claude(cmd, temp_cwd, prompt, args.timeout, depth)
    finally:
        shutil.rmtree(temp_cwd, ignore_errors=True)

    changed_ctx = {c: diff_snapshots(before[c], snapshot_dir(c)) for c in ctxs}
    changed_ctx = {c: paths for c, paths in changed_ctx.items() if paths}
    state, exit_code, answer, session_id, cost_usd, reason = evaluate_claude_result(
        rc, stdout, stderr, timed_out, args.timeout, args.session
    )
    if changed_ctx:
        summary = ", ".join("%s (%s)" % (c, ", ".join(paths[:5])) for c, paths in changed_ctx.items())
        return finish("context_changed", EXIT_CONTEXT_CHANGED, session_id=session_id, cost_usd=cost_usd,
                      reason="context directory modified during read-only ask: " + summary)
    return finish(state, exit_code, answer=answer, session_id=session_id, cost_usd=cost_usd, reason=reason)


def cmd_task(args):
    """Execute `task` subcommand inside a git work tree."""
    prompt = read_prompt(args.prompt, args.prompt_file)
    workdir_str = os.path.realpath(os.path.expanduser(args.workdir))
    depth, finish = make_reporter("task", args, prompt, workdir=workdir_str)
    if depth >= MAX_DEPTH:
        return finish("refused", EXIT_REFUSED, reason="refused: DELEGATION_DEPTH=%d >= %d" % (depth, MAX_DEPTH))

    repo_root = git_workdir_root(workdir_str) if os.path.isdir(workdir_str) else None
    if not repo_root:
        return finish("refused", EXIT_REFUSED, reason="refused: --workdir must be inside a git work tree: %s" % args.workdir)

    binary = resolve_claude_bin()
    if not binary:
        return finish("failed", EXIT_FAIL, reason="claude binary not found on PATH (set CLAUDE_BIN)")

    wt = None
    if args.worktree:
        try:
            wt = wtj.prepare_worktree(repo_root, workdir_str, args.job)
        except JobError as exc:
            return finish("refused", EXIT_REFUSED, reason="refused: %s" % exc)
        workdir_str, repo_root = wt["run_dir"], wt["worktree"]
    head_before = git_head(workdir_str)
    status_before = git_status_map(workdir_str, repo_root)
    tools = TASK_TOOLS + ("," + TEAM_TOOL if args.team else "")
    cmd = build_claude_cmd(binary, args.model, tools, session=args.session, permission_mode="acceptEdits")
    rc, stdout, stderr, timed_out = run_claude(cmd, workdir_str, prompt, args.timeout, depth)

    head_after = git_head(workdir_str)
    status_after = git_status_map(workdir_str, repo_root)
    changed_files = sorted(p for p, val in status_after.items() if status_before.get(p) != val)
    state, exit_code, answer, session_id, cost_usd, reason = evaluate_claude_result(
        rc, stdout, stderr, timed_out, args.timeout, args.session
    )
    if wt is None and head_before != head_after:
        msg = "HEAD moved during task (%s -> %s); commits are not allowed in place (use --worktree to let helpers commit)" % ((head_before or "unborn")[:12], (head_after or "unborn")[:12])
        return finish("failed", EXIT_FAIL, session_id=session_id, cost_usd=cost_usd, reason=msg, changed_files=changed_files)
    extra = wtj.finalize_worktree(wt, args, prompt, state, session_id, answer) if wt else None
    return finish(state, exit_code, answer=answer, session_id=session_id, cost_usd=cost_usd, reason=reason,
                  changed_files=changed_files, extra=extra)


def add_common_args(parser):
    """Add shared prompt, model, session, timeout, and json flags to subcommands."""
    parser.add_argument("--prompt", help="prompt text (alternative to --prompt-file)")
    parser.add_argument("--prompt-file", help="file containing the prompt")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="claude model alias or id (default: %s)" % DEFAULT_MODEL)
    parser.add_argument("--session", help="resume an earlier claude session id")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="timeout in seconds (default: %d)" % DEFAULT_TIMEOUT)
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON output")
    parser.add_argument("--team", action="store_true", help="let claude use its own native subagents (Agent tool) for a whole job")


def build_parser():
    """Build CLI argument parser for claude_job.py."""
    parser = argparse.ArgumentParser(prog="claude_job.py", description="Safely delegate read-only asks or scoped edits to external Claude Code CLI.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ask = sub.add_parser("ask", help="read-only opinion, review, or web research in a temp directory")
    add_common_args(p_ask)
    p_ask.add_argument("--context-dir", action="append", help="directory claude may read (repeatable)")
    p_ask.add_argument("--web", action="store_true", help="enable WebSearch/WebFetch even when --context-dir is set")
    p_ask.set_defaults(fn=cmd_ask)

    p_task = sub.add_parser("task", help="scoped file edits in a git work tree: in place, or --worktree on its own traced branch")
    p_task.add_argument("--workdir", required=True, help="git work tree directory for edits")
    add_common_args(p_task)
    p_task.set_defaults(fn=cmd_task)
    wtj.add_cli(sub, p_task, "claude-delegate", "claude")
    return parser


def main(argv=None):
    """Entry point for claude_job.py."""
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except JobError as exc:
        if getattr(args, "json", False):
            payload = {
                "state": "failed", "answer": "", "session_id": getattr(args, "session", None),
                "model": getattr(args, "model", DEFAULT_MODEL), "duration_s": 0.0,
                "cost_usd": None, "depth": get_depth(), "reason": str(exc),
            }
            if getattr(args, "cmd", None) == "task":
                payload["changed_files"] = []
            print(json.dumps(payload, indent=2))
        else:
            print("error: %s" % exc, file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    sys.exit(main())
