#!/usr/bin/env python3
"""Troupe Lite guard: Claude Code hooks for the safety gates and the ledger.

Usage (hook JSON on stdin):  python3 troupe_guard.py prompt|pretool|stop
  prompt  (UserPromptSubmit) records whether the user's latest message orders a git commit/push.
  pretool (PreToolUse, Bash)  denies git commit/push that was not ordered; asks before obvious paid API calls.
  stop    (Stop)              blocks ending the turn while .troupe/LEDGER.md has open "- [ ]" lines.
State lives in <project>/.troupe/state/<session>.json. Stdlib only, any OS.
A broken guard must never wedge the session: every error exits 0 (fail open).
"""
import json
import os
import re
import shlex
import sys
import time

NEGATION = r"\b(?:don'?t|do\s+not|never|no|without|not|skip|avoid)\b(?:\s+\w+){0,3}?\s+"
GIT_ACTION = re.compile(r"\bgit\b(?:\s+-\S+(?:\s+(?!commit\b|push\b)[^\s-]\S*)?)*\s+(commit|push)\b")
MACHINE_PROMPT = re.compile(
    r"<agent-message\b|<task-notification\b|\[SYSTEM NOTIFICATION|^Stop hook feedback|"
    r"Another Claude session sent a message", re.I | re.M)
PAID_HOSTS = re.compile(
    r"api\.openai\.com|api\.anthropic\.com|generativelanguage\.googleapis\.com|aiplatform\.googleapis\.com|"
    r"api\.mistral\.ai|api\.groq\.com|api\.together\.xyz|openrouter\.ai/api|api\.cohere\.|api\.perplexity\.ai|"
    r"api\.x\.ai|api\.deepseek\.com|openai\.azure\.com|bedrock-runtime\.", re.I)
LLM_IMPORT = re.compile(
    r"^\s*(?:from|import)\s+(?:openai|anthropic|google\.genai|google\.generativeai|litellm|"
    r"langchain\w*|cohere|mistralai|groq|together)\b|\b(?:Async)?(?:OpenAI|Anthropic)\s*\(", re.M)
PY_RUNNER = re.compile(r"(?:^|[\s;&|(])(?:\S*[/\\])?(?:python[\d.]*|py)(?:\.exe)?\b", re.I)
OPEN_ITEM = re.compile(r"^\s*[-*]\s*\[ \]")


# ---------------------------------------------------------------- helpers
def read_input():
    try:
        data = json.load(sys.stdin)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n")


def project_root(data):
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env and os.path.isdir(env):
        return env
    start = os.path.abspath(data.get("cwd") or os.getcwd())
    here = start
    while True:
        if os.path.isdir(os.path.join(here, ".troupe")) or os.path.exists(os.path.join(here, ".git")):
            return here
        parent = os.path.dirname(here)
        if parent == here:
            return start
        here = parent


def state_dir(data):
    return os.path.join(project_root(data), ".troupe", "state")


def state_file(data):
    sid = re.sub(r"[^\w.-]", "_", str(data.get("session_id") or "unknown"))
    return os.path.join(state_dir(data), sid + ".json")


def ledger_file(data):
    return os.path.join(project_root(data), ".troupe", "LEDGER.md")


def load_state(data):
    path = state_file(data)
    if not os.path.exists(path):
        # Subagent tool calls may carry another session id: fall back to the newest state file.
        folder = state_dir(data)
        files = [os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".json")] \
            if os.path.isdir(folder) else []
        if not files:
            return {}
        path = max(files, key=os.path.getmtime)
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def save_state(data, state):
    folder = state_dir(data)
    os.makedirs(folder, exist_ok=True)
    ignore = os.path.join(folder, ".gitignore")
    if not os.path.exists(ignore):  # keep session state out of git
        with open(ignore, "w", encoding="utf-8") as fh:
            fh.write("*\n")
    with open(state_file(data), "w", encoding="utf-8") as fh:
        json.dump(state, fh)


# ---------------------------------------------------------------- decisions (pure, tested)
def is_machine_prompt(prompt):
    """Subagent hand-backs, notifications and hook feedback carry no user authority."""
    return bool(MACHINE_PROMPT.search(prompt or ""))


def orders(prompt, word):
    """True when the message orders `word` (commit/push). Questions and negations do not count."""
    if is_machine_prompt(prompt):
        return False
    for sentence in re.split(r"(?<=[.!?;\n])\s*|,\s*(?:but|and then)\s+", (prompt or "").lower()):
        if not re.search(rf"\b{word}\b", sentence) or sentence.rstrip().endswith("?"):
            continue
        if not re.search(NEGATION + rf"{word}\b", sentence):
            return True
    return False


