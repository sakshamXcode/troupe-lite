import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "hooks"))
import troupe_guard as g  # noqa: E402


ORDERS = {
    "commit": [
        "Commit this but don't push.", "now commit", "please commit this", "Looks good, commit it.",
        "commit with message 'fix typo'", "commit src/app.py", "commit everything", "Commit: fix the header",
    ],
    "push": [
        "push it", "commit and push", "can you push it?", "could you please commit and push?", "push", "git push",
        "push to main", "push to the forge repo", "also commit and push the changes for forge in its repo",
        "yes, push it to the forge repo", "yes, make the normal commit and push it", "fix the typo, then push",
        "I want you to push it", "go ahead and push", "No, push it", "run the tests and push when they pass",
        "push main", "push --force to origin", "force push it", "commit + push", "push the changes",
        "you need to push this now",
    ],
}
NO_ORDERS = {
    "commit": [
        "what was the last commit?", "why did my last commit break the build?", "write a commit message",
        "commit messages should be short", "the commit broke the build", "show me the commit history",
        "fix the pre-commit hook", "revert the last commit", "explain what a commit is",
    ],
    "push": [
        "add a push notification button", "implement push notifications", "don\u2019t push yet",
        "don't commit, push or deploy", "do not commit or push", "before you push, run the tests",
        "I'll push it myself", "how to push", "should I push?", "is it ready to push?",
        "make the script push data to the server", "I pushed it already", "did you push?",
        "the push button is broken", "push notifications should work", "can you push or should I?", "no push for now",
        "never push", "users push the button twice", "if the push fails, retry",
    ],
}
GIT = [  # command line, the guarded actions in it
    ("git commit -m x && git push origin main", ["commit", "push"]), ("git -C /repo commit -am fix", ["commit"]),
    ("git status && git log --oneline", []), ("git.exe push", ["push"]), ("GIT PUSH", ["push"]), ("cmd /c git push", ["push"]),
    ('& "C:\\Program Files\\Git\\cmd\\git.exe" push', ["push"]), ("/usr/bin/git push", ["push"]), ("sh -c 'git push'", ["push"]),
    ('git -c user.name="a b" commit -m x', ["commit"]), ("git --no-pager -C 'a b' push", ["push"]),
    ("git stash push", []), ("git commit-tree x", []), ("gh repo create x --source . --push", ["push"]), ("gh repo view", []),
]
OFFERS = [  # what the agent said, what the user answers, whether that orders a push
    ("All tests pass. Shall I commit and push it?", "yes", True), ("Done.\n\nWant me to push this to GitHub?", "ok, go ahead", True),
    ("Want me to push it, or keep it local?", "yes", False), ("Want me to push it?", "yes, but wait for CI", False),
    ("Want me to push it?", "fix the header first", False), ("I pushed nothing. Want me to refactor?", "yes", False),
    ("Shall I leave it without a push?", "yes", False),
]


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


class WhatPeopleSay(unittest.TestCase):
    def test_orders(self):
        for want, rows in ((True, ORDERS), (False, NO_ORDERS)):
            for word, messages in rows.items():
                for message in messages:
                    with self.subTest(message=message, word=word):
                        self.assertEqual(g.orders(message, word), want)

    def test_a_yes_to_an_offer(self):
        for reply, answer, want in OFFERS:
            with self.subTest(reply=reply, answer=answer):
                self.assertEqual(g.agrees(answer) and g.offers(reply, "push"), want)

    def test_git_command_lines(self):
        for cmd, want in GIT:
            with self.subTest(cmd=cmd):
                self.assertEqual(g.git_actions(cmd), want)

    def test_the_offer_is_read_from_the_transcript(self):
        def line(kind, text, **more):
            return json.dumps(dict({"type": kind, "message": {"role": kind, "content": [{"type": "text", "text": text}]}}, **more))
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "t.jsonl")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join([line("user", "fix it"), line("assistant", "Fixed \u2713. Shall I commit it?"),
                                    line("assistant", "Want me to push?", isSidechain=True), "{broken", line("user", "yes")]))
            self.assertEqual(g.ordered({"prompt": "yes", "transcript_path": path}), {"commit": True, "push": False})
            self.assertEqual(g.ordered({"prompt": "no", "transcript_path": path}), {"commit": False, "push": False})
        self.assertEqual(g.ordered({"prompt": "yes", "transcript_path": "/nowhere"}), {"commit": False, "push": False})
        self.assertEqual(g.ordered({"prompt": "yes"}), {"commit": False, "push": False})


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

    def pretool(self, cmd, tool="Bash"):
        return run_hook("pretool", dict(self.base, tool_name=tool, tool_input={"command": cmd}))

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

    def test_powershell_is_guarded_like_bash(self):
        run_hook("prompt", dict(self.base, prompt="fix the bug"))
        self.assertEqual(self.pretool("git push", "PowerShell")["hookSpecificOutput"]["permissionDecision"], "deny")
        out = self.pretool("Invoke-RestMethod https://api.openai.com/v1/chat/completions", "PowerShell")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")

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

    def test_reads_utf8_as_claude_code_sends_it(self):
        """Started as a real program: curly quotes and emoji arrive as raw UTF-8 bytes, also on Windows."""
        guard = os.path.join(ROOT, "hooks", "troupe_guard.py")

        def hook(mode, **data):
            done = subprocess.run([sys.executable, guard, mode], capture_output=True, timeout=30,
                                  input=json.dumps(dict(self.base, **data), ensure_ascii=False).encode("utf-8"))
            self.assertEqual((done.returncode, done.stderr), (0, b""))
            return json.loads(done.stdout) if done.stdout.strip() else None
        for text in ("please don\u2019t push", "looks good \U0001f44d but don\u2019t push"):
            hook("prompt", prompt=text)
            out = hook("pretool", tool_name="Bash", tool_input={"command": "git push  # \u201cship it\u201d"})
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny", text)
        hook("prompt", prompt="push it \U0001f680")
        self.assertIsNone(hook("pretool", tool_name="Bash", tool_input={"command": "git push"}))

    def test_bad_input_fails_open(self):
        out = io.StringIO()
        with redirect_stdout(out), mock.patch("sys.stdin", io.StringIO("not json")):
            self.assertEqual(g.main(["pretool"]), 0)
        self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
