---
name: codemap
description: "Interactive plain-English map of a codebase (features, files, functions, calls, issues, flows, git changes). graphify parses the code and the map refreshes itself with no AI; AI only adds short notes. Use when the user says codemap, map/visualize/explain this codebase, update the map, what did the AI change, or wants to understand AI-written code. If codemap/CODEMAP.md exists, read it before exploring the code."
version: 0.1.0
license: MIT
platforms: [linux, macos]
metadata:
  hermes:
    tags: [codebase, map, graphify, git, visualization]
    related_skills: [graphify]
---

# Codemap

Turns a git repo into one interactive page: **Features → Files → Functions**, with what each piece does, what it
calls and what calls it, a Flows tab, an Issues tab and a Changes tab (git diff since the last map).

The split that keeps tokens low:
- **Free, automatic (no AI):** graphify parses functions and calls. Git supplies the changes and history. The code's own
  doc comments become descriptions, and folders become features. The agent hooks refresh this after every turn.
- **AI, only when asked:** one-line notes for files that changed, plus features, flows and issues.

## Script

`SCRIPT` = `scripts/codemap.py` in this skill's folder:
- Claude Code: `~/.claude/skills/codemap/scripts/codemap.py`
- Codex / DeepSeek Harness: `~/.agents/skills/codemap/scripts/codemap.py`
- Hermes: `~/.hermes/skills/codemap/scripts/codemap.py`
- Antigravity: `~/.gemini/config/skills/codemap/scripts/codemap.py`

Run `python3 SCRIPT <command>` from inside the repo. It needs git and graphify (`uv tool install graphifyy`), and
switches to graphify's own Python by itself.

| Command | What it does | AI? |
|---|---|---|
| `scan [PATH ...]` | Parse the code and start a new "changed since" baseline. Writes `codemap/todo.txt` | no |
| `build` | Merge `codemap/notes/*.json` and write `index.html` and `CODEMAP.md` | no |
| `auto` | Refresh only if code changed (the hooks call this). Does nothing in repos without `codemap/` | no |
| `serve [--port 8765]` | Live map on `http://127.0.0.1:8765`, rebuilt whenever code changes | no |

## What to do

| User says | Do |
|---|---|
| "map this codebase" / "codemap" (first time) | `scan` then `build`. Then a **describe pass** limited to features plus file summaries. Then `build` again |
| "update the map" | `auto`. If the user also wants explanations, run a describe pass on the `[changed]` files only |
| "explain what changed" / "what did the AI change" | Describe pass on `[changed]` files with `change_note`. `build`. Point to the Changes tab |
| "add a flow for X" | Read only the files involved and write one flow. `build` |
| "check for issues" | Describe pass focused on `issues`, changed files first |
| "show it in VS Code / Antigravity" | Start `serve` in the background, then tell the user: Ctrl+Shift+P → **Simple Browser: Show** → `http://127.0.0.1:8765` |

If the repo is huge (over ~500 files), scan only the main folders: `scan src lib`. Later `auto` runs keep the same scope.

## Describe pass (the only step that costs tokens)

1. Read `codemap/todo.txt`. It lists files that have no notes or changed since their notes were written, with each
   symbol's line number and exact name. Skip tests, generated code and examples unless asked.
2. Read each file **once**. Write the notes to a new file `codemap/notes/<anything>.json`, at most ~25 files per
   file. If you can run subagents, give each one a batch.
3. Run `build`. It merges and deletes the batch files and keeps everything in `codemap/notes.json`. To remove or rename
   things, edit `notes.json` directly.

```json
{
  "features": [{"name": "Login", "summary": "Signs users in and keeps them signed in.", "files": ["src/auth.ts", "src/session.ts"]}],
  "flows": [{"name": "User signs in", "summary": "From the login form to a saved session.",
             "steps": [{"file": "src/auth.ts", "symbol": "login()", "text": "Checks the email and password."}]}],
  "files": {
    "src/auth.ts": {
      "summary": "Checks passwords and creates sessions.",
      "symbols": {"login()": "Signs a user in, or explains why it failed.", ".hash()": "Scrambles a password before saving."},
      "issues": [{"line": 42, "level": "high", "text": "Password compared with == (timing leak).", "fix": "Use a constant-time compare."}],
      "change_note": "Added lockout after 5 failed tries, so passwords can't be guessed endlessly."
    }
  }
}
```

Writing rules:
- Plain English for someone who doesn't read code. Say **what it does for the app**, not how. File summaries are 15
  words or fewer; symbol notes are 12 words or fewer.
- Use symbol names **exactly** as in `todo.txt` (for example `.load_config()`). Only add symbol notes where the name
  and the existing doc comment don't already explain it.
- `features`: 3–10 per repo, on the first map or when the structure changes. Files left out are grouped by folder.
  Entries with the same `name` replace each other.
- `issues`: only real problems you can point to by line. `high` = security, data loss or crash. `medium` = likely bug
  or missing error handling. `low` = cleanup. Always include `fix`. Never guess: the user treats these as true.
- `change_note`: only for `[changed]` files. Say what changed and why it matters.

## Reading the map instead of the code

`codemap/CODEMAP.md` is a short text version: every feature, every file with its one-line summary and function
names, the issues and the changed files. Read it first to find the right files, then open only those.

## Files (in `<repo>/codemap/`, which ignores itself in git)

`scan.json` (parser output) · `notes.json` (AI notes, editable) · `notes/` (inbox for new notes) ·
`index.html` (the map; it opens straight from disk) · `CODEMAP.md` · `todo.txt` · `stamp.txt` (live-reload signal)

## Auto-update

Hooks run `python3 SCRIPT auto` when the agent finishes a turn:
- Claude Code: `Stop` hook in `~/.claude/settings.json`
- Antigravity: `Stop` hook in `~/.gemini/config/hooks.json`
- Hermes: `Stop` hook in `~/.hermes/settings.json`

The Changes tab collects every edit since the last explicit `scan`. For any other agent or editor, use `serve`, or
add a git hook: `echo 'python3 SCRIPT auto >/dev/null' >> .git/hooks/post-commit`.

## Pitfalls

- `graphify is installed but broken` after a Python upgrade: `uv tool install --reinstall graphifyy`.
- Comment-based descriptions are a line heuristic. Missing ones just show "No description yet".
- Calls graphify can't resolve (dynamic dispatch, calls across languages) don't show up as links.
- Tests: `$(head -1 $(which graphify) | tr -d '#!') -m unittest discover -s tests` from the skill folder.
