"""worktree_jobs.py - worktree mode shared by claude-delegate and codex-delegate (identical copy in each skill).

A helper job runs in its own git worktree on branch helper/<label>/<job>. Each round is committed with
traceable trailers (Helper, Job, Round, Session, State) and logged in a job card. The calling (brain) agent
reviews `git log`/`git diff`, then decides to merge, keep, or clean up. Stdlib only.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path


class JobError(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def git_run(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd)] + list(args), capture_output=True, text=False)


def git_head(cwd):
    p = git_run(cwd, "rev-parse", "--verify", "HEAD")
    return p.stdout.decode("utf-8", "replace").strip() if p.returncode == 0 else None


EXIT_OK, EXIT_FAIL = 0, 1
TOOL_NAME = HELPER_LABEL = None


def configure(tool_name, helper_label):
    global TOOL_NAME, HELPER_LABEL
    TOOL_NAME, HELPER_LABEL = tool_name, helper_label


SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}$")


def state_root():
    """Return this skill's state dir (honours $XDG_STATE_HOME)."""
    base = os.environ.get("XDG_STATE_HOME", "").strip() or str(Path.home() / ".local" / "state")
    return Path(base) / TOOL_NAME


def _git_ok(cwd, *args):
    p = git_run(cwd, *args)
    return p.returncode == 0, p.stdout.decode("utf-8", "replace").strip(), p.stderr.decode("utf-8", "replace").strip()


