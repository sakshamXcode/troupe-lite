# Changelog

## 1.0.0 - 2026-12-30
First public version.

- Installs as a Claude Code plugin or with `install.py`, and as a stand-alone skill.
- The commit/push guard understands how people really answer: "yes" to "Shall I push it?" is an order, "add a push notification
  button" is not. It also covers the PowerShell tool, `git.exe`, full paths to git and `gh repo create --push`.
- Tested on Linux, macOS and Windows.
