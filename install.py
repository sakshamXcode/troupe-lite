#!/usr/bin/env python3
"""Troupe Lite installer. Stdlib only; Linux, macOS and Windows.

  python install.py [--project PATH | --user] [--claude] [--codex] [--gemini]
                    [--uninstall] [--yes] [--dry-run]
  python install.py --render        # regenerate AGENTS.md, GEMINI.md, prompts/SYSTEM_PROMPT.md and skills/

Interactive by default: shows each change and asks y/N. Existing files are backed up
(<file>.bak-YYYYmmdd-HHMMSS) before they change; settings.json hooks are merged, never replaced;
rules go between markers. Uninstall removes only what the install added.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import sys
import time

PACK = os.path.dirname(os.path.abspath(__file__))
START = "<!-- troupe-lite:start -->"
END = "<!-- troupe-lite:end -->"
GUARD_NAME = "troupe_guard.py"
HOOKS = (("UserPromptSubmit", None, "prompt"), ("PreToolUse", "Bash|PowerShell", "pretool"), ("Stop", None, "stop"))
TIERS = {"haiku": "small", "sonnet": "medium", "opus": "large"}
SKILL_DESCRIPTION = (
    "Run multi-step coding work like a small team - plan with an acceptance ledger, build, test with evidence, have the claims "
    "reviewed, and commit or push only when ordered. Use for features, refactors, migrations, bug hunts and any work with several "
    "steps or files, or when the user asks for a plan, parallel workers or a check of what was really done. Not for quick questions "
    "or one-line edits.")


# ---------------------------------------------------------------- small file helpers
def read(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp-troupe"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    os.replace(tmp, path)


def version():
    return json.loads(read(os.path.join(PACK, ".claude-plugin", "plugin.json")))["version"]


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def backup(path):
    if os.path.exists(path):
        dst = f"{path}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(path, dst)
        return dst
    return None


# ---------------------------------------------------------------- rendering (one source of rules)
def parse_agent(path):
    text = read(path).replace("\r\n", "\n")
    _, fm, body = text.split("---\n", 2)
    meta = dict(line.split(":", 1) for line in fm.strip().splitlines() if ":" in line)
    return {k.strip(): v.strip() for k, v in meta.items()}, body.strip()


def agent_files():
    return sorted(glob.glob(os.path.join(PACK, ".claude", "agents", "*.md")))


def roles_section():
    lines = ["## Side worker roles",
             "Tools without native subagents: play the role in a fresh context or session, at its tier.", ""]
    for path in agent_files():
        meta, body = parse_agent(path)
        tier = TIERS.get(meta.get("model", ""), "medium")
        lines += [f"### {meta['name']} ({tier} tier, Claude: {meta.get('model')})",
                  f"When: {meta.get('description', '')}", "", body, ""]
    return "\n".join(lines).rstrip() + "\n"


def rules_text():
    return read(os.path.join(PACK, "rules", "TROUPE.md")).replace("\r\n", "\n").rstrip() + "\n"


def rendered():
    """Generated files: name -> content. The same rules for every tool."""
    note = "<!-- Generated from rules/TROUPE.md and .claude/agents/ by `python install.py --render`. -->\n\n"
    full = rules_text() + "\n" + roles_section()
    skill = f"""---
name: troupe-lite
description: {SKILL_DESCRIPTION}
---
<!-- Generated from rules/TROUPE.md by `python install.py --render`. -->