def prepare_worktree(repo_root, workdir_str, job):
    """Create or reuse worktree + branch helper/<tool>/<job>; return job context dict."""
    if not job or not SLUG_RE.match(job):
        raise JobError("--worktree needs --job <slug> (lowercase letters, digits, '.', '_', '-')")
    if git_head(repo_root) is None:
        raise JobError("--worktree needs a repo with at least one commit")
    name = "%s-%s" % (os.path.basename(repo_root), job)
    root = state_root()
    wt = root / "worktrees" / name
    card = root / "jobs" / (name + ".json")
    branch = "helper/%s/%s" % (HELPER_LABEL, job)
    data = None
    if card.is_file():
        try:
            data = json.loads(card.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
    if not wt.is_dir():
        wt.parent.mkdir(parents=True, exist_ok=True)
        exists, _, _ = _git_ok(repo_root, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch)
        add = ["worktree", "add", str(wt), branch] if exists else ["worktree", "add", "-b", branch, str(wt), "HEAD"]
        ok, _, err = _git_ok(repo_root, *add)
        if not ok:
            raise JobError("git worktree add failed: %s" % err[-300:])
    if not data:
        ok, base, _ = _git_ok(repo_root, "merge-base", "HEAD", branch)
        data = {"job": job, "tool": TOOL_NAME, "repo": repo_root, "branch": branch, "worktree": str(wt),
                "base": base if ok else git_head(repo_root),
                "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "rounds": []}
    rel = os.path.relpath(workdir_str, repo_root)
    run_dir = os.path.normpath(os.path.join(str(wt), rel))
    if not os.path.isdir(run_dir):
        raise JobError("subdir %s not found in worktree" % rel)
    return {"worktree": str(wt), "run_dir": run_dir, "card": card, "branch": branch, "data": data}


def finalize_worktree(ctx, args, prompt, state, session_id, answer):
    """Commit this round's changes with traceable trailers, update the job card, return output fields."""
    wt, data = ctx["worktree"], ctx["data"]
    n = len(data["rounds"]) + 1
    sha = None
    _git_ok(wt, "add", "-A")
    if git_run(wt, "diff", "--cached", "--quiet").returncode != 0:
        msg = "%s helper: %s round %d\n\n%s\n\nHelper: %s %s\nJob: %s\nRound: %d\nSession: %s\nState: %s\n" % (
            HELPER_LABEL, args.job, n, (answer or "(no answer)").strip()[:1500],
            HELPER_LABEL, args.model, args.job, n, session_id or "-", state)
        p = subprocess.run(["git", "-C", wt, "-c", "user.name=%s helper" % HELPER_LABEL,
                            "-c", "user.email=%s@localhost" % TOOL_NAME, "-c", "commit.gpgsign=false",
                            "commit", "-q", "--no-verify", "-F", "-"], input=msg.encode("utf-8"), capture_output=True)
        if p.returncode == 0:
            sha = git_head(wt)
    ok, log, _ = _git_ok(wt, "log", "--format=%h %s", "%s..HEAD" % data["base"])
    commits = log.splitlines() if ok and log else []
    data["rounds"].append({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "model": args.model,
                           "session_id": session_id, "state": state, "commit": sha, "brief": prompt})
    card = ctx["card"]
    card.parent.mkdir(parents=True, exist_ok=True)
    card.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.chmod(str(card), 0o600)
    return {"worktree": wt, "branch": ctx["branch"], "base": data["base"], "round": n,
            "commit": sha, "commits": commits, "job_card": str(card)}


def _cards():
    d = state_root() / "jobs"
    out = []
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            out.append((f, json.loads(f.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            continue
    return out


def cmd_jobs(args):
    """List worktree jobs (job, branch, rounds, worktree present)."""
    rows = [{"job": d.get("job"), "repo": d.get("repo"), "branch": d.get("branch"), "rounds": len(d.get("rounds", [])),
             "worktree": d.get("worktree"), "worktree_exists": os.path.isdir(d.get("worktree", "")), "card": str(f)}
            for f, d in _cards()]
    print(json.dumps(rows, indent=2) if args.json else "\n".join(
        "%s  %s  rounds=%d  %s" % (r["job"], r["branch"], r["rounds"], r["worktree"]) for r in rows) or "no jobs")
    return EXIT_OK


def cmd_cleanup(args):
    """Remove a job's worktree and card; optionally delete its branch. The brain decides when."""
    want_repo = os.path.realpath(args.repo) if args.repo else None
    hits = [(f, d) for f, d in _cards() if d.get("job") == args.job and (not want_repo or d.get("repo") == want_repo)]
    if len(hits) != 1:
        print("error: %d jobs named %s%s" % (len(hits), args.job, "" if want_repo else " (pass --repo)"), file=sys.stderr)
        return EXIT_FAIL
    f, d = hits[0]
    wt, repo, branch = d.get("worktree", ""), d.get("repo", ""), d.get("branch", "")
    root = str(state_root() / "worktrees") + os.sep
    removed = False
    if wt.startswith(root) and os.path.isdir(wt):
        removed, _, err = _git_ok(repo, "worktree", "remove", "--force", wt)
        if not removed:
            print("error: worktree remove failed: %s" % err, file=sys.stderr)
            return EXIT_FAIL
    _git_ok(repo, "worktree", "prune")
    branch_deleted = False
    if args.delete_branch and branch.startswith("helper/"):
        branch_deleted, _, _ = _git_ok(repo, "branch", "-D", branch)
    f.unlink()
    res = {"job": args.job, "worktree_removed": removed, "branch": branch, "branch_deleted": branch_deleted}
    print(json.dumps(res, indent=2) if args.json else "cleaned %s (branch %s %s)" % (args.job, branch, "deleted" if branch_deleted else "kept"))
    return EXIT_OK


def add_cli(sub, p_task, tool_name, helper_label):
    """Configure the tool name; add --worktree/--job to `task`, plus `jobs` and `cleanup` subcommands."""
    configure(tool_name, helper_label)
    p_task.add_argument("--worktree", action="store_true", help="run in an isolated worktree on branch helper/<tool>/<job>; each round is committed")
    p_task.add_argument("--job", help="job slug for --worktree (reuse it to continue the same job)")
    p_jobs = sub.add_parser("jobs", help="list worktree jobs")
    p_jobs.add_argument("--json", action="store_true")
    p_jobs.set_defaults(fn=cmd_jobs)
    p_clean = sub.add_parser("cleanup", help="remove a worktree job (the brain decides when)")
    p_clean.add_argument("--job", required=True)
    p_clean.add_argument("--repo", help="repo path, if the job name is not unique")
    p_clean.add_argument("--delete-branch", action="store_true", help="also delete branch helper/<tool>/<job>")
    p_clean.add_argument("--json", action="store_true")
    p_clean.set_defaults(fn=cmd_cleanup)


def merge_extra(payload, audit_rec, extra):
    """Add worktree fields to the JSON payload; keep only non-text ids in the audit record."""
    if extra:
        payload.update(extra)
        audit_rec.update({"worktree": extra.get("worktree"), "branch": extra.get("branch"), "commit": extra.get("commit")})