def git_actions(cmd):
    return sorted(set(GIT_ACTION.findall(cmd or "")))


def _script_calls_llm(path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            return bool(LLM_IMPORT.search(fh.read(400_000)))
    except Exception:
        return False


def paid_reason(cmd, cwd, extra_patterns=()):
    """Why `cmd` looks like a paid model/API call, or None."""
    for pat in extra_patterns:
        if pat.search(cmd):
            return f"matches the paid pattern {pat.pattern!r}"
    if re.search(r"\b(?:curl|wget|http|https|Invoke-RestMethod|Invoke-WebRequest|iwr|irm)\b", cmd, re.I) \
            and PAID_HOSTS.search(cmd):
        return "calls a paid model API endpoint"
    if not PY_RUNNER.search(cmd) or re.search(r"-m\s+(?:py_compile|compileall|pip|venv|json\.tool)\b", cmd):
        return None
    inline = re.search(r"\s-c\s+(['\"])(.*?)\1", cmd, re.S)
    if inline and LLM_IMPORT.search(inline.group(2).replace(";", "\n")):
        return "runs inline Python that imports an LLM SDK"
    try:
        tokens = shlex.split(cmd, posix=os.name != "nt")
    except ValueError:
        tokens = cmd.split()
    for tok in tokens:
        tok = tok.strip("'\"")
        if tok.endswith(".py") and "test" not in os.path.basename(tok).lower():
            path = tok if os.path.isabs(tok) else os.path.join(cwd, tok)
            if _script_calls_llm(path):
                return f"runs {tok}, which imports an LLM SDK"
    return None


def extra_paid_patterns(root):
    """Optional project patterns: one regex per line in .troupe/paid_patterns.txt."""
    out = []
    try:
        with open(os.path.join(root, ".troupe", "paid_patterns.txt"), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#"):
                    try:
                        out.append(re.compile(line, re.I))
                    except re.error:
                        pass
    except OSError:
        pass
    return out


def open_ledger_items(path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            return [line.strip() for line in fh if OPEN_ITEM.match(line)]
    except OSError:
        return []


# ---------------------------------------------------------------- hook handlers
def on_prompt(data):
    prompt = data.get("prompt") or ""
    if is_machine_prompt(prompt):
        state = load_state(data)  # neither grants nor revokes: keep the human's last order
    else:
        state = {"ts": time.time(), "commit": orders(prompt, "commit"), "push": orders(prompt, "push")}
        save_state(data, state)
    yn = lambda b: "yes" if b else "no"
    emit({"hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit",
        "additionalContext": (f"troupe: ledger .troupe/LEDGER.md. User ordered this turn: "
                              f"commit={yn(state.get('commit'))}, push={yn(state.get('push'))}.")}})


def on_pretool(data):
    if data.get("tool_name") != "Bash":
        return
    cmd = (data.get("tool_input") or {}).get("command") or ""
    state = load_state(data)
    for action in git_actions(cmd):
        if not state.get(action):
            emit({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": (
                    f"troupe: the user's latest message did not order a git {action}. "
                    f"Do not {action}; say it is ready and wait for the order.")}})
            return
    root = project_root(data)
    reason = paid_reason(cmd, data.get("cwd") or root, extra_paid_patterns(root))
    if reason:
        emit({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "ask",
            "permissionDecisionReason": f"troupe paid gate: this command {reason} and may spend money."}})


def on_stop(data):
    path = ledger_file(data)
    items = open_ledger_items(path)
    if not items:
        return
    listing = "\n".join(items[:10])
    if data.get("stop_hook_active"):  # loop-breaker: we already blocked once this turn
        emit({"systemMessage": f"troupe: ledger still has {len(items)} open item(s):\n{listing}"})
        return
    emit({"decision": "block", "reason": (
        f"Ledger .troupe/LEDGER.md has {len(items)} open item(s):\n{listing}\n"
        "Finish them, or close each with evidence ('- [x] item - evidence') or "
        "'- [~] item - waiting on user: <what>', then tell the user.")})


HANDLERS = {"prompt": on_prompt, "pretool": on_pretool, "stop": on_stop}


def main(argv):
    try:
        handler = HANDLERS.get(argv[0] if argv else "")
        if handler:
            handler(read_input())
    except Exception as exc:  # fail open
        sys.stderr.write(f"troupe guard error: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
