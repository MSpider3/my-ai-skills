---
name: codemap
description: "Interactive plain-English map of a codebase (features, files, functions, calls, issues, flows, bug magnets, git changes). graphify parses the code and the map refreshes itself with no AI; AI only adds short notes. Use when the user says codemap, map/visualize/explain this codebase, update the map, what did the AI change, where does this bug come from, or wants to understand AI-written code. If codemap/CODEMAP.md exists, read it before exploring the code."
version: 0.2.0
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
| "where do I start" / "walk me through this" | Read the **Start here** section of `CODEMAP.md`, then follow its flows |
| "why is X broken" / "where does this error come from" | Search the symptom in `CODEMAP.md` under **Flows and where they break**. Open the `origin` file:line it names. Then check the Issues and warnings for that file |
| "add a flow for X" | Read only the files involved and write one flow with `failure_paths`. `build` |
| "check for issues" | Run the **4-point audit** (below) on `[changed]` files. Write only issues you can point to by line. `build` |
| "show it in VS Code / Antigravity" | Start `serve` in the background, then tell the user: Ctrl+Shift+P → **Simple Browser: Show** → `http://127.0.0.1:8765` |

If the repo is huge (over ~500 files), scan only the main folders: `scan src lib`. Later `auto` runs keep the same scope.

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
- Warnings also appear in the Issues tab and `CODEMAP.md`, marked by their label.

## Describe pass (the only step that costs tokens)

1. Read `codemap/todo.txt`. It lists files that have no notes or changed since their notes were written, ranked by
   **hub score** (biggest hubs first), with each symbol's line number, exact name, and any `!` warnings. Plumbing and
   tests are not listed.
2. Read each file **once**. Write the notes to a new file `codemap/notes/<anything>.json`, at most ~25 files per
   file. If you can run subagents, give each one a batch.
3. Run `build`. It merges and deletes the batch files and keeps everything in `codemap/notes.json`. To remove or rename
   things, edit `notes.json` directly.

```json
{
  "features": [{"name": "Order Checkout", "domain": "Core Logic",
                "pitch": "Validates the cart, charges payment and saves the order in one safe sequence.",
                "files": ["src/checkout.ts", "api/orders.py"]}],
  "bridges": [{"from": "src/checkout.ts::submitOrder()", "to": "api/orders.py::create_order()", "via": "POST /api/orders"}],
  "flows": [{"name": "Place an order", "summary": "From the cart button to a confirmed order.",
             "steps": [{"file": "src/checkout.ts", "symbol": "submitOrder()", "text": "Sends the cart to the backend."}],
             "failure_paths": [{"symptom": "Order stuck on loading spinner", "origin": "src/checkout.ts:48",
                                "why": "A timeout is caught but the button is never reset."}]}],
  "files": {
    "api/orders.py": {
      "summary": "Checks stock, charges payment and saves orders.",
      "symbols": {
        "create_order()": {
          "text": "Saves an order only if stock and payment both succeed.",
          "pitch": "Acts as the coordinator, so payment never runs when stock is missing.",
          "in": "Validated order payload", "out": "Saved order ID",
          "logic_steps": [
            {"lines": [12, 18], "kind": "check", "text": "Are all requested items in stock?"},
            {"lines": [20, 27], "kind": "io", "text": "Charge the customer's card."},
            {"lines": [29, 35], "kind": "step", "text": "Save the order and deduct stock."}
          ]}
      },
      "issues": [{"line": 24, "level": "high", "text": "If the save fails after the charge, the customer pays for nothing.",
                  "fix": "Wrap the charge and the save so a failed save refunds the charge."}],
      "change_note": "Added a stock check before charging payment."
    }
  }
}
```

Writing rules:
- Plain English for someone who doesn't read code. Say **what it does for the app**, not how. File summaries are 15
  words or fewer; symbol `text` is 12 words or fewer.
