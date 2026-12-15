"""Tests for codex-delegate. Run from repo root:
  python3 -m unittest discover -s codex-delegate/tests
Uses tests/fake_codex.py via $CODEX_BIN; no network, no real Codex.
"""
import json, os, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "scripts", "codex_job.py")
FAKE = os.path.join(HERE, "fake_codex.py")
BANNED = {"--dangerously-bypass-approvals-and-sandbox", "danger-full-access", "--trust", "--approve-for-me",
          "--dangerously-bypass-hook-trust"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cx-test-")
        self.calls = os.path.join(self.tmp, "calls.jsonl")
        self.audit = os.path.join(self.tmp, "audit.jsonl")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_CODEX_") and k != "DELEGATION_DEPTH"}
        self.env.update({"CODEX_BIN": FAKE, "FAKE_CODEX_LOG": self.calls, "CODEX_DELEGATE_LOG": self.audit})

    def run_job(self, *args, env=None, timeout=60):
        e = dict(self.env); e.update(env or {})
        t0 = time.time()
        p = subprocess.run([sys.executable, SCRIPT, *args], env=e, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        p.elapsed = time.time() - t0
        return p

    def js(self, p):
        return json.loads(p.stdout)

    def calls_list(self):
        return [json.loads(l) for l in open(self.calls)] if os.path.exists(self.calls) else []

    def audit_list(self):
        return [json.loads(l) for l in open(self.audit)] if os.path.exists(self.audit) else []

    def git_repo(self):
        d = os.path.join(self.tmp, "repo"); os.makedirs(d)
        g = lambda *a: subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
        g("init", "-q"); open(os.path.join(d, "a.txt"), "w").write("a\n"); g("add", "."); g("commit", "-q", "-m", "init")
        return d


class TestAsk(Base):
    def test_ok_argv_stdin_and_audit(self):
        p = self.run_job("ask", "--prompt", "secret question 17*23", "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        j = self.js(p)
        self.assertEqual((j["state"], j["answer"], j["model"], j["effort"]), ("ok", "391", "gpt-6.3-astra", "medium"))
        self.assertTrue(j["session_id"])
        c = self.calls_list()[0]
        argv = c["argv"]
        self.assertEqual(c["stdin"], "secret question 17*23")
        self.assertNotIn("secret question 17*23", " ".join(argv))
        self.assertEqual(argv[argv.index("-s") + 1], "read-only")
        self.assertIn("--search", argv[:argv.index("exec")])
        self.assertIn("model_reasoning_effort=medium", argv)
        self.assertFalse(BANNED & set(argv))
        self.assertEqual(c["depth"], "1")
        a = self.audit_list()[0]
        self.assertEqual((a["mode"], a["state"], a["exit"]), ("ask", "ok", 0))
        self.assertNotIn("secret", json.dumps(a))

    def test_context_dir_disables_search_unless_web(self):
        ctx = os.path.join(self.tmp, "ctx"); os.makedirs(ctx); open(os.path.join(ctx, "f"), "w").write("x")
        self.assertEqual(self.run_job("ask", "--prompt", "q", "--context-dir", ctx).returncode, 0)
        self.assertEqual(self.run_job("ask", "--prompt", "q", "--context-dir", ctx, "--web").returncode, 0)
        c1, c2 = self.calls_list()
        self.assertNotIn("--search", c1["argv"]); self.assertIn("--add-dir", c1["argv"])
        self.assertIn("--search", c2["argv"])

    def test_context_changed(self):
        ctx = os.path.join(self.tmp, "ctx"); os.makedirs(ctx); f = os.path.join(ctx, "f"); open(f, "w").write("x")
        p = self.run_job("ask", "--prompt", "q", "--context-dir", ctx, "--json", env={"FAKE_CODEX_MODE": "touch", "FAKE_CODEX_TOUCH": f})
        self.assertEqual(p.returncode, 2); self.assertEqual(self.js(p)["state"], "context_changed")

    def test_depth_guard(self):
        p = self.run_job("ask", "--prompt", "q", "--json", env={"DELEGATION_DEPTH": "2"})
        self.assertEqual(p.returncode, 3); self.assertEqual(self.js(p)["state"], "refused")
        self.assertEqual(self.calls_list(), [])
        self.assertEqual(self.audit_list()[0]["state"], "refused")
        # one hop only: a hired helper (depth 1) may not delegate
        p = self.run_job("ask", "--prompt", "q", "--json", env={"DELEGATION_DEPTH": "1"})
        self.assertEqual(p.returncode, 3); self.assertEqual(self.calls_list(), [])
        p = self.run_job("task", "--workdir", self.tmp, "--prompt", "q", env={"DELEGATION_DEPTH": "1"})
        self.assertEqual(p.returncode, 3)

    def test_error_empty_timeout(self):
        p = self.run_job("ask", "--prompt", "q", "--json", env={"FAKE_CODEX_MODE": "error"})
        self.assertEqual(p.returncode, 1); self.assertIn("overloaded", self.js(p)["reason"])
        p = self.run_job("ask", "--prompt", "q", "--json", env={"FAKE_CODEX_MODE": "empty"})
        self.assertEqual(p.returncode, 1); self.assertEqual(self.js(p)["state"], "failed")
        p = self.run_job("ask", "--prompt", "q", "--timeout", "2", "--json", env={"FAKE_CODEX_MODE": "sleep"})
        self.assertEqual(p.returncode, 1); self.assertEqual(self.js(p)["state"], "timeout"); self.assertLess(p.elapsed, 15)

    def test_resume_and_effort(self):
        p = self.run_job("ask", "--prompt", "q", "--session", "01bbbbbb-1111-7000-8000-000000000002", "--effort", "persistent", "--json")
        self.assertEqual(self.js(p)["session_id"], "01bbbbbb-1111-7000-8000-000000000002")
        argv = self.calls_list()[0]["argv"]
        self.assertEqual(argv[-3:], ["resume", "01bbbbbb-1111-7000-8000-000000000002", "-"])
        self.assertIn("model_reasoning_effort=persistent", argv)

    def test_bad_prompt_args(self):
        self.assertEqual(self.run_job("ask", "--json").returncode, 1)
        self.assertEqual(self.run_job("ask", "--prompt", "  ").returncode, 1)


class TestTeam(Base):
    def test_team_flag_enables_native_multi_agent_only_when_asked(self):
        self.run_job("ask", "--prompt", "q"); self.run_job("ask", "--prompt", "q", "--team")
        solo, team = (c["argv"] for c in self.calls_list())
        self.assertNotIn("multi_agent_v2", solo)
        i = team.index("--enable"); self.assertEqual(team[i + 1], "multi_agent_v2"); self.assertLess(i, team.index("exec"))


class TestTask(Base):
    def test_changed_files_and_sandbox(self):
        d = self.git_repo(); open(os.path.join(d, "dirty.txt"), "w").write("pre\n")
        p = self.run_job("task", "--workdir", d, "--prompt", "edit", "--json", env={"FAKE_CODEX_MODE": "write", "FAKE_CODEX_WRITE": "a.txt=b;new/n.txt=n"})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.js(p)["changed_files"], ["a.txt", "new/n.txt"])
        argv = self.calls_list()[0]["argv"]
        self.assertEqual(argv[argv.index("-s") + 1], "workspace-write")
        self.assertNotIn("--search", argv); self.assertFalse(BANNED & set(argv))
        self.assertEqual(self.audit_list()[0]["changed_files"], ["a.txt", "new/n.txt"])

    def test_commit_fails(self):
        d = self.git_repo()
        p = self.run_job("task", "--workdir", d, "--prompt", "x", "--json", env={"FAKE_CODEX_MODE": "commit"})
        self.assertEqual(p.returncode, 1); self.assertIn("HEAD moved", self.js(p)["reason"])

    def test_non_git_refused(self):
        p = self.run_job("task", "--workdir", self.tmp, "--prompt", "x", "--json",
                         env={"GIT_CEILING_DIRECTORIES": os.path.dirname(self.tmp)})
        self.assertEqual(p.returncode, 3); self.assertEqual(self.calls_list(), [])


class TestWorktree(Base):
    """--worktree (ww 2026-12-15): helper works on its own traced branch; main tree untouched."""
    def setUp(self):
        super().setUp()
        self.env["XDG_STATE_HOME"] = os.path.join(self.tmp, "state")

    def test_round_commits_card_resume_and_cleanup(self):
        d = self.git_repo()
        head = subprocess.run(["git", "-C", d, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        w = {"FAKE_CODEX_MODE": "write", "FAKE_CODEX_WRITE": "a.txt=b"}
        j = self.js(self.run_job("task", "--workdir", d, "--worktree", "--job", "fix-a", "--prompt", "edit a", "--json", env=w))
        self.assertEqual(j["state"], "ok", j)
        self.assertEqual(j["branch"], "helper/codex/fix-a")
        self.assertEqual(j["changed_files"], ["a.txt"]); self.assertEqual(j["round"], 1); self.assertEqual(len(j["commits"]), 1)
        self.assertEqual(open(os.path.join(d, "a.txt")).read(), "a\n")  # main tree untouched
        self.assertEqual(subprocess.run(["git", "-C", d, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(), head)
        msg = subprocess.run(["git", "-C", j["worktree"], "log", "-1", "--format=%B"], capture_output=True, text=True).stdout
        self.assertIn("Helper: codex gpt-6.3-astra", msg); self.assertIn("Job: fix-a", msg); self.assertIn("Round: 1", msg)
        card = json.load(open(j["job_card"]))
        self.assertEqual(card["rounds"][0]["brief"], "edit a")
        # round 2 in the same worktree
        j2 = self.js(self.run_job("task", "--workdir", d, "--worktree", "--job", "fix-a", "--prompt", "more", "--json",
                                  env={"FAKE_CODEX_MODE": "write", "FAKE_CODEX_WRITE": "n.txt=n"}))
        self.assertEqual((j2["round"], len(j2["commits"]), j2["worktree"]), (2, 2, j["worktree"]))
        # helper's own commit is allowed in worktree mode
        j3 = self.js(self.run_job("task", "--workdir", d, "--worktree", "--job", "fix-a", "--prompt", "c", "--json", env={"FAKE_CODEX_MODE": "commit"}))
        self.assertEqual(j3["state"], "ok", j3)
        rows = json.loads(self.run_job("jobs", "--json").stdout)
        self.assertEqual([r["job"] for r in rows], ["fix-a"])
        c = self.run_job("cleanup", "--job", "fix-a", "--delete-branch", "--json")
        self.assertEqual(c.returncode, 0, c.stderr)
        self.assertFalse(os.path.isdir(j["worktree"]))
        self.assertNotIn("helper/codex/fix-a", subprocess.run(["git", "-C", d, "branch"], capture_output=True, text=True).stdout)

    def test_worktree_needs_valid_job(self):
        d = self.git_repo()
        p = self.run_job("task", "--workdir", d, "--worktree", "--prompt", "x", "--json")
        self.assertEqual(p.returncode, 3); self.assertEqual(self.calls_list(), [])
        p = self.run_job("task", "--workdir", d, "--worktree", "--job", "Bad Slug", "--prompt", "x", "--json")
        self.assertEqual(p.returncode, 3)


if __name__ == "__main__":
    unittest.main()