"""
    helpers = ("\n## Finding the side workers\n"
               "Use the agents `planner`, `scout`, `builder`, `tester` and `reviewer` when they are installed (from the plugin they are "
               "called `troupe-lite:planner` and so on). If they are not, give a general worker the matching card from "
               "[roles.md](roles.md) and run it on the model of its tier.\n")
    api = ("You are an AI coding agent working under the rules below. If you cannot create side workers, "
           "do their jobs yourself in clearly separated steps, using the same checks.\n\n")
    return {"AGENTS.md": note + full, "GEMINI.md": note + full,
            os.path.join("prompts", "SYSTEM_PROMPT.md"): note + api + full,
            os.path.join("skills", "troupe-lite", "SKILL.md"): skill + rules_text() + helpers,
            os.path.join("skills", "troupe-lite", "roles.md"): note + roles_section()}


def render(out=print):
    for rel, text in rendered().items():
        write(os.path.join(PACK, rel), text)
        out(f"wrote {rel} ({len(text.encode('utf-8'))} bytes)")


# ---------------------------------------------------------------- marker blocks
def upsert_block(text, content):
    nl = "\r\n" if "\r\n" in text else "\n"
    block = f"{START}\n{content.rstrip()}\n{END}".replace("\n", nl)
    a = text.find(START)
    b = text.find(END, a) if a != -1 else -1
    if a != -1 and b != -1:
        return text[:a] + block + text[b + len(END):]
    sep = "" if not text or text.endswith(nl + nl) else (nl if text.endswith("\n") else nl + nl)
    return text + sep + block + nl


def strip_block(text):
    a = text.find(START)
    b = text.find(END, a) if a != -1 else -1
    if a == -1 or b == -1:
        return text
    end = b + len(END)
    while text[end:end + 1] in ("\r", "\n"):
        end += 1
    head = text[:a].rstrip("\r\n")
    nl = "\r\n" if "\r\n" in text else "\n"
    return (head + nl if head else "") + text[end:]


# ---------------------------------------------------------------- settings.json hooks
def hook_command(python, script, mode, windows=None):
    """Absolute command for the shell Claude Code uses: sh, on Windows Git Bash, or PowerShell when Git Bash is missing.
    PowerShell only prints a line that starts with a quote, so on Windows the program stands there without quotes."""
    windows = os.name == "nt" if windows is None else windows
    if not windows:
        return f'"{python}" "{script}" {mode}'
    return f'{bare_program(python)} "{script.replace(chr(92), "/")}" {mode}'


def bare_program(path):
    """A Windows program path that needs no quotes: "C:/Program Files/x.exe" becomes "C:/PROGRA~1/x.exe". Quoted when
    Windows keeps no short names on that drive."""
    odd = re.compile(r"[^\w:./~+-]")
    if odd.search(path.replace("\\", "/")):
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(1024)
            if 0 < ctypes.windll.kernel32.GetShortPathNameW(path, buf, 1024) < 1024:
                path = buf.value
        except (AttributeError, OSError):       # not really Windows (tests)
            pass
    path = path.replace("\\", "/")
    return f'"{path}"' if odd.search(path) else path


def _ours(hook):
    return isinstance(hook, dict) and GUARD_NAME in str(hook.get("command", ""))


def merge_hooks(data, guard_path, python=None, windows=None):
    """Add or refresh our three hooks in a settings dict; leave every other hook untouched."""
    python = python or sys.executable
    hooks = data.setdefault("hooks", {})
    for event, matcher, mode in HOOKS:
        cmd = hook_command(python, guard_path, mode, windows)
        entries = hooks.setdefault(event, [])
        found = False
        for entry in entries:
            inside = (entry.get("hooks") or []) if isinstance(entry, dict) else []
            if any(_ours(h) for h in inside) and entry.get("matcher") != matcher:  # installed by an older version
                if all(_ours(h) for h in inside):
                    entry["matcher"] = matcher
                else:                                       # shared with a hook of the user: leave theirs, add ours anew
                    entry["hooks"] = inside = [h for h in inside if not _ours(h)]
            for hook in inside:
                if _ours(hook):
                    hook["command"], found = cmd, True
        if not found:
            entry = {"hooks": [{"type": "command", "command": cmd}]}
            if matcher:
                entry = {"matcher": matcher, **entry}
            entries.append(entry)
    return data


def remove_hooks(data):
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return data
    for event in list(hooks):
        kept = []
        for entry in hooks[event] if isinstance(hooks[event], list) else []:
            if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
                entry["hooks"] = [h for h in entry["hooks"] if not _ours(h)]
                if not entry["hooks"]:
                    continue
            kept.append(entry)
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if not hooks:
        del data["hooks"]
    return data


def dump_json(data):
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------- locations
def locations(scope, home, project):
    if scope == "user":
        claude = os.path.join(home, ".claude")
        codex = os.environ.get("CODEX_HOME") or os.path.join(home, ".codex")
        return {"claude_md": os.path.join(claude, "CLAUDE.md"),
                "settings": os.path.join(claude, "settings.json"),
                "agents": os.path.join(claude, "agents"),
                "guard": os.path.join(claude, "hooks", GUARD_NAME),
                "codex_md": os.path.join(codex, "AGENTS.md"),
                "gemini_md": os.path.join(home, ".gemini", "GEMINI.md"),
                "manifest": os.path.join(claude, "troupe-lite.json")}
    p = os.path.abspath(project)
    return {"claude_md": os.path.join(p, "CLAUDE.md"),
            # settings.local.json: hook paths are machine-specific, and it is not shared via git
            "settings": os.path.join(p, ".claude", "settings.local.json"),
            "agents": os.path.join(p, ".claude", "agents"),
            "guard": os.path.join(p, ".claude", "hooks", GUARD_NAME),
            "codex_md": os.path.join(p, "AGENTS.md"),
            "gemini_md": os.path.join(p, "GEMINI.md"),
            "manifest": os.path.join(p, ".troupe", "install.json")}


def load_manifest(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {"files": {}, "created": [], "dirs": []}


# ---------------------------------------------------------------- planning
class Step:
    """One change: a description, the new text for a path (None = delete), and manifest bookkeeping."""

    def __init__(self, desc, path, new_text, own=None):
        self.desc, self.path, self.new_text, self.own = desc, path, new_text, own


def _block_step(label, path, content, uninstall):
    old = read(path) if os.path.exists(path) else ""
    new = strip_block(old) if uninstall else upsert_block(old, content)
    if new == old:
        return None
    if uninstall:
        return Step(f"remove the Troupe Lite rules block from {path}", path, new)
    verb = "update" if START in old else ("append" if old else "create")
    return Step(f"{verb} the Troupe Lite rules block in {path} ({len(content.encode('utf-8'))} bytes)", path, new)


def plan(scope, targets, home=None, project=".", uninstall=False, python=None, windows=None):
    """Return (steps, notes). Nothing is written here."""
    home = home or os.path.expanduser("~")
    loc = locations(scope, home, project)
    man = load_manifest(loc["manifest"])
    steps, notes = [], []
    gen = rendered()

    if "claude" in targets:
        step = _block_step("CLAUDE.md", loc["claude_md"], rules_text(), uninstall)
        steps += [step] if step else []
        # side-worker agent files + guard copy: only files we own are ever replaced or removed
        files = [(p, os.path.join(loc["agents"], os.path.basename(p))) for p in agent_files()]
        files.append((os.path.join(PACK, "hooks", GUARD_NAME), loc["guard"]))
        for src, dst in files:
            text = read(src)
            mine = man["files"].get(dst)
            exists = os.path.exists(dst)
            current = read(dst) if exists else None
            if uninstall:
                if exists and mine and sha(current) == mine:
                    steps.append(Step(f"delete {dst}", dst, None, own="drop"))
                elif exists and mine:
                    notes.append(f"kept {dst}: changed since install")
            elif not exists or (mine and sha(current) == mine and current != text):
                steps.append(Step(f"{'update' if exists else 'create'} {dst}", dst, text, own="add"))
            elif current != text and not mine:
                notes.append(f"skipped {dst}: a different file with that name exists (not ours)")
            elif current != text:
                notes.append(f"skipped {dst}: changed since install")
        # settings hooks
        sp = loc["settings"]
        try:
            data = json.loads(read(sp)) if os.path.exists(sp) else {}
        except ValueError:
            notes.append(f"skipped {sp}: not valid JSON; add the hooks by hand (see README)")
            data = None
        if isinstance(data, dict):
            before = dump_json(data)
            after = dump_json(remove_hooks(data) if uninstall else merge_hooks(data, loc["guard"], python, windows))
            if uninstall and after == "{}\n" and sp in man.get("created", []):
                steps.append(Step(f"delete {sp} (created by the install, now empty)", sp, None))
            elif after != before:
                what = "remove Troupe Lite hooks from" if uninstall else "merge 3 hooks (prompt, pretool, stop) into"
                steps.append(Step(f"{what} {sp}", sp, after))

    for target, key, name in (("codex", "codex_md", "AGENTS.md"), ("gemini", "gemini_md", "GEMINI.md")):
        if target in targets:
            body = gen[name].split("\n\n", 1)[1]  # drop the generator note
            step = _block_step(name, loc[key], body, uninstall)
            steps += [step] if step else []

    if uninstall:  # files the install created that are now empty: remove them too
        for step in steps:
            if step.new_text is not None and not step.new_text.strip() and step.path in man.get("created", []):
                step.new_text, step.desc = None, f"delete {step.path} (created by the install, now empty)"
    return steps, notes, loc, man


def apply(steps, loc, man, uninstall, out=print):
    man.setdefault("dirs", [])
    for step in steps:
        existed = os.path.exists(step.path)
        ours_only = step.own is not None or (step.new_text is None and step.path in man["created"])
        if existed and not ours_only:  # files holding only our content need no backup
            bak = backup(step.path)
            if bak:
                out(f"  backup: {bak}")
        if step.new_text is None:
            if existed:
                os.remove(step.path)
            man["files"].pop(step.path, None)
            if step.path in man["created"]:
                man["created"].remove(step.path)
        else:
            _write_tracked(step.path, step.new_text, man)
            if not existed and step.path not in man["created"]:
                man["created"].append(step.path)
            if step.own == "add":
                man["files"][step.path] = sha(step.new_text)
        out(f"  done: {step.desc}")
    mp = loc["manifest"]
    if uninstall and not man["files"]:  # nothing of ours is left: drop the manifest and empty folders we made
        if os.path.exists(mp):
            os.remove(mp)
        for d in sorted(man.get("dirs", []), key=len, reverse=True):
            if os.path.isdir(d) and not os.listdir(d):
                os.rmdir(d)
    elif steps:
        _write_tracked(mp, dump_json(man), man)
        write(mp, dump_json(man))  # again, so the manifest lists its own folder


def _write_tracked(path, text, man):
    """Write a file and remember the folders that had to be created for it."""
    parent, missing = os.path.dirname(path), []
    while parent and not os.path.exists(parent):
        missing.append(parent)
        parent = os.path.dirname(parent)
    write(path, text)
    dirs = man.setdefault("dirs", [])
    dirs.extend(d for d in missing if d not in dirs)


# ---------------------------------------------------------------- CLI
def ask(question, assume_yes):
    if assume_yes:
        return True
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def main(argv=None):
    ap = argparse.ArgumentParser(description="Install Troupe Lite rules, side workers and hooks.")
    where = ap.add_mutually_exclusive_group()
    where.add_argument("--project", metavar="PATH", help="install into one project folder")
    where.add_argument("--user", action="store_true", help="install for your user (all projects)")
    for t in ("claude", "codex", "gemini"):
        ap.add_argument(f"--{t}", action="store_true", help=f"only the {t.title()} parts (default: all three)")
    ap.add_argument("--uninstall", action="store_true", help="remove only what the install added")
    ap.add_argument("--yes", action="store_true", help="do not ask; accept every change")
    ap.add_argument("--dry-run", action="store_true", help="show the changes, write nothing")
    ap.add_argument("--render", action="store_true", help="regenerate AGENTS.md, GEMINI.md, SYSTEM_PROMPT.md and the skill")
    ap.add_argument("--version", action="version", version=f"Troupe Lite {version()}")
    args = ap.parse_args(argv)

    if args.render:
        render()
        return 0
    if args.user:
        scope, project = "user", "."
    elif args.project:
        scope, project = "project", args.project
    elif args.yes or args.dry_run:
        ap.error("choose --user or --project PATH")
    else:
        choice = input("Install for (u)ser = all projects, or (p)roject = one folder? [u/p] ").strip().lower()
        scope = "user" if choice.startswith("u") else "project"
        project = "."
        if scope == "project":
            project = input(f"Project folder [{os.getcwd()}]: ").strip() or os.getcwd()
    if scope == "project" and not os.path.isdir(project):
        print(f"No such folder: {project}")
        return 1
    targets = [t for t in ("claude", "codex", "gemini") if getattr(args, t)] or ["claude", "codex", "gemini"]

    steps, notes, loc, man = plan(scope, targets, project=project, uninstall=args.uninstall)
    action = "Uninstall" if args.uninstall else "Install"
    print(f"Troupe Lite {action.lower()} ({scope}{': ' + os.path.abspath(project) if scope == 'project' else ''})"
          f" for {', '.join(targets)}")
    for n in notes:
        print(f"  note: {n}")
    if not steps:
        print("Nothing to change.")
        return 0
    if args.dry_run:
        for s in steps:
            print(f"  would {s.desc}")
        return 0
    chosen = [s for s in steps if ask(f"- {s.desc}?", args.yes)]
    if not chosen:
        print("Nothing changed.")
        return 0
    apply(chosen, loc, man, args.uninstall)
    if not args.uninstall and "claude" in targets:
        print("Restart Claude Code to load the hooks and side workers.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