- `pitch` (features and symbols): two plain sentences, like an architecture explanation. Optional.
- `logic_steps` (symbols over ~20 lines only): 3–5 numbered blocks. `kind` is `check`, `loop`, `io` or `step`.
  `lines` is the exact `[first, last]` line range. The map turns them into a readable recipe.
- `bridges`: only where code crosses a boundary graphify can't follow (HTTP, subprocess, IPC, FFI). `via` names the
  route, command or channel.
- `failure_paths`: for each flow, the common ways it breaks: `symptom` (what the user sees), `origin` (`file:line` where
  bad data or the error starts), `why` (one sentence).
- Use symbol names **exactly** as in `todo.txt` (for example `.load_config()`). Only add symbol notes where the name
  and the existing doc comment don't already explain it.
- `features`: 3–10 per repo, on the first map or when the structure changes. Files left out are grouped by folder.
  Entries with the same `name` replace each other. `domain` groups features (for example `Core Logic`,
  `User Interface`, `Data & Storage`, `External APIs`).
- `issues`: only real problems you can point to by line. `high` = security, data loss or crash. `medium` = likely bug
  or missing error handling. `low` = cleanup. Always include `fix`. Never guess: the user treats these as true.
- `change_note`: only for `[changed]` files. Say what changed and why it matters.

## Four-point audit ("check for issues")

Check only these four failure modes on `[changed]` files. Report only what you can point to by line:
1. **Empty or unexpected input**: null, empty list, wrong format.
2. **External failure**: network timeout, missing file, permission denied.
3. **State mismatch**: the UI or cache updates even though the backend save failed.
4. **Security or data leak**: hardcoded keys, unescaped input, unsafe equality checks.

## Anti-overcomplication guardrails (read before coding)

Before writing or editing code in any repo with `codemap/`:
1. **Read `codemap/CODEMAP.md` first** to see the existing features, files and warnings.
2. **Extend before creating:** edit an existing file that already owns that responsibility and is under 250 lines.
   Don't create single-use wrapper files, factories or abstract base classes unless at least 3 concrete callers exist.
3. **Keep logic flat:** avoid nesting `if`/`for`/`while` more than 3 levels deep. Use early returns (guard clauses).
4. **Fix must-fix warnings immediately:** if `auto` prints a warning for a file you touched, simplify it in the same
   edit before ending the turn.

## Turn notes (zero extra read tokens)

Whenever you create or modify code files in a repo containing `codemap/`:
1. Before ending your turn, write `codemap/notes/turn.json` covering **only** the files you touched, while they are
   still in your context.
2. Include `change_note`, `bridges` (any cross-language or API links you added), `failure_paths` (where errors can
   start) and `logic_steps` (with exact line numbers) for any function over 20 lines.
3. The `Stop` hook's `auto` command merges `turn.json` and rebuilds `index.html` and `CODEMAP.md` automatically.

## Reading the map instead of the code

`codemap/CODEMAP.md` is a short text version, in this order: **Start here** (entry points nothing calls), every
feature with its files, functions and logic recipes, **cross-language links**, **flows and where they break**,
the issues (AI plus automatic), and the changed files. Read it first to find the right files, then open only those.

The page (`index.html`) groups features by domain when they have one, and shows **Start here** entry points on the
Map tab. Plumbing files stay hidden until **Show plumbing** is ticked. Cards get a red edge for high-severity issues
and an amber edge for other issues or warnings. **Radar** groups all issues and warnings by feature. A symbol's side
panel shows its pitch, IN and OUT, and numbered logic steps. **Flows** shows each flow's "If it breaks" failure paths
and the cross-language links.

## Files (in `<repo>/codemap/`, which ignores itself in git)

`scan.json` (parser output and warnings) · `notes.json` (AI notes, editable) · `notes/` (inbox for new notes) ·
`index.html` (the map; it opens straight from disk) · `CODEMAP.md` · `todo.txt` · `stamp.txt` (live-reload signal)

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
