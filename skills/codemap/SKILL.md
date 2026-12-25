---
name: codemap
description: "Interactive plain-English map of a codebase (features, files, functions, calls, issues, flows, bug magnets, git changes). graphify parses the code and the map refreshes itself with no AI; AI only adds short notes. Use when the user says codemap, map/visualize/explain this codebase, update the map, what did the AI change, where does this bug come from, or wants to understand AI-written code. For broad questions (overview, how it works, which files own X) in a repo that has codemap/CODEMAP.md, read that file before exploring; otherwise grep first."
version: 0.3.0
license: MIT
platforms: [linux, macos]
metadata:
  hermes:
    tags: [codebase, map, graphify, git, visualization]
    related_skills: [graphify]
---

# Codemap

Turns a git repo into one interactive page: **Features → Files → Functions**, with what each piece does, what it
calls and what calls it, a Flows tab (with where each workflow breaks), an Issues tab (AI findings plus automatic
bug and bloat warnings), and a Changes tab (git diff since the last map).

The split that keeps tokens low:
- **Free, automatic (no AI):** graphify parses functions and calls. Git supplies changes, history and hub scores.
  `scripts/checks.py` flags bug magnets and complexity budgets. The code's own doc comments become descriptions.
  The agent hooks refresh all of this after every turn.
- **AI, only when asked:** one-line notes for files that changed, plus features, flows, logic recipes and issues.

## Script

`SCRIPT` = `scripts/codemap.py` in this skill's folder:
- Claude Code: `~/.claude/skills/codemap/scripts/codemap.py`
- Codex, Antigravity and Hermes: `~/.agents/skills/codemap/scripts/codemap.py` (Antigravity and Hermes reach it through symlinks)
- DeepSeek Harness: `~/.dsh/skills/codemap/scripts/codemap.py`

Run `python3 SCRIPT <command>` from inside the repo. It needs git and graphify (`uv tool install graphifyy`), and
switches to graphify's own Python by itself.

| Command | What it does | AI? |
|---|---|---|
| `scan [PATH ...]` | Parse the code, run the automatic checks, and start a new "changed since" baseline. Writes `codemap/todo.txt` | no |
| `build` | Merge `codemap/notes/*.json` and write `index.html` and `CODEMAP.md` | no |
| `auto` | Refresh only if code changed (the hooks call this). Prints must-fix warnings for changed files. Silent in repos without `codemap/` | no |
| `serve [--port 8765]` | Live map on `http://127.0.0.1:8765`, rebuilt whenever code changes | no |

## What to do

| User says | Do |
|---|---|
| "map this codebase" / "codemap" (first time) | `scan` then `build`. Then a **describe pass** limited to features plus file summaries. Then `build` again |
| "update the map" | `auto`. If the user also wants explanations, run a describe pass on the `[changed]` files only |
| "explain what changed" / "what did the AI change" | Describe pass on `[changed]` files with `change_note`. `build`. Point to the Changes tab |
| "where do I start" / "walk me through this" | Read `CODEMAP.md`: features, flows, then entry points |
| "why is X broken" / "where does this error come from" | `grep -i <symptom>` in `CODEMAP.md` (flows list where they break) and open the `origin` it names. Then grep that file in `ISSUES.md` |
| "add a flow for X" | Read only the files involved and write one flow with `failure_paths`. `build` |
| "check for issues" | Run the **4-point audit** (`references/describe.md`) on `[changed]` files. Write only issues you can point to by line. `build` |
| "show it in VS Code / Antigravity" | Start `serve` in the background, then tell the user: Ctrl+Shift+P → **Simple Browser: Show** → `http://127.0.0.1:8765` |

Before any describe pass, flow or audit, read [references/describe.md](references/describe.md) (note format and rules).

If the repo is huge (over ~500 files), scan only the main folders: `scan src lib`. Later `auto` runs keep the same scope.

## Using the map to spend fewer tokens (any agent, any task)

