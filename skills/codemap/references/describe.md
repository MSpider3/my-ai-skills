# Writing AI notes for the map

Read this only when you are about to write notes. Describing files is the only codemap step that costs many tokens.

## Describe pass

1. Read your batch from `codemap/todo.txt` (`head -200`; on a big repo the whole list is long). It lists files that have no notes or changed since their notes were written, ranked by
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
