#!/usr/bin/env python3
"""Troupe Lite guard: Claude Code hooks for the safety gates and the ledger.

Usage (hook JSON on stdin):  python3 troupe_guard.py prompt|pretool|stop
  prompt  (UserPromptSubmit) records whether the user's latest message orders a git commit/push, or says yes to it.
  pretool (PreToolUse, Bash and PowerShell) denies git commit/push that was not ordered; asks before obvious paid API calls.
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
    """The hook's JSON. Claude Code writes UTF-8; Windows would hand us an old code page, where a curly quote or an
    emoji makes the text unreadable and the guard would let the command through."""
    try:
        raw = getattr(sys.stdin, "buffer", None)
        data = json.loads(raw.read().decode("utf-8-sig", "replace") if raw else sys.stdin.read())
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


# ---- what the user's message orders. Refusing too much costs one more question; allowing too much costs a push nobody wanted.
_VALUE = r"""(?:"[^"]*"|'[^']*'|[^\s"'])+"""
GIT_ACTION = re.compile(
    r"(?<![\w.-])git(?:\.exe)?[\"']?"                                     # git, git.exe, "C:/Program Files/Git/cmd/git.exe"
    rf"(?:\s+(?:-C|-c|--git-dir|--work-tree|--namespace|--exec-path)[\s=]+{_VALUE}|\s+-{{1,2}}[\w-]+(?:={_VALUE})?)*"
    r"\s+(commit|push)(?![\w-])", re.I)
GH_PUSH = re.compile(r"(?<![\w.-])gh(?:\.exe)?[\"']?\s+repo\s+create\b[^;&|\n]*\s--push\b", re.I)
SHELL_TOOLS = ("Bash", "PowerShell")
NEGATION = (r"(?:\b(?:\w+n't|dont|do\s+not|never|not|skip|avoid|stop)\b(?:[\s,]+[\w']+){0,4}?[\s,]+"
            r"|\b(?:no|without)\b(?:\s+[\w']+){0,3}?\s+)")
_DET = (r"(?:the|a|an|my|your|our|his|her|their|its|last|latest|previous|next|first|each|every|per|one|any|some|another|"
        r"initial|web)")
_NOT_AN_ORDER = re.compile(  # "before you push", "I'll push", "how to push"
    r"(?:^|\s)(?:before|after|until|till|when|while|if|whether|on|at|for|from|by|of|with|how|why|what|which|who|i|we|he|she|"
    r"they|you|i'll|we'll|i'd|will|would|should|might|may|did|does)$")
_ASKED_OF_THE_AGENT = re.compile(r"(?:^|\s)(?:can|could|will|would)\s+you$")
_TO = re.compile(r"(?:^|\s)to$")
_TO_ORDER = re.compile(r"\b(?:want|need|like|ask(?:ed)?|you|remember|ahead|free|time|please)\s+to$")
_OBJECT = re.compile(r"(?:it|them|this|these|those|that|everything|all|both|changes|the|my|your|our)\b"
                     r"(?!\s+(?:\w+\s+)?(?:buttons?|notifications?|limits?|deadline|boundaries)\b)")   # "push the button"
_VERB_FOLLOWS = re.compile(  # what comes after the verb, never after the noun ("push notification", "commit message")
    r"(?:$|[-.,!?;:)\"'`&+/]"
    r"|(?:and|then|now|please|pls|with|when|once|after|if|but|as|directly|straight|again|too|also|first|only|for\s+me|main|"
    r"master|origin|upstream|branch|staged|files?|code|work|tags?)\b"
    r"|to\s+(?:\S+\s+){0,3}?\S*(?:main|master|origin|upstream|remote|repo\w*|git\w*|branch|prod\w*|staging|dev\w*)\b"
    r"|\S*[./_\\]\S*)")
_POLITE_QUESTION = re.compile(r"^(?:(?:ok(?:ay)?|yes|great|nice|cool|and|so|now|then|hey|please)\b[\s,]*)*(?:can|could|will|would)\s+you\b")
_AGREES = re.compile(r"^\W*(?:yes|yep|yeah|yup|sure|ok(?:ay)?|go\s+ahead|go\s+for\s+it|do\s+it|please\s+do|approved?|absolutely|"
                     r"definitely|sounds\s+good|lgtm|proceed|confirm(?:ed)?)\b")