| Your question | Cheapest way |
|---|---|
| You know a word that is in the code (function, setting, error text) | Grep the code. **Skip the map**; it only adds tokens |
| Broad: "how does this project work", "what are the features", "which files own X" | Read `codemap/CODEMAP.md` once, then open only the files it names |
| A symptom described without code words | Try two or three greps first. Read the map only if they miss; it costs about as much as it saves here |
| "Is this file healthy" / before refactoring a file | `grep <file name> codemap/ISSUES.md`. Never read that file whole |

- Paths in `CODEMAP.md` are split: a line ending in `/` is the folder of the files under it.
- Don't read `scan.json`, `notes.json`, `index.html` or `todo.txt` to answer a question. They are far larger.
- The map is for finding files. Confirm in the code before you state a fact or edit.
- Callers listed on the page can be incomplete (method calls often don't resolve). To list every caller, grep.

## When you edit code in a repo with `codemap/`

1. Extend the file that already owns the job before creating a new one. No single-use wrappers or base classes.
2. Keep functions under 40 lines and nesting to 3 levels, with early returns.
3. If you changed what a file does, write `codemap/notes/turn.json` before ending the turn, touched files only, and
   nothing more than this. Skip it for small fixes:
   `{"files": {"src/a.py": {"summary": "What it does, 15 words or fewer.", "change_note": "What changed and why."}}}`
   The `Stop` hook merges it. Write recipes, flows or issues only when the user asks.

## Automatic checks (no AI, run by `scan`)

| Kind (label) | Level | What it means in plain English |
|---|---|---|
| `swallowed-error` (Swallowed Error) | high | An empty `except` / `catch` hides a failure |
| `unvalidated-input` (Unvalidated Boundary) | medium | Python function takes request/payload/data-style input and never checks it. Python only |
| `circular` (Circular Dependency) | medium | Two or more files import each other in a loop |
| `orphan` (Orphan Symbol) | low | Function nothing in the repo references. Skips entry points, decorated handlers and tests |
| `overgrown-file` (Overgrown File) | low | Over 250 lines. Skips plumbing |
| `long-function` (Long Function) | low | Over 40 lines |
| `convoluted-logic` (Convoluted Logic) | low | More than 3 levels of nested if/for/while |
| `pass-through` (Pass-Through Bloat) | low | Python function that only forwards its own arguments to one call |

- **Plumbing** (`index.ts`, `__init__.py`, `types.*`, `constants.*`, `*.d.ts`, `generated/`, `dist/`, `migrations/`,
  `tests/`) is tagged and kept out of folder groups, the describe queue, and the must-fix list.
- `auto` prints `codemap: path:line <warning>. Fix: <how>` for must-fix kinds on changed files (`swallowed-error`,
  `long-function`, `convoluted-logic`, `pass-through`, `overgrown-file`). Fix them before ending the turn.
- Every warning is on the page and in `codemap/ISSUES.md`. `CODEMAP.md` shows only high-severity ones.

## Files (in `<repo>/codemap/`, which ignores itself in git)

`scan.json` (parser output and warnings) · `notes.json` (AI notes, editable) · `notes/` (inbox for new notes) ·
`index.html` (the map; it opens straight from disk) · `CODEMAP.md` (short, for agents) · `ISSUES.md` (every warning, one per
line, for grep) · `todo.txt` · `stamp.txt` (live-reload signal)

Skill files: `scripts/codemap.py` (commands and merging), `scripts/checks.py` (automatic checks),
`scripts/viewer.html` (the page), `tests/` (run with graphify's Python, see Pitfalls).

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
- Calls graphify can't resolve (dynamic dispatch, calls across languages) don't show up as links. Declare those in
  `bridges` instead.
- The orphan check is name-based: a name used anywhere in the repo (even in a comment) counts as used. Functions
  called only from non-code files (HTML, templates) can look orphaned.
- Brace nesting and swallowed-error checks for non-Python languages are line heuristics. Unvalidated-input checks are
  Python only.
- Scanning a 5,000-file repo means counting every identifier once. Expect a noticeable pause; scope with `scan <folders>`.
- Tests: `$(head -1 $(which graphify) | tr -d '#!') -m unittest discover -s tests` from the skill folder.
