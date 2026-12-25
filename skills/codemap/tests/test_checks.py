"""Unit tests for the zero-AI checks. Pure Python, no git or graphify needed.

Run with the same interpreter as the other tests, or any Python 3.9+:  python3 -m unittest discover -s tests
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import checks  # noqa: E402


def kinds(warnings):
    return {w["kind"] for w in warnings}


def func(sym_id, name, line):
    return {"id": sym_id, "name": name, "line": line, "kind": "function", "calls": []}


class PlumbingTest(unittest.TestCase):
    def test_barrels_types_generated_and_tests_are_plumbing(self):
        for path in ["src/index.ts", "pkg/__init__.py", "src/types.ts", "api/generated/client.ts", "tests/test_x.py",
                     "app/src/androidTest/java/FooTest.kt"]:
            with self.subTest(path=path):
                self.assertTrue(checks.is_plumbing(path))

    def test_ordinary_code_is_not_plumbing(self):
        for path in ["src/app.ts", "pkg/util.py", "lib/indexer.py"]:
            with self.subTest(path=path):
                self.assertFalse(checks.is_plumbing(path))


class SwallowedErrorTest(unittest.TestCase):
    def test_python_except_with_only_pass_is_flagged(self):
        lines = ["try:", "    load()", "except ValueError:", "    pass"]
        self.assertEqual(checks.swallowed_errors(lines), [3])

    def test_python_except_that_handles_the_error_is_not_flagged(self):
        lines = ["try:", "    load()", "except ValueError as e:", "    return log(e)"]
        self.assertEqual(checks.swallowed_errors(lines), [])

    def test_js_empty_catch_on_one_line_and_across_lines_is_flagged(self):
        self.assertEqual(checks.swallowed_errors(["try {", "  f();", "} catch (e) {}"]), [3])
        self.assertEqual(checks.swallowed_errors(["try {", "  f();", "} catch (e) {", "}"]), [3])

    def test_js_catch_that_logs_is_not_flagged(self):
        self.assertEqual(checks.swallowed_errors(["} catch (e) {", "  console.error(e);", "}"]), [])


class PythonFactsTest(unittest.TestCase):
    def test_nesting_counts_if_for_while_blocks(self):
        src = ("def f(x):\n    for a in x:\n        for b in a:\n            for c in b:\n"
               "                for d in c:\n                    print(d)\n")
        self.assertEqual(checks.python_facts(src)[1]["nesting"], 4)

    def test_elif_chain_counts_as_one_level(self):
        src = ("def f(x):\n    if x == 1:\n        return 1\n    elif x == 2:\n        return 2\n"
               "    elif x == 3:\n        return 3\n    else:\n        return 0\n")
        self.assertEqual(checks.python_facts(src)[1]["nesting"], 1)

    def test_pass_through_needs_every_parameter_forwarded_unchanged(self):
        self.assertTrue(checks.python_facts("def f(a, b):\n    return g(a, b)\n")[1]["pass_through"])
        self.assertFalse(checks.python_facts("def f(a):\n    return g(a + 1)\n")[1]["pass_through"])

    def test_unguarded_boundary_input_is_flagged_only_without_checks(self):
        self.assertTrue(checks.python_facts("def save(request):\n    return store(request)\n")[1]["unguarded"])
        guarded = "def save(request):\n    if not request:\n        raise ValueError\n    return store(request)\n"
        self.assertFalse(checks.python_facts(guarded)[1]["unguarded"])

    def test_unparseable_python_gives_no_facts(self):
        self.assertEqual(checks.python_facts("def broken(:\n"), {})


class BraceDepthTest(unittest.TestCase):
    def test_counts_blocks_inside_the_function_braces(self):
        lines = ["function f(x) {", "  if (x) {", "    if (x > 1) {", "      return 1;", "    }", "  }", "}"]
        self.assertEqual(checks.brace_depth(lines, 1, 7), 2)


class CycleTest(unittest.TestCase):
    def test_two_files_importing_each_other_form_a_group(self):
        self.assertEqual(checks.cycle_groups({"a": ["b"], "b": ["a"], "c": ["a"]}), [["a", "b"]])

    def test_a_chain_without_a_loop_has_no_group(self):
        self.assertEqual(checks.cycle_groups({"a": ["b"], "b": ["c"]}), [])

    def test_long_import_chain_does_not_hit_the_recursion_limit(self):
        n = 5000
        graph = {str(i): [str(i + 1)] for i in range(n)}
        graph[str(n)] = ["0"]
        groups = checks.cycle_groups(graph)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]), n + 1)


class AnalyzeTest(unittest.TestCase):
    def test_orphan_long_function_and_entry_point(self):
        body = "".join(f"    x{i} = {i}\n" for i in range(45))
        text = "def main():\n    long_one()\n\ndef long_one():\n" + body + "\ndef forgotten():\n    return 2\n"
        lines = text.splitlines()

        def line_of(prefix):
            return next(i for i, line in enumerate(lines, 1) if line.startswith(prefix))

        symbols = [func("1", "main()", line_of("def main")), func("2", "long_one()", line_of("def long_one")),
                   func("3", "forgotten()", line_of("def forgotten"))]
        info = {"m.py": {"symbols": symbols}}
        checks.analyze(info, {"m.py": text}, {"m.py": []})
        found = info["m.py"]["warnings"]
        self.assertIn("long-function", kinds(found))
        self.assertIn(("orphan", line_of("def forgotten")), [(w["kind"], w["line"]) for w in found])
        self.assertFalse(any(w["kind"] == "orphan" and "main" in w["text"] for w in found))
        self.assertTrue(symbols[0]["entry"])
        self.assertFalse(symbols[1]["entry"])

    def test_overgrown_file_is_flagged_but_not_plumbing(self):
        text = "x = 1\n" * 260
        app = {"symbols": []}
        index = {"symbols": []}
        info = {"app.py": app, "pkg/__init__.py": index}
        checks.analyze(info, {"app.py": text, "pkg/__init__.py": text}, {"app.py": [], "pkg/__init__.py": []})
        self.assertEqual(kinds(app["warnings"]), {"overgrown-file"})
        self.assertEqual(index["warnings"], [])

    def test_pass_through_and_unvalidated_boundary_are_flagged(self):
        text = "def save(request):\n    return store(request)\n"
        data = {"symbols": [func("1", "save()", 1)]}
        checks.analyze({"api.py": data}, {"api.py": text}, {"api.py": []})
        self.assertEqual(kinds(data["warnings"]), {"pass-through", "unvalidated-input", "orphan"})

    def test_convoluted_js_nesting_is_flagged(self):
        text = ("function f(x) {\n  if (x) {\n    if (x > 1) {\n      if (x > 2) {\n        if (x > 3) {\n"
                "          return 1;\n        }\n      }\n    }\n  }\n}\n")
        data = {"symbols": [func("1", "f()", 1)]}
        checks.analyze({"ui.js": data}, {"ui.js": text}, {"ui.js": []})
        self.assertIn("convoluted-logic", kinds(data["warnings"]))

    def test_circular_import_is_reported_on_both_files(self):
        info = {"a.py": {"symbols": []}, "b.py": {"symbols": []}}
        checks.analyze(info, {"a.py": "", "b.py": ""}, {"a.py": ["b.py"], "b.py": ["a.py"]})
        self.assertEqual(kinds(info["a.py"]["warnings"]), {"circular"})
        self.assertIn("b.py", info["a.py"]["warnings"][0]["text"])

    def test_big_import_loop_names_only_a_few_files(self):
        names = [f"f{i}.py" for i in range(9)]
        info = {n: {"symbols": []} for n in names}
        checks.analyze(info, {n: "" for n in names}, {n: [names[(i + 1) % 9]] for i, n in enumerate(names)})
        self.assertEqual(info["f0.py"]["warnings"][0]["text"],
                         "Circular Dependency: imports loop back through f1.py, f2.py, f3.py (+5 more)")

    def test_rust_tests_and_inline_helpers_are_not_entry_points(self):
        text = "#[tokio::test]\nfn on_press() {}\n#[inline]\nfn helper() {}\n#[tauri::command]\nfn save_note() {}\n"
        symbols = [func("1", "on_press()", 2), func("2", "helper()", 4), func("3", "save_note()", 6)]
        checks.analyze({"a.rs": {"symbols": symbols}}, {"a.rs": text}, {"a.rs": []})
        self.assertEqual([s["entry"] for s in symbols], [False, False, True])


if __name__ == "__main__":
    unittest.main()