_HOLDS = re.compile(r"\b(?:no|not|never|wait|later|but|except|without|hold|stop|only|instead|first|\w+n't|dont)\b|\?")
_OFFER = re.compile(r"\b(?:want\s+me\s+to|shall\s+i|should\s+i|do\s+you\s+want|would\s+you\s+like|may\s+i|can\s+i|ok(?:ay)?\s+to|"
                    r"ready\s+(?:for\s+me\s+)?to|go\s+ahead\s+and)\b")


def _plain(text):
    return (text or "").replace("\u2019", "'").replace("\u2018", "'").lower()


def _is_verb(sentence, start, end):
    """True where commit/push is something to do ("push it"), not a thing ("a push notification", "the last commit")."""
    before = re.sub(r"(?:\s*\b(?:git|please|pls|also|just|kindly))+$", "", sentence[:start].rstrip())
    after = sentence[end:].lstrip()
    has_object = bool(_OBJECT.match(after))
    if re.search(rf"(?:^|\s){_DET}$", before) or (not has_object and re.search(rf"(?:^|\s){_DET}\s+[\w']+$", before)):
        return False
    if _NOT_AN_ORDER.search(before) and not _ASKED_OF_THE_AGENT.search(before):
        return False
    if _TO.search(before) and not _TO_ORDER.search(before):
        return False
    return has_object or bool(_VERB_FOLLOWS.match(after))


def orders(prompt, word):
    """True when the message orders `word` (commit/push). Nouns, negations and questions do not; "can you push it?" does."""
    if is_machine_prompt(prompt):
        return False
    for sentence in re.split(r"(?<=[.!?;\n])\s+|\n|,\s*(?:but|and then)\s+", _plain(prompt)):
        sentence = sentence.strip()
        if sentence.endswith("?") and (not _POLITE_QUESTION.match(sentence) or re.search(r"\bor\b", sentence)):
            continue
        if re.search(NEGATION + rf"{word}\b", sentence):
            continue
        if any(_is_verb(sentence, m.start(), m.end()) for m in re.finditer(rf"(?<![\w-]){word}(?![\w-])", sentence)):
            return True
    return False


def agrees(prompt):
    """A short yes with nothing held back: "yes", "ok, go ahead". "yes, but wait" and "yes?" are not."""
    text = _plain(prompt).strip()
    return not is_machine_prompt(prompt) and len(text.split()) <= 12 and bool(_AGREES.match(text)) and not _HOLDS.search(text)


def offers(reply, word):
    """True when the agent's message ends by offering `word`: "All green. Shall I commit and push it?"."""
    text = _plain(reply).strip()
    asked = list(re.finditer(r"[^.!?\n]*\?", text))
    if not asked or len(text) - asked[-1].end() > 160:
        return False
    question = asked[-1].group(0)
    return bool(_OFFER.search(question) and re.search(rf"(?<![\w-]){word}(?![\w-])", question)
                and not re.search(r"\bor\b", question) and not re.search(NEGATION + rf"{word}\b", question))


def last_reply(transcript):
    """The agent's latest text in this session's transcript, or ''. Only the end of the file is read."""
    try:
        with open(transcript, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 400_000))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError, ValueError):
        return ""
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        content = (entry.get("message") or {}).get("content")
        text = content if isinstance(content, str) else "\n".join(
            str(part.get("text") or "") for part in content or [] if isinstance(part, dict) and part.get("type") == "text")
        if text.strip():
            return text
    return ""


def ordered(data):
    """What this message allows: {"commit": bool, "push": bool}. It orders it, or says yes to the agent's offer."""
    prompt = data.get("prompt") or ""
    reply = last_reply(data.get("transcript_path")) if agrees(prompt) else ""
    return {word: orders(prompt, word) or offers(reply, word) for word in ("commit", "push")}


def git_actions(cmd):
    """The guarded git actions in a command line, whatever git is called there."""
    found = {m.lower() for m in GIT_ACTION.findall(cmd or "")}
    return sorted(found | ({"push"} if GH_PUSH.search(cmd or "") else set()))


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
        state = {"ts": time.time(), **ordered(data)}
        save_state(data, state)
    yn = lambda b: "yes" if b else "no"
    emit({"hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit",
        "additionalContext": (f"troupe: ledger .troupe/LEDGER.md. User ordered this turn: "
                              f"commit={yn(state.get('commit'))}, push={yn(state.get('push'))}.")}})


def on_pretool(data):
    if data.get("tool_name") not in SHELL_TOOLS:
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
