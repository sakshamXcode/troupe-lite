<a href="https://sakshamxcode.github.io"><picture><source media="(max-width: 600px)" srcset="https://raw.githubusercontent.com/sakshamXcode/sakshamXcode/main/assets/troupe-phone.webp"><img src="https://raw.githubusercontent.com/sakshamXcode/sakshamXcode/main/assets/troupe.webp" alt="One planner and a small team of helpers build a job together" width="100%"></picture></a>

# Troupe Lite

[![tests](https://github.com/sakshamXcode/troupe-lite/actions/workflows/tests.yml/badge.svg)](https://github.com/sakshamXcode/troupe-lite/actions/workflows/tests.yml)

A small, cross-OS rules pack that makes an AI coding agent work like a well-run team:
one **orchestrator** plans, builds, tests and reports. It creates **side workers** only when
the work needs them, and each job runs on the **right-sized model**.

It works with Claude Code (rules, subagents and hooks), Codex CLI and Gemini CLI (rules), and with any
model API (as a system prompt). Python 3.8+ standard library only. Linux, macOS and Windows.

## How it works

One job, five roles, and nothing is “done” without proof.

<a href=".github/flow.svg"><picture><source media="(max-width: 600px)" srcset=".github/flow-phone.svg"><img src=".github/flow.svg" width="100%" alt="How Troupe Lite works: Give it a job, then Planner, then Scout, then Builder, then Tester, then Reviewer, then The guard, then You say yes"></picture></a>

<details><summary>The same steps in words, with the files that do them</summary>

1. **Give it a job.** In Claude Code, Codex or Gemini CLI. <sub>you</sub> [`TROUPE.md`](rules/TROUPE.md)
2. **Planner.** Writes a checklist with a proof for each line. <sub>AI</sub> [`planner.md`](.claude/agents/planner.md)
3. **Scout.** Small cheap model, may only read. <sub>AI</sub> [`scout.md`](.claude/agents/scout.md)
4. **Builder.** The smallest change that does the job. <sub>AI</sub> [`builder.md`](.claude/agents/builder.md)
5. **Tester.** Runs it and keeps the result. <sub>check</sub> [`tester.md`](.claude/agents/tester.md) → step 4 (it breaks: fix)
6. **Reviewer.** What was claimed, what is true?. <sub>check</sub> [`reviewer.md`](.claude/agents/reviewer.md)
7. **The guard.** Stops every commit and push you did not order. <sub>Hook</sub> [`troupe_guard.py`](hooks/troupe_guard.py)
8. **You say yes.** Only then it is saved. <sub>you</sub> [`troupe_guard.py`](hooks/troupe_guard.py)

</details>

## The 5-phase flow

| Phase | What happens | Gate |
|---|---|---|
| 1. Plan | Scope (what, where, how it is checked) plus an acceptance checklist in `.troupe/LEDGER.md` | Ask ONE question if unclear. Get a yes for non-trivial work |
| 2. Build | Smallest change that meets the checklist | No side refactors |
| 3. Test the MVP | Run it; keep command + result as evidence | No evidence, not done |
| 4. Set up | Config, env var names, install/run steps | Anyone can run it |
| 5. Create and verify | Finish the full build, recheck, reviewer verdict, honest report | Ledger has no open `- [ ]` |

The full rules are in [`rules/TROUPE.md`](rules/TROUPE.md) (about 3 KB).

## Roles

| Worker | Model (Claude) | Tier | Tools | Used for |
|---|---|---|---|---|
| orchestrator | your main session | any | all | Plans, keeps the ledger, dispatches, reports |
| planner | opus | large | read-only | Options, trade-offs, plan and acceptance checklist |
| scout | haiku | small | read-only | Finding and explaining code, with file:line |
| builder | sonnet | medium | edit + shell | Implementing a scoped change |
| tester | sonnet | medium | edit + shell | Tests and pass/fail evidence |
| reviewer | opus | large | read-only + shell | Judge: claimed vs verified, bug review |

Side workers are spawned only for independent or parallel work, or wide reading. Small jobs
the orchestrator does itself.

## Model routing

Pick the tier by the job, not by the main session's model.

| Tier | Jobs | Claude | OpenAI-style | Gemini-style | Others |
|---|---|---|---|---|---|
| small | lookups, search, extraction, mechanical edits | haiku | mini model | Flash | fast/cheap model |
| medium | most building, tests, routine debugging | sonnet | standard model | Pro | standard model |
| large | cross-system planning, hard debugging, final review | opus | reasoning model | Pro (thinking) | flagship model |

Claude Code reads the `model:` field in `.claude/agents/*.md`. To use other names, edit that field.

## Lessons built into the rules

- A worker's report is a claim, so its key facts are rechecked at the source.
- Every number points to where it came from; without proof it is called an estimate.
- A new checker is tested with a deliberate fault, because one that never fails proves nothing.
- Files are scanned for secrets, names and private paths before they are shared.
- Only programs the agent started are stopped, and staging work is never called live.

## Safety gates

Rules for every tool, enforced by hooks in Claude Code:

- **Commit/push**: allowed only when the user's *latest* message orders it ("commit it", "can you push it?"), or says yes to
  the agent's own offer ("Shall I push it?" "yes"). "Don't push", "what was the last commit?" and "add a push notification button"
  order nothing. The hook denies any other `git commit` / `git push`, in Bash and in PowerShell.
- **Paid calls**: the hook asks before commands that clearly call a paid model API (curl to a known API host,
  Python that imports an LLM SDK). Add your own regexes, one per line, in `.troupe/paid_patterns.txt`.
- **Ledger**: Claude cannot end its turn while `.troupe/LEDGER.md` has open `- [ ]` lines. Close each one
  with evidence (`- [x] ... - <evidence>`) or as `- [~] ... - waiting on user: <what>`. It blocks once
  per turn, then only warns, so it can never loop.
- Rules (all tools): ask before deletes and overwrites, production or shared-DB writes, sending messages, and
  system installs. Never overwrite `.env`; merge into it.

Hook state lives in `<project>/.troupe/state/` (it has its own `.gitignore`). A hook that fails lets the
action through, so it never blocks your session. The guards are a tripwire for the usual commands, not a sandbox: a script that
runs git itself is not seen.

## Install

You need Python 3.8+. Choose **one** of these ways; with two of them every guard would run twice.

### As a Claude Code plugin

```
/plugin marketplace add sakshamXcode/troupe-lite
/plugin install troupe-lite@troupe-lite
```

You get the skill, the five side workers and the guards, and updates through `/plugin`. On Windows the plugin's guards need
[Git for Windows](https://git-scm.com/download/win); without it use the installer below.

### As a skill only

Copy the folder [`skills/troupe-lite`](skills/troupe-lite) to `~/.claude/skills/`. Claude picks it up for work with several steps, or
type `/troupe-lite`. The skill holds the rules; the guards come only with the plugin or the installer.

### With the installer (Claude Code, Codex CLI and Gemini CLI; rules always on)

Get the files with `git clone https://github.com/sakshamXcode/troupe-lite.git`. Run the installer with a Python that will stay installed (not a temporary
virtualenv), because the hooks remember its path.

```bash
# Linux / macOS
python3 install.py --user                 # all your projects
python3 install.py --project ~/code/app   # one project

# Windows (PowerShell or cmd)
py install.py --user
py install.py --project C:\code\app
```

Options: `--claude`, `--codex`, `--gemini` limit what is installed (default: all three).
`--dry-run` shows the plan without writing. `--yes` skips the y/N questions.

The installer shows every change and asks y/N for each one. It:

| What | `--user` | `--project PATH` |
|---|---|---|
| Rules block in | `~/.claude/CLAUDE.md` | `PATH/CLAUDE.md` |
| Side workers | `~/.claude/agents/*.md` | `PATH/.claude/agents/*.md` |
| Guard copy | `~/.claude/hooks/troupe_guard.py` | `PATH/.claude/hooks/troupe_guard.py` |
| 3 hooks merged into | `~/.claude/settings.json` | `PATH/.claude/settings.local.json` |
| Codex rules block | `~/.codex/AGENTS.md` (or `$CODEX_HOME`) | `PATH/AGENTS.md` |
| Gemini rules block | `~/.gemini/GEMINI.md` | `PATH/GEMINI.md` |

- Rules go between `<!-- troupe-lite:start -->` and `<!-- troupe-lite:end -->`; your text outside them is never touched.
- `settings.json` is merged, never replaced. Before any existing file changes, it is backed up as `<file>.bak-YYYYmmdd-HHMMSS`.
- An existing agent file with the same name that the pack did not install is never overwritten.
- Project installs use `settings.local.json` because hook paths are machine-specific. That file is not shared through git.
- Re-running is safe: unchanged items are skipped. Restart Claude Code afterwards.

## Use it

- **Claude Code**: just work. The rules load from CLAUDE.md, and the orchestrator calls `planner`, `scout`,
  `builder`, `tester` and `reviewer` when the work needs them. Check them with `/agents`.
- **Codex CLI / Gemini CLI**: the rules and role cards load from AGENTS.md / GEMINI.md. Where a tool has no
  subagents, the agent plays each role in a separate step at the matching model tier.
- **Any model API**: send [`prompts/SYSTEM_PROMPT.md`](prompts/SYSTEM_PROMPT.md) as the system prompt. For a
  side worker, make another call with the role card from that file as the system prompt, on a model of the
  role's tier.

## Uninstall

```bash
python3 install.py --user --uninstall              # or: --project PATH --uninstall
```

This removes the rules blocks, our hooks, and the agent files and guard copy. A file is removed only
if it still matches what was installed; files you edited are kept and listed. Files and folders the
install created are deleted once they are empty. Your ledger and state in `.troupe/` stay; delete that
folder yourself if you want.

## Develop

```bash
python3 -m unittest discover -s tests     # tests (stdlib)
python3 install.py --render               # after editing rules/ or .claude/agents/, regenerate
                                          # AGENTS.md, GEMINI.md, prompts/SYSTEM_PROMPT.md and the skill
claude plugin validate .                  # after editing .claude-plugin/, hooks/hooks.json or a skill
```

## License

MIT. See [LICENSE](LICENSE).
