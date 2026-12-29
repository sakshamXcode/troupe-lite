import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import install  # noqa: E402

ALL = ["claude", "codex", "gemini"]
USER_SETTINGS = {
    "model": "sonnet",
    "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "my-own-hook.sh"}]}]},
}


def git_bash():
    """Git's own bash.exe, never the one of WSL."""
    folder = os.path.dirname(shutil.which("git") or "")
    for up in ("..", "../.."):
        path = os.path.normpath(os.path.join(folder, up, "bin", "bash.exe"))
        if folder and os.path.isfile(path):
            return path
    return None


def snapshot(folder):
    out = {}
    for base, _, files in os.walk(folder):
        for name in files:
            path = os.path.join(base, name)
            with open(path, encoding="utf-8", newline="") as fh:
                out[os.path.relpath(path, folder)] = fh.read()
    return out


def run(scope, folder, uninstall=False, targets=ALL):
    steps, notes, loc, man = install.plan(scope, targets, home=folder, project=folder, uninstall=uninstall)
    with redirect_stdout(io.StringIO()):
        install.apply(steps, loc, man, uninstall)
    return steps, notes


class Installer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def seed_user(self):
        os.makedirs(os.path.join(self.dir, ".claude"))
        with open(os.path.join(self.dir, ".claude", "settings.json"), "w") as fh:
            json.dump(USER_SETTINGS, fh)
        with open(os.path.join(self.dir, ".claude", "CLAUDE.md"), "w") as fh:
            fh.write("# My rules\n\nBe brief.\n")

    def test_user_merge_idempotent_and_uninstall_clean(self):
        self.seed_user()
        before = snapshot(self.dir)
        run("user", self.dir)
        with open(os.path.join(self.dir, ".claude", "settings.json")) as fh:
            settings = json.load(fh)
        self.assertEqual(settings["model"], "sonnet")
        pre = settings["hooks"]["PreToolUse"]
        self.assertEqual(pre[0]["hooks"][0]["command"], "my-own-hook.sh")
        self.assertEqual(sum("troupe_guard.py" in h["command"] for e in pre for h in e["hooks"]), 1)
        self.assertIn("Stop", settings["hooks"])
        self.assertTrue(os.path.exists(os.path.join(self.dir, ".claude", "agents", "reviewer.md")))
        self.assertTrue(os.path.exists(os.path.join(self.dir, ".codex", "AGENTS.md")))
        with open(os.path.join(self.dir, ".claude", "CLAUDE.md")) as fh:
            claude_md = fh.read()
        self.assertTrue(claude_md.startswith("# My rules\n\nBe brief.\n"))
        self.assertEqual(claude_md.count(install.START), 1)
        self.assertTrue(any(".bak-" in name for name in os.listdir(os.path.join(self.dir, ".claude"))))

        steps, _ = run("user", self.dir)  # second run: nothing to do
        self.assertEqual(steps, [])

        run("user", self.dir, uninstall=True)
        after = {k: v for k, v in snapshot(self.dir).items() if ".bak-" not in k}
        self.assertEqual(after.keys(), before.keys())
        self.assertEqual(after[os.path.join(".claude", "CLAUDE.md")], before[os.path.join(".claude", "CLAUDE.md")])
        self.assertEqual(json.loads(after[os.path.join(".claude", "settings.json")]), USER_SETTINGS)
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".codex")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".claude", "agents")))

    def test_project_install_uninstall_leaves_nothing(self):
        run("project", self.dir)
        self.assertTrue(os.path.exists(os.path.join(self.dir, ".claude", "settings.local.json")))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "GEMINI.md")))
        run("project", self.dir, uninstall=True)
        self.assertEqual(os.listdir(self.dir), [])

    def test_never_overwrites_foreign_agent_and_keeps_edited_files(self):
        agents = os.path.join(self.dir, ".claude", "agents")
        os.makedirs(agents)
        with open(os.path.join(agents, "builder.md"), "w") as fh:
            fh.write("my own builder\n")
        _, notes = run("project", self.dir, targets=["claude"])
        with open(os.path.join(agents, "builder.md")) as fh:
            self.assertEqual(fh.read(), "my own builder\n")
        self.assertTrue(any("not ours" in n for n in notes))
        with open(os.path.join(agents, "scout.md"), "a") as fh:
            fh.write("my tweak\n")
        _, notes = run("project", self.dir, uninstall=True, targets=["claude"])
        self.assertTrue(os.path.exists(os.path.join(agents, "scout.md")))
        self.assertTrue(os.path.exists(os.path.join(agents, "builder.md")))
        self.assertFalse(os.path.exists(os.path.join(agents, "planner.md")))

    def test_an_older_install_gets_the_powershell_guard(self):
        ours = {"type": "command", "command": "python troupe_guard.py pretool"}
        mine = {"type": "command", "command": "my-own-hook.sh"}
        alone = install.merge_hooks({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [dict(ours)]}]}}, "/g/troupe_guard.py")
        self.assertEqual([e["matcher"] for e in alone["hooks"]["PreToolUse"]], ["Bash|PowerShell"])
        shared = install.merge_hooks({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [mine, dict(ours)]}]}}, "/g/troupe_guard.py")
        self.assertEqual([(e["matcher"], len(e["hooks"])) for e in shared["hooks"]["PreToolUse"]], [("Bash", 1), ("Bash|PowerShell", 1)])
        self.assertEqual(shared["hooks"]["PreToolUse"][0]["hooks"], [mine])
        self.assertEqual(install.merge_hooks(json.loads(json.dumps(shared)), "/g/troupe_guard.py"), shared)

    def test_plugin_files_match_the_installer(self):
        def load(*parts):
            with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
                return json.load(fh)
        plugin, market, hooks = load(".claude-plugin", "plugin.json"), load(".claude-plugin", "marketplace.json"), load("hooks", "hooks.json")
        self.assertEqual(market["plugins"][0]["name"], plugin["name"])
        self.assertEqual(sorted(os.path.basename(a) for a in plugin["agents"]), [os.path.basename(a) for a in install.agent_files()])
        self.assertEqual([(event, entry.get("matcher")) for event, entries in hooks["hooks"].items() for entry in entries],
                         [(event, matcher) for event, matcher, _ in install.HOOKS])
        for (_, _, mode), entries in zip(install.HOOKS, hooks["hooks"].values()):
            self.assertTrue(entries[0]["hooks"][0]["command"].endswith(f'troupe_guard.py" {mode}'))
        with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as fh:
            self.assertIn(f"## {install.version()} ", fh.read())

    def test_invalid_settings_json_is_left_alone(self):
        os.makedirs(os.path.join(self.dir, ".claude"))
        path = os.path.join(self.dir, ".claude", "settings.local.json")
        with open(path, "w") as fh:
            fh.write("{ broken")
        steps, notes = run("project", self.dir, targets=["claude"])
        with open(path) as fh:
            self.assertEqual(fh.read(), "{ broken")
        self.assertTrue(any("not valid JSON" in n for n in notes))

    def test_crlf_block_round_trip(self):
        text = "line one\r\nline two\r\n"
        added = install.upsert_block(text, "rules\nhere")
        self.assertNotIn("\r\r", added)
        self.assertEqual(install.upsert_block(added, "rules\nhere"), added)
        self.assertEqual(install.strip_block(added), text)

    @unittest.skipUnless(os.name == "nt", "the two shells Claude Code uses on Windows")
    def test_the_windows_command_runs_in_both_shells(self):
        """PowerShell only prints a line that starts with a quote; without Git Bash it is the shell for hooks."""
        guard = os.path.join(ROOT, "hooks", "troupe_guard.py")
        cmd = install.hook_command(sys.executable, guard, "pretool")
        self.assertFalse(cmd.startswith('"'), cmd)
        with tempfile.TemporaryDirectory() as tmp:
            data = json.dumps({"session_id": "s", "cwd": tmp, "tool_name": "PowerShell", "tool_input": {"command": "git push"}}).encode()
            shells = [["powershell", "-NoProfile", "-Command", cmd]] + ([[git_bash(), "-c", cmd]] if git_bash() else [])
            for shell in shells:
                done = subprocess.run(shell, input=data, capture_output=True, timeout=60)
                self.assertIn(b'"deny"', done.stdout, (shell[0], done.stderr))

    def test_windows_hook_command_quoting(self):
        cmd = install.hook_command(r"C:\Program Files\Python312\python.exe",
                                   r"C:\Users\Jo Doe\.claude\hooks\troupe_guard.py", "stop", windows=True)
        # quoted only because this folder does not exist here; a real one gets its short name, C:/PROGRA~1/...
        self.assertEqual(cmd, '"C:/Program Files/Python312/python.exe" "C:/Users/Jo Doe/.claude/hooks/troupe_guard.py" stop')
        posix = install.hook_command("/usr/bin/python3", "/home/a b/.claude/hooks/troupe_guard.py", "prompt", windows=False)
        self.assertEqual(posix, '"/usr/bin/python3" "/home/a b/.claude/hooks/troupe_guard.py" prompt')

    def test_generated_files_are_current(self):
        for rel, text in install.rendered().items():
            with open(os.path.join(ROOT, rel), encoding="utf-8", newline="") as fh:
                self.assertEqual(fh.read(), text, f"{rel} is stale: run python install.py --render")

    def test_rules_stay_small(self):
        self.assertLess(os.path.getsize(os.path.join(ROOT, "rules", "TROUPE.md")), 3300)


if __name__ == "__main__":
    unittest.main()
