"""Gate review round 2: extra acceptance tests added after reviewing round 1 (do not weaken)."""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_claude_job import Base, READONLY_TOOLS, tools_of  # noqa: E402

LOCAL_TOOLS = {"Read", "Grep", "Glob"}


class TestNoWebWithPrivateContext(Base):
    """With --context-dir, Claude reads private files; web tools could leak them (e.g. WebFetch to a URL)."""

    def _ctx(self):
        ctx = os.path.join(self.tmp, "ctx")
        os.makedirs(ctx, exist_ok=True)
        return ctx

    def test_context_dir_drops_web_tools(self):
        p = self.run_job("ask", "--prompt", "q", "--context-dir", self._ctx())
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(tools_of(self.fake_calls()[0]["argv"]), LOCAL_TOOLS)

    def test_explicit_web_flag_restores_web_tools(self):
        p = self.run_job("ask", "--prompt", "q", "--context-dir", self._ctx(), "--web")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(tools_of(self.fake_calls()[0]["argv"]), READONLY_TOOLS)

    def test_no_context_keeps_web_tools(self):
        self.run_job("ask", "--prompt", "q")
        self.assertEqual(tools_of(self.fake_calls()[0]["argv"]), READONLY_TOOLS)


class TestDirtyFileReedited(Base):
    def test_already_dirty_file_edited_again_is_reported(self):
        repo = self.git_repo()
        with open(os.path.join(repo, "a.txt"), "w") as fh:
            fh.write("dirty before\n")
        p = self.run_job("task", "--workdir", repo, "--prompt", "x", "--json",
                         env={"FAKE_CLAUDE_MODE": "write", "FAKE_CLAUDE_WRITE": "a.txt=edited by claude"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.js(p)["changed_files"], ["a.txt"])

    def test_untouched_dirty_file_not_reported(self):
        repo = self.git_repo()
        with open(os.path.join(repo, "a.txt"), "w") as fh:
            fh.write("dirty before\n")
        p = self.run_job("task", "--workdir", repo, "--prompt", "x", "--json",
                         env={"FAKE_CLAUDE_MODE": "write", "FAKE_CLAUDE_WRITE": "c.txt=new"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.js(p)["changed_files"], ["c.txt"])


class TestSize(Base):
    def test_script_is_lean(self):
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "claude_job.py")
        with open(script) as fh:
            n = len(fh.read().splitlines())
        self.assertLessEqual(n, 450, "claude_job.py has %d lines; remove repetition" % n)


if __name__ == "__main__":
    import unittest
    unittest.main()


import unittest  # noqa: E402


class TestTeamMode(unittest.TestCase):
    """--team (ww 2026-12-14): helper may use its own native subagents; default stays solo."""
    def _argv(self, *args):
        import json, os, subprocess, sys, tempfile
        here = os.path.dirname(os.path.abspath(__file__)); tmp = tempfile.mkdtemp()
        log = os.path.join(tmp, "c.jsonl")
        env = {k: v for k, v in os.environ.items() if k != "DELEGATION_DEPTH"}
        env.update({"CLAUDE_BIN": os.path.join(here, "fake_claude.py"), "FAKE_CLAUDE_LOG": log, "CLAUDE_DELEGATE_LOG": os.path.join(tmp, "a.jsonl")})
        p = subprocess.run([sys.executable, os.path.join(os.path.dirname(here), "scripts", "claude_job.py"), *args], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(p.returncode, 0, p.stderr)
        argv = json.loads(open(log).readline())["argv"]
        return argv[argv.index("--tools") + 1].split(",")

    def test_default_has_no_agent_tool(self):
        self.assertNotIn("Agent", self._argv("ask", "--prompt", "q"))

    def test_team_adds_agent_tool(self):
        self.assertIn("Agent", self._argv("ask", "--prompt", "q", "--team"))


class TestWorktreeMode(Base):
    """--worktree (ww 2026-12-15): claude edits on helper/claude/<job>; round committed; main tree untouched."""
    def test_worktree_round_commit(self):
        import json as _j
        self.env["XDG_STATE_HOME"] = os.path.join(self.tmp, "state")
        repo = self.git_repo()
        p = self.run_job("task", "--workdir", repo, "--worktree", "--job", "w1", "--prompt", "edit", "--json",
                         env={"FAKE_CLAUDE_MODE": "write", "FAKE_CLAUDE_WRITE": "new.txt=hi"})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        j = _j.loads(p.stdout)
        self.assertEqual((j["branch"], j["changed_files"], len(j["commits"])), ("helper/claude/w1", ["new.txt"], 1))
        self.assertFalse(os.path.exists(os.path.join(repo, "new.txt")))
        self.assertTrue(os.path.exists(os.path.join(j["worktree"], "new.txt")))
