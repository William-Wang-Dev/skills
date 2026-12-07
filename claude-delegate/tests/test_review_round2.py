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
