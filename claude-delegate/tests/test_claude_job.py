"""Acceptance tests for claude-delegate (written by the gate; do not weaken).

Run: python3 -m unittest discover -s claude-delegate/tests   (from the repo root)
All tests use tests/fake_claude.py via $CLAUDE_BIN; no network, no real Claude.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "scripts", "claude_job.py")
FAKE = os.path.join(HERE, "fake_claude.py")
READONLY_TOOLS = {"Read", "Grep", "Glob", "WebSearch", "WebFetch"}
TASK_TOOLS = {"Read", "Grep", "Glob", "Edit", "Write"}


def tools_of(argv):
    """Return the set of tools passed via --tools (comma and/or space separated)."""
    if "--tools" not in argv:
        return None
    i = argv.index("--tools") + 1
    vals = []
    while i < len(argv) and not argv[i].startswith("--"):
        vals.append(argv[i])
        i += 1
    return {t.strip() for v in vals for t in v.replace(",", " ").split() if t.strip()}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cd-test-")
        self.calls = os.path.join(self.tmp, "fake-calls.jsonl")
        self.audit = os.path.join(self.tmp, "audit.jsonl")
        self.env = dict(os.environ)
        for k in list(self.env):
            if k.startswith("FAKE_CLAUDE_") or k == "DELEGATION_DEPTH":
                del self.env[k]
        self.env.update({"CLAUDE_BIN": FAKE, "FAKE_CLAUDE_LOG": self.calls, "CLAUDE_DELEGATE_LOG": self.audit})

    def run_job(self, *args, env=None, timeout=60):
        e = dict(self.env)
        e.update(env or {})
        t0 = time.time()
        p = subprocess.run([sys.executable, SCRIPT, *args], env=e, capture_output=True, text=True,
                           timeout=timeout, stdin=subprocess.DEVNULL)
        p.elapsed = time.time() - t0
        return p

    def js(self, p):
        return json.loads(p.stdout)

    def fake_calls(self):
        if not os.path.exists(self.calls):
            return []
        with open(self.calls) as fh:
            return [json.loads(l) for l in fh if l.strip()]

    def audit_lines(self):
        if not os.path.exists(self.audit):
            return []
        with open(self.audit) as fh:
            return [l for l in fh if l.strip()]

    def git_repo(self):
        repo = os.path.join(self.tmp, "repo")
        os.makedirs(repo)
        g = lambda *a: subprocess.run(["git", "-C", repo, *a], check=True, capture_output=True)
        g("init", "-q")
        g("config", "user.email", "t@t")
        g("config", "user.name", "t")
        with open(os.path.join(repo, "a.txt"), "w") as fh:
            fh.write("a\n")
        g("add", "a.txt")
        g("commit", "-qm", "init")
        return repo


class TestAsk(Base):
    def test_ok_plain_stdout(self):
        p = self.run_job("ask", "--prompt", "what is 17*23?")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "391")

    def test_json_fields(self):
        p = self.run_job("ask", "--prompt", "q", "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        d = self.js(p)
        for k in ("state", "answer", "session_id", "model", "duration_s", "cost_usd", "depth"):
            self.assertIn(k, d)
        self.assertEqual(d["state"], "ok")
        self.assertEqual(d["answer"], "391")
        self.assertEqual(d["session_id"], "11111111-2222-3333-4444-555555555555")
        self.assertAlmostEqual(d["cost_usd"], 0.0123)

    def test_readonly_argv(self):
        self.run_job("ask", "--prompt", "q")
        argv = self.fake_calls()[0]["argv"]
        self.assertIn("-p", argv)
        self.assertIn("--output-format", argv)
        self.assertEqual(argv[argv.index("--output-format") + 1], "json")
        self.assertEqual(tools_of(argv), READONLY_TOOLS)
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertNotIn("bypassPermissions", argv)

    def test_default_and_custom_model(self):
        self.run_job("ask", "--prompt", "q")
        self.run_job("ask", "--prompt", "q", "--model", "opus")
        calls = self.fake_calls()
        self.assertIn("--model", calls[0]["argv"])
        self.assertEqual(calls[1]["argv"][calls[1]["argv"].index("--model") + 1], "opus")

    def test_prompt_via_stdin_not_argv(self):
        secret = "PROMPT-MARKER-8472 please"
        self.run_job("ask", "--prompt", secret)
        c = self.fake_calls()[0]
        self.assertIn(secret, c["stdin"])
        self.assertFalse(any("PROMPT-MARKER-8472" in a for a in c["argv"]))

    def test_prompt_file(self):
        f = os.path.join(self.tmp, "q.md")
        with open(f, "w") as fh:
            fh.write("FILE-PROMPT-1234")
        p = self.run_job("ask", "--prompt-file", f)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("FILE-PROMPT-1234", self.fake_calls()[0]["stdin"])

    def test_fresh_temp_cwd_removed(self):
        self.run_job("ask", "--prompt", "q")
        self.run_job("ask", "--prompt", "q")
        c1, c2 = self.fake_calls()
        self.assertNotEqual(c1["cwd"], c2["cwd"])
        self.assertFalse(os.path.exists(c1["cwd"]))
        self.assertNotEqual(os.path.realpath(c1["cwd"]), os.path.realpath(os.getcwd()))

    def test_context_dir_add_dir(self):
        ctx = os.path.join(self.tmp, "ctx")
        os.makedirs(ctx)
        p = self.run_job("ask", "--prompt", "q", "--context-dir", ctx)
        self.assertEqual(p.returncode, 0, p.stderr)
        argv = self.fake_calls()[0]["argv"]
        self.assertIn("--add-dir", argv)
        self.assertEqual(os.path.realpath(argv[argv.index("--add-dir") + 1]), os.path.realpath(ctx))

    def test_context_dir_changed_exit2(self):
        ctx = os.path.join(self.tmp, "ctx")
        os.makedirs(ctx)
        target = os.path.join(ctx, "f.txt")
        with open(target, "w") as fh:
            fh.write("x\n")
        p = self.run_job("ask", "--prompt", "q", "--context-dir", ctx, "--json",
                         env={"FAKE_CLAUDE_MODE": "touch", "FAKE_CLAUDE_TOUCH": target})
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertEqual(self.js(p)["state"], "context_changed")

    def test_missing_context_dir_rejected(self):
        p = self.run_job("ask", "--prompt", "q", "--context-dir", os.path.join(self.tmp, "nope"))
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(self.fake_calls(), [])

    def test_timeout_kills(self):
        p = self.run_job("ask", "--prompt", "q", "--timeout", "2", "--json",
                         env={"FAKE_CLAUDE_MODE": "sleep", "FAKE_CLAUDE_SLEEP": "30"})
        self.assertEqual(p.returncode, 1)
        self.assertLess(p.elapsed, 7)
        self.assertEqual(self.js(p)["state"], "timeout")

    def test_empty_answer_fails(self):
        p = self.run_job("ask", "--prompt", "q", "--json", env={"FAKE_CLAUDE_MODE": "empty"})
        self.assertEqual(p.returncode, 1)
        d = self.js(p)
        self.assertEqual(d["state"], "failed")
        self.assertTrue(d.get("reason"))

    def test_error_fails(self):
        p = self.run_job("ask", "--prompt", "q", "--json", env={"FAKE_CLAUDE_MODE": "error"})
        self.assertEqual(p.returncode, 1)
        d = self.js(p)
        self.assertEqual(d["state"], "failed")
        self.assertTrue(d.get("reason"))

    def test_denied_fails_with_reason(self):
        p = self.run_job("ask", "--prompt", "q", "--json", env={"FAKE_CLAUDE_MODE": "denied"})
        self.assertEqual(p.returncode, 1)
        d = self.js(p)
        self.assertEqual(d["state"], "failed")
        self.assertIn("denied", d.get("reason", "").lower())

    def test_session_resume(self):
        sid = "abcdef01-2345-6789-abcd-ef0123456789"
        p = self.run_job("ask", "--prompt", "q", "--session", sid, "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        argv = self.fake_calls()[0]["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], sid)
        self.assertEqual(self.js(p)["session_id"], sid)


class TestDepth(Base):
    def test_child_depth_incremented_from_zero(self):
        self.run_job("ask", "--prompt", "q")
        self.assertEqual(self.fake_calls()[0]["depth"], "1")

    def test_depth_one_refused_helper_cannot_delegate(self):
        # Spec change 2026-12-14 (ww): one hop only; a hired helper (depth 1) may not delegate.
        p = self.run_job("ask", "--prompt", "q", "--json", env={"DELEGATION_DEPTH": "1"})
        self.assertEqual(p.returncode, 3)
        self.assertEqual(self.js(p)["state"], "refused")
        self.assertEqual(self.fake_calls(), [])

    def test_depth_two_refused(self):
        p = self.run_job("ask", "--prompt", "q", "--json", env={"DELEGATION_DEPTH": "2"})
        self.assertEqual(p.returncode, 3)
        self.assertEqual(self.js(p)["state"], "refused")
        self.assertEqual(self.fake_calls(), [])

    def test_task_depth_two_refused(self):
        repo = self.git_repo()
        p = self.run_job("task", "--workdir", repo, "--prompt", "q", env={"DELEGATION_DEPTH": "5"})
        self.assertEqual(p.returncode, 3)
        self.assertEqual(self.fake_calls(), [])


class TestAudit(Base):
    def test_one_line_per_call_no_prompt_text(self):
        prompt = "AUDIT-SECRET-5150 tell me things"
        self.run_job("ask", "--prompt", prompt)
        self.run_job("ask", "--prompt", "q", env={"FAKE_CLAUDE_MODE": "error"})
        lines = self.audit_lines()
        self.assertEqual(len(lines), 2)
        rec = json.loads(lines[0])
        self.assertNotIn("AUDIT-SECRET-5150", "".join(lines))
        self.assertEqual(rec["prompt_sha256"], hashlib.sha256(prompt.encode()).hexdigest())
        self.assertEqual(rec["prompt_len"], len(prompt))
        for k in ("ts", "mode", "model", "state", "exit", "session_id", "duration_s", "depth"):
            self.assertIn(k, rec)
        self.assertEqual(json.loads(lines[1])["state"], "failed")

    def test_refusal_is_audited(self):
        self.run_job("ask", "--prompt", "q", env={"DELEGATION_DEPTH": "2"})
        lines = self.audit_lines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["state"], "refused")


class TestTask(Base):
    def test_task_edits_and_reports(self):
        repo = self.git_repo()
        p = self.run_job("task", "--workdir", repo, "--prompt", "add b", "--json",
                         env={"FAKE_CLAUDE_MODE": "write", "FAKE_CLAUDE_WRITE": "b.txt=hello;a.txt=changed"})
        self.assertEqual(p.returncode, 0, p.stderr)
        d = self.js(p)
        self.assertEqual(d["state"], "ok")
        self.assertEqual(sorted(d["changed_files"]), ["a.txt", "b.txt"])
        c = self.fake_calls()[0]
        self.assertEqual(os.path.realpath(c["cwd"]), os.path.realpath(repo))
        self.assertEqual(tools_of(c["argv"]), TASK_TOOLS)
        self.assertNotIn("--dangerously-skip-permissions", c["argv"])
        self.assertEqual(c["argv"][c["argv"].index("--permission-mode") + 1], "acceptEdits")
        log = subprocess.run(["git", "-C", repo, "rev-list", "--count", "HEAD"], capture_output=True, text=True)
        self.assertEqual(log.stdout.strip(), "1")

    def test_task_preexisting_changes_not_reported(self):
        repo = self.git_repo()
        with open(os.path.join(repo, "dirty.txt"), "w") as fh:
            fh.write("pre\n")
        p = self.run_job("task", "--workdir", repo, "--prompt", "x", "--json",
                         env={"FAKE_CLAUDE_MODE": "write", "FAKE_CLAUDE_WRITE": "new.txt=1"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.js(p)["changed_files"], ["new.txt"])

    def test_task_requires_git_workdir(self):
        plain = os.path.join(self.tmp, "plain")
        os.makedirs(plain)
        # $TMPDIR itself may live inside some git repo; stop git discovery at the test dir.
        p = self.run_job("task", "--workdir", plain, "--prompt", "x",
                         env={"GIT_CEILING_DIRECTORIES": self.tmp})
        self.assertEqual(p.returncode, 3)
        self.assertEqual(self.fake_calls(), [])

    def test_task_requires_workdir(self):
        p = self.run_job("task", "--prompt", "x")
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(self.fake_calls(), [])


class TestSkillDoc(unittest.TestCase):
    def test_skill_md(self):
        path = os.path.join(os.path.dirname(HERE), "SKILL.md")
        with open(path) as fh:
            text = fh.read()
        self.assertTrue(text.startswith("---\n"))
        front = text.split("---", 2)[1]
        self.assertIn("name: claude-delegate", front)
        self.assertIn("description:", front)
        self.assertLessEqual(len(text.splitlines()), 150)
        for word in ("ask", "task", "--json", "DELEGATION_DEPTH", "timeout"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
