#!/usr/bin/env python3
"""codemap: parse a git repo with graphify, merge the agent's plain-English notes, render one HTML page.

  codemap.py scan  [--root DIR] [--since REF] [PATH ...]  parse + git diff -> codemap/scan.json, codemap/todo.txt
  codemap.py build [--root DIR]                           merge codemap/notes/*.json -> index.html, CODEMAP.md
  codemap.py auto  [--root DIR]                           scan+build with no AI; silent no-op if the repo has no map
  codemap.py serve [--root DIR] [--port N]                live map on http://127.0.0.1:N, rebuilt when code changes
"""
import argparse
import datetime
import functools
import hashlib
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # checks.py sits next to this file
import checks  # noqa: E402
OUT_DIR = "codemap"
DATA_EXTS = {".json", ".yaml", ".yml"}  # graphify parses these, but they are data, not code
DIFF_LINE_CAP = 400
HISTORY_DEPTH = 300
RECENT_COMMITS = 20
LEVELS = {"high", "medium", "low"}
DATA_SLOT = "/*__CODEMAP_DATA__*/null"
DOC_MAX = 160
FILE_DOC_WINDOW = 30  # a file's own doc comment must start within its first N lines
NOT_COMMENTS = ("#[", "#!", "#include", "#define", "#if", "#else", "#endif", "#pragma", "#import")
COMMENT_MARKS = ("///", "//!", "//", "/**", "/*!", "/*", "*/", "#", "--", "*")
LICENSE_WORDS = ("copyright", "spdx-license", "licensed under", "all rights reserved")
SIG_LOOKAHEAD = 12  # max lines a multi-line signature may span before we stop looking for a docstring
MD_FUNCS_PER_FILE = 8
MD_ENTRIES = 20  # agents read CODEMAP.md whole, so its open-ended lists are capped; ISSUES.md has every warning
WATCH_INTERVAL = 2.0
DEFAULT_PORT = 8765
SYMBOL_DETAIL = ("pitch", "in", "out", "logic_steps")  # optional per-function fields beyond the one-line note
STEP_KINDS = {"check", "loop", "io", "step"}
REPORT_CAP = 20  # most must-fix lines `auto` prints per turn


def git(root, *args, check=True):
    # quotepath=off: otherwise git prints non-ASCII paths as "caf\303\251.py" and they fall out of the map.
    # shortcut: paths containing tabs, newlines or quotes are still quoted by git; switch to -z output if that ever matters.
    try:
        res = subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(root), *args], capture_output=True, text=True)
    except FileNotFoundError:
        sys.exit("codemap needs git on PATH.")
    if check and res.returncode:
        sys.exit(f"git {' '.join(args)} failed: {res.stderr.strip()}")
    return res.stdout if res.returncode == 0 else ""


