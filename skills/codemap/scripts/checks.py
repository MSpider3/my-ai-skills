"""Zero-AI checks that `scan` runs on every file: plumbing tags, bug magnets and complexity budgets.

shortcut: brace nesting and swallowed-error checks are line heuristics for non-Python files; Python uses the ast module.
"""
import ast
import bisect
import re
from collections import Counter

MAX_FILE_LINES = 250
MAX_FUNC_LINES = 40
MAX_NESTING = 3
LOOP_NAMES = 3  # files named per circular-import warning; a big loop would repeat the whole list on every member
WORD = re.compile(r"[A-Za-z_]\w*")
PLUMBING_FILE = re.compile(r"(^|/)(index\.[jt]sx?|__init__\.py|types\.[jt]sx?|constants\.\w+|[^/]+\.d\.ts)$")
PLUMBING_DIR = re.compile(r"(^|/)(generated|dist|build|migrations|tests?|androidTest|__tests__|node_modules)/")
ENTRY_NAME = re.compile(r"^(main|cli|run|handle_\w+|on_\w+|cmd_\w+)$")
NOT_ENTRY_MARK = re.compile(r"^[@#]\W*((\w+::)?\w*test|cfg|inline|allow|derive|must_use|override)\b", re.I)
BOUNDARY_NAME = re.compile(r"^(request|req|payload|body|data|input|user_input|form|query|params|args|raw|upload)$", re.I)
GUARD_CALL = re.compile(r"valid|check|parse|schema|sanit|require|ensure", re.I)
CONTROL = (ast.If, ast.For, ast.AsyncFor, ast.While)
GUARDS = (ast.If, ast.Assert, ast.Raise, ast.Try)
# kind -> (label, level, fix)
KINDS = {
    "swallowed-error": ("Swallowed Error", "high", "Log the error or re-raise it instead of hiding it."),
    "unvalidated-input": ("Unvalidated Boundary", "medium", "Check the input (missing, empty, wrong type) before using it."),
    "circular": ("Circular Dependency", "medium", "Move the shared code into a third file that both sides import."),
    "orphan": ("Orphan Symbol", "low", "Delete it if nothing needs it, or wire it up."),
    "overgrown-file": ("Overgrown File", "low", "Split it into files by responsibility."),
    "long-function": ("Long Function", "low", "Split it into smaller named steps."),
    "convoluted-logic": ("Convoluted Logic", "low", "Use early returns so the logic reads top to bottom."),
    "pass-through": ("Pass-Through Bloat", "low", "Call the target directly, or add the logic it was meant to have."),
}
# Kinds that `auto` prints for changed files, so the agent fixes them before ending its turn.
MUST_FIX = {"overgrown-file", "long-function", "convoluted-logic", "pass-through", "swallowed-error"}


def warning(kind, line, detail):
    label, level, fix = KINDS[kind]
    return {"kind": kind, "line": line, "level": level, "text": f"{label}: {detail}", "fix": fix}


def is_plumbing(path):
    return bool(PLUMBING_FILE.search(path) or PLUMBING_DIR.search(path))


# ---------- Python (exact, via ast) ----------

def _params(node):
    a = node.args
    return [p.arg for p in [*a.posonlyargs, *a.args, *a.kwonlyargs] if p.arg not in ("self", "cls")]


def _call_name(call):
    f = call.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _depth(stmts, level):
    """Deepest if/for/while nesting in stmts (0 = no block). An elif counts as the same level as its if."""
    deepest = level
    for stmt in stmts:
        if not isinstance(stmt, CONTROL):
            continue
        deepest = max(deepest, _depth(stmt.body, level + 1))
        is_elif = isinstance(stmt, ast.If) and len(stmt.orelse) == 1 and isinstance(stmt.orelse[0], ast.If)
        deepest = max(deepest, _depth(stmt.orelse, level if is_elif else level + 1))
    return deepest


def _is_pass_through(node):
    """Body is one call that forwards this function's parameters, each once, with no transform."""
    if len(node.body) != 1 or not isinstance(node.body[0], (ast.Return, ast.Expr)):
        return False
    call = node.body[0].value
    if not isinstance(call, ast.Call):
        return False
    passed = [*call.args, *(k.value for k in call.keywords)]
    if not all(isinstance(a, ast.Name) for a in passed):
        return False
    params = _params(node)
    return bool(params) and sorted(a.id for a in passed) == sorted(params)


def _is_unguarded(node):
    """Takes a boundary-looking input (request, payload, ...) and never checks anything."""
    if not any(BOUNDARY_NAME.match(p) for p in _params(node)):
        return False
    for sub in ast.walk(node):
        if isinstance(sub, GUARDS):
            return False
        if isinstance(sub, ast.Call) and GUARD_CALL.search(_call_name(sub)):
            return False
    return True


