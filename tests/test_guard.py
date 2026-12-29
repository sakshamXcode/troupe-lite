import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "hooks"))
import troupe_guard as g  # noqa: E402


def run_hook(mode, data):
    out = io.StringIO()
    with redirect_stdout(out), mock.patch("sys.stdin", io.StringIO(json.dumps(data))):
        assert g.main([mode]) == 0
    text = out.getvalue().strip()
    return json.loads(text) if text else None


class OrderParsing(unittest.TestCase):
    def test_orders(self):
        self.assertTrue(g.orders("Looks good, commit it.", "commit"))
        self.assertTrue(g.orders("commit and push", "push"))
        self.assertTrue(g.orders("Commit this but don't push.", "commit"))

    def test_negation_and_questions(self):
        self.assertFalse(g.orders("don't commit yet", "commit"))
        self.assertFalse(g.orders("Do not commit or push anything", "push"))
        self.assertFalse(g.orders("Commit this but don't push.", "push"))
        self.assertFalse(g.orders("no need to push", "push"))
        self.assertFalse(g.orders("what was the last commit?", "commit"))
        self.assertFalse(g.orders("I committed it yesterday", "commit"))

    def test_machine_prompt_grants_nothing(self):
        self.assertFalse(g.orders("<task-notification>commit and push</task-notification>", "commit"))

    def test_git_actions(self):
        self.assertEqual(g.git_actions("git commit -m x && git push origin main"), ["commit", "push"])
        self.assertEqual(g.git_actions("git -C /repo commit -am fix"), ["commit"])
        self.assertEqual(g.git_actions("git status && git log --oneline"), [])


class Hooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        os.makedirs(os.path.join(self.dir, ".troupe"))
        self.env = mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": self.dir})
        self.env.start()
        self.base = {"session_id": "s1", "cwd": self.dir}

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def pretool(self, cmd):
        return run_hook("pretool", dict(self.base, tool_name="Bash", tool_input={"command": cmd}))

    def test_commit_blocked_without_order(self):
        run_hook("prompt", dict(self.base, prompt="fix the bug, don't commit"))
        out = self.pretool("git commit -m fix")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_commit_allowed_when_ordered_push_still_blocked(self):
        ctx = run_hook("prompt", dict(self.base, prompt="Commit it."))
        self.assertIn("commit=yes, push=no", ctx["hookSpecificOutput"]["additionalContext"])
        self.assertIsNone(self.pretool("git commit -m fix"))
        self.assertEqual(self.pretool("git push")["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertTrue(os.path.exists(os.path.join(self.dir, ".troupe", "state", ".gitignore")))

    def test_order_expires_next_message(self):
        run_hook("prompt", dict(self.base, prompt="commit and push"))
        self.assertIsNone(self.pretool("git push"))
        run_hook("prompt", dict(self.base, prompt="now refactor the parser"))
        self.assertEqual(self.pretool("git push")["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_machine_prompt_keeps_human_order(self):
        run_hook("prompt", dict(self.base, prompt="commit it"))
        run_hook("prompt", dict(self.base, prompt="<task-notification>done</task-notification>"))
        self.assertIsNone(self.pretool("git commit -m x"))

    def test_paid_call_asks(self):
        run_hook("prompt", dict(self.base, prompt="go"))
        out = self.pretool("curl https://api.openai.com/v1/chat/completions -d @body.json")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")
        with open(os.path.join(self.dir, "bot.py"), "w") as fh:
            fh.write("from anthropic import Anthropic\n")
        out = self.pretool("python3 bot.py")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assertIsNone(self.pretool("python3 -m py_compile bot.py"))
        self.assertIsNone(self.pretool("ls -la"))

    def test_non_bash_tools_ignored(self):
        self.assertIsNone(run_hook("pretool", dict(self.base, tool_name="Edit", tool_input={})))

    def write_ledger(self, text):
        with open(os.path.join(self.dir, ".troupe", "LEDGER.md"), "w") as fh:
            fh.write(text)

    def test_stop_blocks_on_open_ledger(self):
        self.write_ledger("- [x] build - tests pass\n- [ ] write docs\n")
        out = run_hook("stop", self.base)
        self.assertEqual(out["decision"], "block")
        self.assertIn("write docs", out["reason"])

    def test_stop_loop_breaker(self):
        self.write_ledger("- [ ] write docs\n")
        out = run_hook("stop", dict(self.base, stop_hook_active=True))
        self.assertNotIn("decision", out)
        self.assertIn("systemMessage", out)

    def test_stop_allows_closed_or_missing_ledger(self):
        self.assertIsNone(run_hook("stop", self.base))
        self.write_ledger("- [x] build - ok\n- [~] deploy - waiting on user: credentials\n")
        self.assertIsNone(run_hook("stop", self.base))

    def test_bad_input_fails_open(self):
        out = io.StringIO()
        with redirect_stdout(out), mock.patch("sys.stdin", io.StringIO("not json")):
            self.assertEqual(g.main(["pretool"]), 0)
        self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