def load_json(path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        sys.exit(f"{path} is not valid JSON ({e}). Fix or delete it, then run build again.")


def write_text(path, text):
    """Atomic write: the live viewer, a hook and `serve` may touch codemap/ at the same time."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")  # per-process, so serve + a hook can't clobber each other
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_json(path, data):
    write_text(path, json.dumps(data, indent=1, ensure_ascii=False))


# ---------- doc comments (free descriptions, no AI) ----------
# shortcut: line-based heuristics, not a per-language parser; misses multi-line /* */ bodies without leading '*'.

def comment_text(line):
    s = line.strip()
    if s.startswith(NOT_COMMENTS):
        return None
    for mark in COMMENT_MARKS:
        if s.startswith(mark):
            text = s[len(mark):]
            return (text[:-2] if text.endswith("*/") else text).strip()
    return None


def first_sentence(text):
    text = " ".join(text.split())
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    text = m.group(1) if m else text
    return text if len(text) <= DOC_MAX else text[:DOC_MAX - 1] + "…"


def docstring_at(lines, i):
    """Python-style docstring starting at line i, or ''."""
    s = lines[i].strip() if i < len(lines) else ""
    quote = next((q for q in ('"""', "'''") if s.lstrip("rRuUbBfF").startswith(q)), None)
    if not quote:
        return ""
    body = s.lstrip("rRuUbBfF")[3:]
    if quote in body or body.strip():
        return first_sentence(body.split(quote)[0])
    return first_sentence(lines[i + 1]) if i + 1 < len(lines) else ""


def symbol_doc(lines, line_no):
    i = line_no - 2  # line above the symbol, 0-based
    while i >= 0 and lines[i].strip().startswith(("@", "#[")):
        i -= 1  # decorators, Rust attributes
    block = []
    while i >= 0 and (text := comment_text(lines[i])) is not None:
        block.append(text)
        i -= 1
    above = first_sentence(" ".join(t for t in reversed(block) if t))
    if above or line_no > len(lines):
        return above
    # Docstring = first body line after the signature (which may span lines); never look past it.
    first = lines[line_no - 1].rstrip()
    sig_open = not first.endswith(":")
    if sig_open and ")" in first and ":" in first[first.rfind(")") + 1:]:
        return ""  # one-liner body like `def a(): pass`
    for j in range(line_no, min(len(lines), line_no + SIG_LOOKAHEAD)):
        if not lines[j].strip():
            continue
        if sig_open:
            sig_open = not lines[j].rstrip().endswith(":")
            continue
        return docstring_at(lines, j)
    return ""


def file_doc(lines):
    i = 0
    while i < min(len(lines), FILE_DOC_WINDOW):
        if not lines[i].strip() or lines[i].startswith("#!") or "coding" in lines[i][:30]:
            i += 1
            continue
        if (doc := docstring_at(lines, i)):
            return doc
        block, j = [], i
        while j < len(lines) and (text := comment_text(lines[j])) is not None:
            block.append(text)
            j += 1
        text = " ".join(t for t in block if t)
        ends_alone = j >= len(lines) or not lines[j].strip()  # else it documents the next symbol, not the file
        if not block:
            return ""
        if ends_alone and text and not any(w in text.lower() for w in LICENSE_WORDS):
            return first_sentence(text)
        i = j
    return ""


def count_lines(path):
    with open(path, errors="ignore") as fh:
        return sum(1 for _ in fh)


def ensure_graphify(argv):
    """graphify lives in its own uv/pipx venv; re-run this script under that Python if needed."""
    try:
        import graphify  # noqa: F401
        return
    except ImportError:
        pass
    exe = shutil.which("graphify")
    if not exe:
        sys.exit("codemap needs graphify. Install it with:  uv tool install graphifyy")
    with open(exe, "rb") as fh:  # graphify may be a binary launcher; read only the first line
        py = fh.readline().decode(errors="ignore").lstrip("#!").strip()
    if not py.startswith("/") or " " in py:  # e.g. "/usr/bin/env python3" or no shebang at all
        sys.exit("Can't find graphify's Python from its launcher. Run codemap with that Python directly.")
    # Compare unresolved: a venv's python is a symlink to the system one, but only the venv path sees its packages.
    if not py or os.path.abspath(py) == os.path.abspath(sys.executable):
        sys.exit("graphify is installed but broken. Repair it with:  uv tool install --reinstall graphifyy")
    os.execv(py, [py, str(Path(__file__).resolve()), *argv])


# ---------- scan ----------

def list_code_files(root, pathspecs):
    from graphify.detect import CODE_EXTENSIONS
    exts = CODE_EXTENSIONS - DATA_EXTS
    out = git(root, "ls-files", "--cached", "--others", "--exclude-standard", "--", *pathspecs)
    return sorted({p for p in out.splitlines() if Path(p).suffix in exts and (root / p).is_file()})


def parse(root, files):
    from graphify.extract import extract
    result = extract([root / f for f in files], cache_root=root / OUT_DIR, root=root)
    nodes = {n["id"]: n for n in result["nodes"] if n.get("source_file") in files}
    by_file = {f: {"symbols": [], "uses": set()} for f in files}
    symbols = {}
    for n in nodes.values():
        if n["label"] == Path(n["source_file"]).name:
            continue  # the file's own node
        line = str(n.get("source_location") or "L0").lstrip("L").split("-")[0]
        sym = {"id": n["id"], "name": n["label"], "line": int(line) if line.isdigit() else 0,
               "kind": "function" if n["label"].endswith("()") else "other", "calls": []}
        symbols[n["id"]] = sym
        by_file[n["source_file"]]["symbols"].append(sym)
    for e in result["edges"]:
        src, dst = nodes.get(e["source"]), nodes.get(e["target"])
        if not src or not dst or src["id"] == dst["id"]:
            continue
        if src["source_file"] != dst["source_file"] and e["relation"] in {"calls", "references", "imports_from", "imports"}:
            by_file[src["source_file"]]["uses"].add(dst["source_file"])
        if e["relation"] == "calls" and src["id"] in symbols and dst["id"] not in symbols[src["id"]]["calls"]:
            symbols[src["id"]]["calls"].append(dst["id"])
    for info in by_file.values():
        info["symbols"].sort(key=lambda s: s["line"])
        info["uses"] = sorted(info["uses"])
    return by_file


def history(root, has_commits):
    if not has_commits:
        return [], {}, Counter()
    out = git(root, "log", f"-n{HISTORY_DEPTH}", "--date=short", "--name-only", "--format=\x1e%h\x1f%ad\x1f%s")
    commits, last_change, touches = [], {}, Counter()
    for block in out.split("\x1e")[1:]:
        head, *paths = block.strip("\n").split("\n")
        h, date, subject = head.split("\x1f", 2)
        commit = {"hash": h, "date": date, "subject": subject, "files": [p for p in paths if p]}
        commits.append(commit)
        touches.update(commit["files"])
        for p in commit["files"]:
            last_change.setdefault(p, {k: commit[k] for k in ("hash", "date", "subject")})
    return commits[:RECENT_COMMITS], last_change, touches


def changes(root, base, files):
    """Code files that differ from `base` (committed or not), plus untracked ones."""
    if base is None:
        return {f: {"status": "new", "added": count_lines(root / f), "removed": 0, "diff": ""} for f in files}
    code, changed = set(files), {}
    for line in git(root, "diff", "--numstat", "--no-renames", base).splitlines():  # a rename = delete + add
        added, removed, path = line.split("\t", 2)
        if path in code:
            diff = git(root, "diff", "--no-renames", base, "--", path).splitlines()
            if len(diff) > DIFF_LINE_CAP:
                diff = diff[:DIFF_LINE_CAP] + [f"... {len(diff) - DIFF_LINE_CAP} more lines"]
            changed[path] = {"status": "modified", "added": int(added) if added.isdigit() else 0,
                             "removed": int(removed) if removed.isdigit() else 0, "diff": "\n".join(diff)}
    for path in git(root, "ls-files", "--others", "--exclude-standard").splitlines():
        if path in code:
            changed[path] = {"status": "new", "added": count_lines(root / path), "removed": 0, "diff": ""}
    return dict(sorted(changed.items()))


def write_todo(out, scan):
    lines = [f"# {len(scan['todo'])} file(s) to describe. Write notes to {OUT_DIR}/notes/<batch>.json (format in SKILL.md)."]
    for path in scan["todo"]:
        tag = "  [changed]" if path in scan["changed"] else ""
        lines.append(f"\n{path}{tag}")
        lines += [f"  L{s['line']} {s['name']}" for s in scan["files"][path]["symbols"]]
        lines += [f"  ! {w['text']}" + (f" (L{w['line']})" if w["line"] else "") for w in scan["files"][path]["warnings"]]
    (out / "todo.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def add_hub_scores(info, touches):
    """Hub score = files this one imports + files that import it + recent commits touching it. Biggest hubs first."""
    incoming = Counter(d for data in info.values() for d in data["uses"])
    for f, data in info.items():
        data["hub"] = len(data["uses"]) + incoming[f] + touches[f]


def scan(root, since=None, pathspecs=(), keep_base=False):
    """keep_base=True (auto/serve) keeps comparing against the last explicit map, so 'changed' accumulates."""
    out = root / OUT_DIR
    out.mkdir(exist_ok=True)
    (out / ".gitignore").write_text("*\n")  # keeps codemap/ out of git without touching the repo's .gitignore
    head = git(root, "rev-parse", "--verify", "-q", "HEAD", check=False).strip() or None
    previous = load_json(out / "scan.json", {})
    base = since or previous.get("base" if keep_base else "commit") or head
    files = list_code_files(root, pathspecs)
    if not files:
        sys.exit("No code files found (codemap maps files git tracks, plus untracked files that aren't ignored).")
    stamp = fingerprint(root, files)
    parsed = parse(root, files)
    commits, last_change, touches = history(root, head is not None)
    notes = load_json(out / "notes.json", {}).get("files", {})
    info, sources = {}, {}
    for f in files:
        data = (root / f).read_bytes()
        sources[f] = data.decode("utf-8", errors="ignore")
        lines = sources[f].splitlines()
        for sym in parsed[f]["symbols"]:
            sym["doc"] = symbol_doc(lines, sym["line"]) if sym["line"] else ""
        info[f] = {"hash": hashlib.sha1(data).hexdigest(), "lines": len(lines), "doc": file_doc(lines),
                   "last_change": last_change.get(f), **parsed[f]}
    checks.analyze(info, sources, {f: info[f]["uses"] for f in files})
    add_hub_scores(info, touches)
    todo = [f for f in files if not info[f]["plumbing"] and notes.get(f, {}).get("_hash") != info[f]["hash"]]
    todo.sort(key=lambda f: (-info[f]["hub"], f))
    result = {
        "repo": root.name,
        "branch": git(root, "branch", "--show-current", check=False).strip(),
        "commit": head, "base": base, "paths": list(pathspecs), "fingerprint": stamp,
        "scanned_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "files": info, "changed": changes(root, base, files), "commits": commits,
        "todo": todo,
    }
    write_json(out / "scan.json", result)
    write_todo(out, result)
    n_funcs = sum(1 for f in info.values() for s in f["symbols"] if s["kind"] == "function")
    print(f"codemap: {len(files)} files, {n_funcs} functions, {len(result['changed'])} changed since "
          f"{(base or 'start')[:8]}, {len(result['todo'])} to describe -> {out / 'todo.txt'}")


# ---------- build ----------

def record_ok(item, keys):
    """Every key is a non-empty string (bridges and failure paths)."""
    return isinstance(item, dict) and all(isinstance(item.get(k), str) and item[k] for k in keys)


def step_ok(step):
    lines = step.get("lines") if isinstance(step, dict) else None
    return (isinstance(step, dict) and step.get("kind") in STEP_KINDS and record_ok(step, ("text",))
            and isinstance(lines, list) and len(lines) == 2 and all(isinstance(n, int) for n in lines))


def symbol_ok(value):
    """A symbol's note is text, or an object with text/pitch/in/out and optional logic_steps."""
    if isinstance(value, str):
        return True
    if not isinstance(value, dict):
        return False
    steps = value.get("logic_steps", [])
    return (all(isinstance(value.get(k, ""), str) for k in ("text", "pitch", "in", "out"))
            and isinstance(steps, list) and all(step_ok(s) for s in steps))


def check_batch(path, batch):
    """Notes are written by an LLM: reject shapes the viewer can't render, naming the file."""
    def bad(why):
        sys.exit(f"{path}: {why}. Fix the file and run build again.")

    def text(x):
        return isinstance(x, str)
    if not isinstance(batch, dict):
        bad("top level must be an object")
    if not isinstance(batch.get("files", {}), dict):
        bad('"files" must be an object keyed by file path')
    for p, note in batch.get("files", {}).items():
        if not isinstance(note, dict) or not isinstance(note.get("symbols", {}), dict):
            bad(f'files["{p}"] must be an object, and its "symbols" an object of name -> text')
        if not all(symbol_ok(v) for v in note.get("symbols", {}).values()):
            bad(f'files["{p}"].symbols values must be text or {{"text", "pitch", "in", "out", "logic_steps"}} objects')
        if not all(text(note.get(k, "")) for k in ("summary", "change_note")):
            bad(f'files["{p}"].summary and .change_note must be text')
        issues = note.get("issues", [])
        if not isinstance(issues, list) or not all(
                isinstance(i, dict) and i.get("level") in LEVELS and text(i.get("text")) and i["text"]
                and text(i.get("fix", "")) and isinstance(i.get("line", 0), int) for i in issues):
            bad(f'files["{p}"].issues must be a list of {{"level": high|medium|low, "text", "fix", "line"}}')
    for key in ("features", "flows"):
        items = batch.get(key, [])
        if not isinstance(items, list) or not all(isinstance(x, dict) and text(x.get("name")) and x["name"]
                                                  and text(x.get("summary", "")) for x in items):
            bad(f'"{key}" must be a list of objects with a text "name"')
    for feat in batch.get("features", []):
        if not isinstance(feat.get("files", []), list) or not all(text(p) for p in feat.get("files", [])):
            bad(f'feature "{feat["name"]}" needs "files" as a list of paths')
    for flow in batch.get("flows", []):
        steps = flow.get("steps", [])
        if not isinstance(steps, list) or not all(
                isinstance(s, dict) and all(text(s.get(k, "")) for k in ("file", "symbol", "text")) for s in steps):
            bad(f'flow "{flow["name"]}" needs "steps" as a list of {{"file", "symbol", "text"}}')
        paths = flow.get("failure_paths", [])
        if not (isinstance(paths, list) and all(record_ok(p, ("symptom", "origin", "why")) for p in paths)):
            bad(f'flow "{flow["name"]}" needs "failure_paths" as a list of {{"symptom", "origin", "why"}}')
    bridges = batch.get("bridges", [])
    if not (isinstance(bridges, list) and all(record_ok(b, ("from", "to", "via")) for b in bridges)):
        bad('"bridges" must be a list of {"from", "to", "via"} text')


def merge_by(old, new, key):
    merged = {key(x): x for x in old}
    merged.update({key(x): x for x in new})
    return list(merged.values())


def merge_by_name(old, new):
    return merge_by(old, new, lambda x: x["name"])


def merge_notes(out, scan):
    notes = load_json(out / "notes.json", {})
    notes.setdefault("files", {})
    notes_dir = out / "notes"
    batches = sorted(notes_dir.glob("*.json"), key=lambda p: p.stat().st_mtime) if notes_dir.is_dir() else []
    loaded = [(path, load_json(path, {})) for path in batches]
    for path, batch in loaded:
        check_batch(path, batch)  # validate all before merging any
    for _, batch in loaded:
        for p, note in batch.get("files", {}).items():
            old = notes["files"].get(p, {})
            merged = {**old, **note, "symbols": {**old.get("symbols", {}), **note.get("symbols", {})}}
            if p in scan["files"]:
                merged["_hash"] = scan["files"][p]["hash"]
            notes["files"][p] = merged
        for key in ("features", "flows"):
            notes[key] = merge_by_name(notes.get(key, []), batch.get(key, []))
        notes["bridges"] = merge_by(notes.get("bridges", []), batch.get("bridges", []), lambda b: (b["from"], b["to"]))
    # Keep notes for files outside a folder-limited scan; drop only files that are gone from disk.
    root = out.parent
    exists = functools.lru_cache(maxsize=None)(lambda p: p in scan["files"] or (root / p).is_file())
    gone = sorted(p for p in notes["files"] if not exists(p))
    if gone:
        print(f"codemap: dropped notes for {len(gone)} deleted file(s): {', '.join(gone[:5])}")
    notes["files"] = {p: n for p, n in notes["files"].items() if exists(p)}
    notes["features"] = [f for f in ({**f, "files": [p for p in f.get("files", []) if exists(p)]}
                                     for f in notes.get("features", [])) if f["files"]]
    notes.setdefault("flows", [])
    notes.setdefault("bridges", [])
    write_json(out / "notes.json", notes)
    for path in batches:
        path.unlink(missing_ok=True)  # safe: already merged into notes.json, which was written above
    return notes


def folder_of(path):
    return "/".join(path.split("/")[:-1][:2]) or "(top level)"


def symbol_view(sym, value):
    """A symbol's AI value is text, or an object with pitch/in/out/logic_steps. The viewer reads `note`."""
    detail = value if isinstance(value, dict) else {"text": value or ""}
    note = detail.get("text") or detail.get("pitch") or sym.get("doc", "")
    return {**sym, "note": note, **{k: detail[k] for k in SYMBOL_DETAIL if k in detail}}


def page_data(scan, notes):
    """AI notes win; otherwise fall back to the code's own doc comments, so the map is useful with zero AI."""
    files = {}
    for p, info in scan["files"].items():
        note = notes["files"].get(p, {})
        sym_notes = note.get("symbols", {})
        auto = [{"line": w["line"], "level": w["level"], "text": w["text"], "fix": w["fix"]} for w in info["warnings"]]
        files[p] = {**info, "summary": note.get("summary") or info.get("doc", ""),
                    "issues": note.get("issues", []) + auto, "change_note": note.get("change_note", ""),
                    "symbols": [symbol_view(s, sym_notes.get(s["name"])) for s in info["symbols"]]}
    features = [f for f in ({**f, "files": [p for p in f["files"] if p in files]} for f in notes["features"]) if f["files"]]
    grouped = {p for f in features for p in f["files"]}
    by_folder = {}
    for p in files:
        if p not in grouped and not files[p]["plumbing"]:  # plumbing stays out of the folder groups
            by_folder.setdefault(folder_of(p), []).append(p)
    for folder, paths in sorted(by_folder.items()):
        features.append({"name": folder, "summary": f"Files in {folder}/ (grouped by folder)", "files": paths, "auto": True})
    meta = {k: scan[k] for k in ("repo", "branch", "commit", "base", "scanned_at")}
    return {"meta": meta, "files": files, "features": features, "flows": notes["flows"],
            "changed": scan["changed"], "commits": scan["commits"], "bridges": notes.get("bridges", [])}


def section(title, lines):
    return [f"## {title}", "", *lines, ""] if lines else []


def flow_lines(flows):
    out = []
    for flow in flows:
        out.append(f"- **{flow['name']}**" + (f" — {flow['summary']}" if flow.get("summary") else ""))
        out += [f"  - If {fp['symptom']}: check `{fp['origin']}` — {fp['why']}" for fp in flow.get("failure_paths", [])]
    return out


def capped(lines):
    more = len(lines) - MD_ENTRIES
    return lines[:MD_ENTRIES] + ([f"- (+{more} more)"] if more > 0 else [])


def file_lines(files, paths):
    """Files under one heading per folder, so a long folder path is written once instead of on every line."""
    by_dir, out = {}, []
    for p in paths:
        folder, _, name = p.rpartition("/")
        by_dir.setdefault(folder, []).append((name, files[p]))
    for folder, members in sorted(by_dir.items()):
        out += [f"{folder}/"] if folder else []
        for name, f in members:
            if f["summary"]:
                out.append(f"- `{name}` — {f['summary']}")
                continue
            fns = [s["name"].lstrip(".") for s in f["symbols"] if s["kind"] == "function"]  # the only clue without a summary
            more = f" (+{len(fns) - MD_FUNCS_PER_FILE})" if len(fns) > MD_FUNCS_PER_FILE else ""
            out.append(f"- `{name}`" + (f" · {', '.join(fns[:MD_FUNCS_PER_FILE])}{more}" if fns else ""))
    return out


def issue_lines(files, levels):
    found = [(p, i) for p, f in files.items() for i in f["issues"] if i["level"] in levels]
    return [f"- [{i['level']}] {p}{':' + str(i['line']) if i.get('line') else ''} {i['text']}"
            for p, i in sorted(found, key=lambda x: "hml".index(x[1]["level"][0]))]


def codemap_md(data):
    """Orientation map for an agent, most useful parts first (tools cut long output). Details stay in index.html."""
    m, files = data["meta"], data["files"]
    issues = issue_lines(files, LEVELS)
    out = [f"# Codemap: {m['repo']}", "",
           f"Generated {m['scanned_at']} at commit {(m['commit'] or 'none')[:8]}; do not edit. Files are listed under their "
           f"folder." + (f" All {len(issues)} warnings: grep ISSUES.md." if issues else ""), ""]
    for feat in (f for f in data["features"] if not f.get("auto")):
        head = f"## {feat['name']}" + (f" · {feat['domain']}" if feat.get("domain") else "")
        out += [head, feat.get("pitch") or feat.get("summary", ""), "", *file_lines(files, feat["files"]), ""]
    out += section("Flows and where they break", flow_lines(data["flows"]))
    out += section("Cross-language links", [f"- `{b['from']}` → `{b['to']}` via {b['via']}" for b in data["bridges"]])
    out += section("High-severity issues", capped(issue_lines(files, {"high"})))
    out += section("What recent changes did", capped([f"- `{p}` — {files[p]['change_note']}" for p in data["changed"]
                                                      if files[p]["change_note"]]))
    out += section("Entry points (nothing else calls these)", capped(
        [f"- `{p}:{s['line']}` {s['name']}" for p, f in files.items() if not f["plumbing"]
         for s in f["symbols"] if s.get("entry")]))
    out += section("Other files", file_lines(files, [p for f in data["features"] if f.get("auto") for p in f["files"]]))
    return "\n".join(out)


def build(root, quiet=False):
    out = root / OUT_DIR
    scan_data = load_json(out / "scan.json", None)
    if scan_data is None:
        sys.exit(f"No {OUT_DIR}/scan.json yet. Run:  codemap.py scan")
    notes = merge_notes(out, scan_data)
    data = page_data(scan_data, notes)
    template = (HERE / "viewer.html").read_text(encoding="utf-8")
    if DATA_SLOT not in template:
        sys.exit(f"{HERE / 'viewer.html'} is missing the {DATA_SLOT} placeholder.")
    page_json = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")  # can't close the <script> tag
    write_text(out / "index.html", template.replace(DATA_SLOT, page_json))
    write_text(out / "CODEMAP.md", codemap_md(data))
    write_text(out / "ISSUES.md", "\n".join(["# All issues and warnings", "", *issue_lines(data["files"], LEVELS)]) + "\n")
    write_text(out / "stamp.txt", f"{scan_data['scanned_at']} {time.time()}")  # the live viewer reloads when this changes
    if not quiet:
        n_issues = sum(len(n.get("issues", [])) for n in notes["files"].values())
        print(f"codemap: {len(notes['files'])}/{len(scan_data['files'])} files described by AI, {len(notes['features'])} "
              f"features, {len(notes['flows'])} flows, {n_issues} issues -> {(out / 'index.html').as_uri()}")


# ---------- auto / serve ----------

def fingerprint(root, files):
    """Cheap change detector: file list + mtimes + sizes, no parsing."""
    h = hashlib.sha1()
    for p in files:
        st = (root / p).stat()
        h.update(f"{p}\0{st.st_mtime_ns}\0{st.st_size}\n".encode())
    return h.hexdigest()


def refresh_if_changed(root):
    """Re-scan (same folders as the last scan) and rebuild only when code changed. Returns True if rebuilt."""
    try:
        prev = load_json(root / OUT_DIR / "scan.json", {})
    except SystemExit:
        prev = {}  # unreadable scan.json: rebuild it rather than skipping forever
    paths = prev.get("paths", [])
    if fingerprint(root, list_code_files(root, paths)) == prev.get("fingerprint"):
        return False
    scan(root, pathspecs=paths, keep_base=True)
    build(root, quiet=True)
    return True


def report_must_fix(root):
    """Prints the warnings an agent should fix before ending its turn (changed files only)."""
    scan_data = load_json(root / OUT_DIR / "scan.json", {})
    hits = [(p, w) for p in scan_data.get("changed", {})
            for w in scan_data.get("files", {}).get(p, {}).get("warnings", []) if w["kind"] in checks.MUST_FIX]
    for p, w in hits[:REPORT_CAP]:
        print(f"codemap: {p}:{w['line']} {w['text']}. Fix: {w['fix']}", file=sys.stderr)


def auto(root):
    """For agent hooks: refresh the map with no AI. Must never fail the hook."""
    try:
        if (root / OUT_DIR / "scan.json").exists():
            refresh_if_changed(root)
            report_must_fix(root)
    except (SystemExit, Exception) as e:  # noqa: BLE001 - report, never break the agent's turn
        print(f"codemap auto skipped: {e}", file=sys.stderr)


def serve(root, port):
    out = root / OUT_DIR
    if not (out / "scan.json").exists():
        scan(root)
    build(root)
    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):  # the page polls stamp.txt every 2s; don't flood the terminal
            pass

    handler = functools.partial(QuietHandler, directory=str(out))
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)  # localhost only
    except OSError as e:
        sys.exit(f"Port {port} is busy ({e}). Try:  codemap.py serve --port {port + 1}")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"codemap: live map at http://127.0.0.1:{port}/\n"
          "  VS Code / Antigravity: Ctrl+Shift+P -> 'Simple Browser: Show' -> paste the URL.\n"
          "  Rebuilds (no AI) whenever code changes. Ctrl+C to stop.")
    try:
        while True:
            time.sleep(WATCH_INTERVAL)
            try:
                if refresh_if_changed(root):
                    print(f"codemap: rebuilt {datetime.datetime.now():%H:%M:%S}")
            except (SystemExit, Exception) as e:  # noqa: BLE001 - e.g. a file mid-save; keep serving, retry next tick
                print(f"codemap: rebuild skipped ({e})", file=sys.stderr)
    except KeyboardInterrupt:
        server.shutdown()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(prog="codemap", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="parse code with graphify and diff against the last map")
    s.add_argument("--root", default=".")
    s.add_argument("--since", help="git ref to compare against (default: commit of the last scan)")
    s.add_argument("paths", nargs="*", help="limit to these folders/files (git pathspecs)")
    b = sub.add_parser("build", help="merge notes and write codemap/index.html")
    b.add_argument("--root", default=".")
    a = sub.add_parser("auto", help="no-AI refresh for agent hooks; silent no-op without codemap/")
    a.add_argument("--root", default=".")
    v = sub.add_parser("serve", help="live map on localhost, rebuilt when code changes")
    v.add_argument("--root", default=".")
    v.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args(argv)
    if args.cmd != "auto":
        return run(args, argv)
    try:  # agent hooks: report problems on stderr, never fail the agent's turn
        run(args, argv)
    except (SystemExit, Exception) as e:  # noqa: BLE001
        if not (isinstance(e, SystemExit) and e.code in (None, 0)):
            print(f"codemap auto skipped: {e}", file=sys.stderr)


def run(args, argv):
    top = git(Path(args.root), "rev-parse", "--show-toplevel", check=False).strip()
    if not top:
        if args.cmd == "auto":
            return
        sys.exit(f"{Path(args.root).resolve()} is not inside a git repository. Run `git init` first.")
    root = Path(top)
    if args.cmd == "auto" and not (root / OUT_DIR / "scan.json").exists():
        return  # before re-exec, so hooks in unmapped repos cost nothing
    if args.cmd in ("scan", "auto", "serve"):
        ensure_graphify(argv)
    {"scan": lambda: scan(root, args.since, args.paths), "build": lambda: build(root),
     "auto": lambda: auto(root), "serve": lambda: serve(root, args.port)}[args.cmd]()


if __name__ == "__main__":
    main()