def python_facts(source):
    """{def line: facts} for every function in a Python file; {} if it doesn't parse."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return {}
    return {node.lineno: {"length": node.end_lineno - node.lineno + 1, "nesting": _depth(node.body, 0),
                          "pass_through": _is_pass_through(node), "unguarded": _is_unguarded(node)}
            for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


# ---------- other languages (line heuristics) ----------

def symbol_spans(symbols, nlines):
    """{symbol id: (first line, last line)}. A symbol runs until the next symbol starts."""
    starts = sorted(s["line"] for s in symbols if s["line"] > 0)
    spans = {}
    for s in symbols:
        if s["line"] > 0:
            i = bisect.bisect_right(starts, s["line"])
            spans[s["id"]] = (s["line"], (starts[i] if i < len(starts) else nlines + 1) - 1)
    return spans


def brace_depth(lines, start, end):
    """Extra { } nesting inside a function. shortcut: braces in strings or comments skew it."""
    depth = deepest = 0
    for line in lines[start - 1:end]:
        for ch in line:
            if ch == "{":
                depth += 1
                deepest = max(deepest, depth)
            elif ch == "}":
                depth -= 1
    return max(deepest - 1, 0)


def next_code(lines, i):
    for line in lines[i + 1:i + 4]:
        if line.strip():
            return line.strip()
    return ""


def swallowed_errors(lines):
    """Line numbers of except/catch blocks with an empty body."""
    found = []
    for i, line in enumerate(lines):
        s = line.strip()
        after = next_code(lines, i)
        python_empty = re.match(r"except\b.*:\s*(pass|\.\.\.)\s*$", s) or (
            re.match(r"except\b.*:$", s) and after in ("pass", "..."))
        brace_empty = re.search(r"\bcatch\s*(\([^)]*\))?\s*\{\s*\}", s) or (
            re.search(r"\bcatch\s*(\([^)]*\))?\s*\{$", s) and after == "}")
        if python_empty or brace_empty:
            found.append(i + 1)
    return found


def cycle_groups(graph):
    """Groups of 2+ files that import each other, directly or through others (iterative Tarjan: no recursion limit)."""
    index, low, stack, on_stack, groups = {}, {}, [], set(), []
    for root in graph:
        if root in index:
            continue
        index[root] = low[root] = len(index)
        stack.append(root)
        on_stack.add(root)
        work = [(root, iter(graph.get(root, ())))]
        while work:
            node, children = work[-1]
            for child in children:
                if child not in index:
                    index[child] = low[child] = len(index)
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(graph.get(child, ()))))
                    break
                if child in on_stack:
                    low[node] = min(low[node], index[child])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[node])
                if low[node] == index[node]:
                    group = []
                    while True:
                        member = stack.pop()
                        on_stack.discard(member)
                        group.append(member)
                        if member == node:
                            break
                    if len(group) > 1:
                        groups.append(sorted(group))
    return groups


# ---------- per-file and per-function checks ----------

def _line(lines, n):
    return lines[n - 1] if 1 <= n <= len(lines) else ""


def symbol_checks(lines, sym, span, fact, words, plumbing):
    """(is_entry_point, warnings) for one function. Python uses its ast facts; other languages use spans."""
    name, line = sym["name"].lstrip(".").removesuffix("()"), sym["line"]
    mark = _line(lines, line - 1).strip()
    decorated = mark.startswith(("@", "#["))
    exported = _line(lines, line).lstrip().startswith("export")
    unused = words[name] <= 1
    entry = unused and not NOT_ENTRY_MARK.match(mark) and (decorated or bool(ENTRY_NAME.match(name)))
    found = []
    if unused and not plumbing and not (decorated or exported or ENTRY_NAME.match(name)
                                        or name.startswith(("test", "__"))):
        found.append(warning("orphan", line, f"{name} is never called or referenced"))
    if plumbing or (span is None and fact is None):
        return entry, found
    if fact:
        length, nesting = fact["length"], fact["nesting"]
        if fact["pass_through"]:
            found.append(warning("pass-through", line, f"{name} only passes its inputs on unchanged"))
        if fact["unguarded"]:
            found.append(warning("unvalidated-input", line, f"{name} takes outside input and never checks it"))
    else:
        start, end = span
        length, nesting = end - start + 1, brace_depth(lines, start, end)
    if length > MAX_FUNC_LINES:
        found.append(warning("long-function", line, f"{name} is {length} lines (limit {MAX_FUNC_LINES})"))
    if nesting > MAX_NESTING:
        found.append(warning("convoluted-logic", line,
                             f"{name} nests if/for/while {nesting} levels deep (limit {MAX_NESTING})"))
    return entry, found


def file_warnings(path, lines, data, words, loop):
    plumbing, found = data["plumbing"], []
    if not plumbing:
        if len(lines) > MAX_FILE_LINES:
            found.append(warning("overgrown-file", 0, f"{len(lines)} lines (limit {MAX_FILE_LINES})"))
        found += [warning("swallowed-error", n, "an except/catch block does nothing, so failures vanish")
                  for n in swallowed_errors(lines)]
    if loop:
        more = f" (+{len(loop) - LOOP_NAMES} more)" if len(loop) > LOOP_NAMES else ""
        found.append(warning("circular", 0, "imports loop back through " + ", ".join(loop[:LOOP_NAMES]) + more))
    facts = python_facts("\n".join(lines)) if path.endswith(".py") else {}
    spans = symbol_spans(data["symbols"], len(lines))
    for sym in data["symbols"]:
        if sym["kind"] != "function":
            sym["entry"] = False
            continue
        sym["entry"], more = symbol_checks(lines, sym, spans.get(sym["id"]), facts.get(sym["line"]), words, plumbing)
        found += more
    return sorted(found, key=lambda w: w["line"])


def analyze(info, sources, uses):
    """Adds plumbing, warnings and entry-point flags to each scanned file's info (mutates info). No AI, no network.

    info: {path: scan data with "symbols"}; sources: {path: text}; uses: {path: [paths it imports or calls]}.
    """
    words = Counter(w for text in sources.values() for w in WORD.findall(text))
    loops = {}
    for group in cycle_groups(uses):
        for member in group:
            loops[member] = [m for m in group if m != member]
    for path, data in info.items():
        data["plumbing"] = is_plumbing(path)
        data["warnings"] = file_warnings(path, sources[path].splitlines(), data, words, loops.get(path, []))
