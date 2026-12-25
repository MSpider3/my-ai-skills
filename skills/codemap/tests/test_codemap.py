"""Run with graphify's Python:  $(head -1 $(which graphify) | tr -d '#!') -m unittest discover -s tests"""
import contextlib
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "codemap.py"
spec = importlib.util.spec_from_file_location("codemap", SCRIPT)
codemap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(codemap)


def sh(cwd, *args):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


def make_repo(tmp):
    root = Path(tmp)
    (root / "util.py").write_text("def greet(name):\n    return 'hi ' + name\n")
    (root / "main.py").write_text("from util import greet\n\ndef run():\n    print(greet('a'))\n")
    sh(root, "git", "init", "-q")
    sh(root, "git", "add", ".")
    sh(root, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first")
    return root


def read(root, name):
    return json.loads((root / "codemap" / name).read_text())


class CodemapTest(unittest.TestCase):
    def test_scan_finds_functions_calls_and_untracked_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            (root / "new.py").write_text("def added():\n    pass\n")

            codemap.main(["scan", "--root", str(root)])

            scan = read(root, "scan.json")
            self.assertEqual(sorted(scan["files"]), ["main.py", "new.py", "util.py"])
            util_syms = {s["name"]: s for s in scan["files"]["util.py"]["symbols"]}
            self.assertIn("greet()", util_syms)
            run = next(s for s in scan["files"]["main.py"]["symbols"] if s["name"] == "run()")
            self.assertIn(util_syms["greet()"]["id"], run["calls"])
            self.assertIn("util.py", scan["files"]["main.py"]["uses"])
            self.assertEqual(scan["changed"], {"new.py": {"status": "new", "added": 2, "removed": 0, "diff": ""}})
            self.assertEqual(sorted(scan["todo"]), ["main.py", "new.py", "util.py"])
            self.assertEqual((root / "codemap" / ".gitignore").read_text(), "*\n")

    def test_build_merges_batches_escapes_html_and_prunes_unknown_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            codemap.main(["scan", "--root", str(root)])
            batch = root / "codemap" / "notes" / "b1.json"
            batch.parent.mkdir()
            batch.write_text(json.dumps({
                "features": [{"name": "Greeting", "summary": "Says hi </script>", "files": ["util.py", "gone.py"]}],
                "flows": [{"name": "Say hi", "steps": [{"file": "main.py", "symbol": "run()", "text": "starts"}]}],
                "files": {
                    "util.py": {"summary": "Builds greetings", "symbols": {"greet()": "Adds hi"},
                                "issues": [{"line": 2, "level": "low", "text": "no type hints"}]},
                    "gone.py": {"summary": "deleted file"},
                },
            }))

            codemap.main(["build", "--root", str(root)])

            notes = read(root, "notes.json")
            self.assertFalse(batch.exists())
            self.assertNotIn("gone.py", notes["files"])
            self.assertEqual(notes["features"][0]["files"], ["util.py"])
            self.assertTrue(notes["files"]["util.py"]["_hash"])
            page = (root / "codemap" / "index.html").read_text()
            self.assertIn("Builds greetings", page)
            self.assertNotIn("Says hi </script>", page)
            self.assertIn("Says hi \\u003c/script>", page)

    def test_rescan_only_todos_files_changed_since_described(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            codemap.main(["scan", "--root", str(root)])
            (root / "codemap" / "notes").mkdir()
            (root / "codemap" / "notes" / "all.json").write_text(json.dumps({"files": {
                p: {"summary": "x"} for p in ["main.py", "util.py"]}}))
            codemap.main(["build", "--root", str(root)])
            (root / "util.py").write_text("def greet(name):\n    return 'hello ' + name\n")

            codemap.main(["scan", "--root", str(root)])

            scan = read(root, "scan.json")
            self.assertEqual(scan["todo"], ["util.py"])
            self.assertEqual(list(scan["changed"]), ["util.py"])
            self.assertIn("+    return 'hello ' + name", scan["changed"]["util.py"]["diff"])

    def test_without_ai_notes_uses_doc_comments_and_groups_by_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            (root / "src" / "net").mkdir(parents=True)
            (root / "src" / "net" / "client.rs").write_text(
                "//! Talks to the music API.\n\n/// Fetches one page of songs.\n#[inline]\npub fn fetch_page() {}\n")
            (root / "tools.py").write_text('"""Small helpers."""\n\ndef slug(x):\n    """Make a URL-safe name."""\n    return x\n')

            codemap.main(["scan", "--root", str(root)])
            codemap.main(["build", "--root", str(root)])

            scan = read(root, "scan.json")
            client = scan["files"]["src/net/client.rs"]
            self.assertEqual(client["doc"], "Talks to the music API.")
            self.assertEqual(client["symbols"][0]["doc"], "Fetches one page of songs.")
            self.assertEqual(scan["files"]["tools.py"]["doc"], "Small helpers.")
            self.assertEqual(next(s for s in scan["files"]["tools.py"]["symbols"] if s["name"] == "slug()")["doc"],
                             "Make a URL-safe name.")
            page = (root / "codemap" / "index.html").read_text()
            self.assertIn('"name": "src/net"', page)
            md = (root / "codemap" / "CODEMAP.md").read_text()
            self.assertIn("src/net/\n- `client.rs` — Talks to the music API.", md)  # folder written once

    def test_auto_is_silent_noop_until_repo_has_a_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)

            codemap.main(["auto", "--root", str(root)])
            self.assertFalse((root / "codemap").exists())

            codemap.main(["scan", "--root", str(root)])
            (root / "util.py").write_text("def greet(name):\n    return 'yo ' + name\n")
            codemap.main(["auto", "--root", str(root)])
            self.assertIn("util.py", read(root, "scan.json")["changed"])
            self.assertTrue((root / "codemap" / "index.html").exists())
            stamp = (root / "codemap" / "stamp.txt").read_text()

            codemap.main(["auto", "--root", str(root)])  # nothing changed since: skip the rebuild
            self.assertEqual((root / "codemap" / "stamp.txt").read_text(), stamp)

    def test_auto_keeps_the_folders_the_map_was_limited_to(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            (root / "lib").mkdir()
            (root / "lib" / "a.py").write_text("def a():\n    pass\n")

            codemap.main(["scan", "--root", str(root), "lib"])
            (root / "lib" / "a.py").write_text("def a():\n    return 1\n")
            codemap.main(["auto", "--root", str(root)])

            self.assertEqual(list(read(root, "scan.json")["files"]), ["lib/a.py"])

    def test_auto_outside_git_does_not_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            codemap.main(["auto", "--root", tmp])  # hooks run everywhere; must never raise

    def test_non_ascii_and_renamed_files_are_mapped_and_shown_as_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            codemap.main(["scan", "--root", str(root)])
            (root / "café.py").write_text("def c():\n    pass\n")
            sh(root, "git", "mv", "util.py", "helpers.py")
            sh(root, "git", "add", ".")
            sh(root, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "rename")

            codemap.main(["scan", "--root", str(root)])

            scan = read(root, "scan.json")
            self.assertIn("café.py", scan["files"])
            self.assertIn("helpers.py", scan["changed"])
            self.assertIn("café.py", scan["changed"])

    def test_function_without_docstring_does_not_steal_the_next_ones(self):
        lines = ["def a(): pass", "def b():", '    """Doc of b."""', "    return 1",
                 "def c(x,", "      y):", '    """Doc of c."""']
        self.assertEqual(codemap.symbol_doc(lines, 1), "")
        self.assertEqual(codemap.symbol_doc(lines, 2), "Doc of b.")
        self.assertEqual(codemap.symbol_doc(lines, 5), "Doc of c.")

    def test_scanning_one_folder_keeps_notes_for_files_outside_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            codemap.main(["scan", "--root", str(root)])
            (root / "codemap" / "notes").mkdir()
            (root / "codemap" / "notes" / "n.json").write_text(json.dumps({
                "features": [{"name": "Main", "files": ["main.py"]}], "files": {"main.py": {"summary": "Runs it"}}}))
            codemap.main(["build", "--root", str(root)])
            (root / "lib").mkdir()
            (root / "lib" / "a.py").write_text("def a():\n    pass\n")

            codemap.main(["scan", "--root", str(root), "lib"])
            codemap.main(["build", "--root", str(root)])

            notes = read(root, "notes.json")
            self.assertEqual(notes["files"]["main.py"]["summary"], "Runs it")
            self.assertEqual(notes["features"][0]["files"], ["main.py"])
            self.assertNotIn('"name": "Main"', (root / "codemap" / "index.html").read_text())

    def test_wrongly_typed_note_fields_stop_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            codemap.main(["scan", "--root", str(root)])
            (root / "codemap" / "notes").mkdir()
            for bad in ({"files": {"util.py": {"issues": "none"}}}, {"files": {"util.py": {"summary": 3}}},
                        {"flows": [{"name": "f", "steps": "x"}]}, {"files": {"util.py": {"symbols": {"greet()": 1}}}}):
                (root / "codemap" / "notes" / "b.json").write_text(json.dumps(bad))
                with self.assertRaises(SystemExit, msg=bad):
                    codemap.main(["build", "--root", str(root)])

    def test_bad_batch_json_stops_build_and_keeps_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            codemap.main(["scan", "--root", str(root)])
            bad = root / "codemap" / "notes" / "bad.json"
            bad.parent.mkdir()
            bad.write_text("{not json")

            with self.assertRaises(SystemExit) as err:
                codemap.main(["build", "--root", str(root)])

            self.assertIn("bad.json", str(err.exception))
            self.assertTrue(bad.exists())


class ChecksIntegrationTest(unittest.TestCase):
    def test_scan_flags_swallowed_errors_skips_plumbing_and_ranks_hubs_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            (root / "pkg").mkdir()
            (root / "pkg" / "__init__.py").write_text("from util import greet\n")
            (root / "try_it.py").write_text("def load():\n    try:\n        return int('x')\n    except ValueError:\n"
                                            "        pass\n")

            codemap.main(["scan", "--root", str(root)])

            scan = read(root, "scan.json")
            swallowed = [w["line"] for w in scan["files"]["try_it.py"]["warnings"] if w["kind"] == "swallowed-error"]
            self.assertEqual(swallowed, [4])
            self.assertTrue(scan["files"]["pkg/__init__.py"]["plumbing"])
            self.assertNotIn("pkg/__init__.py", scan["todo"])
            self.assertLess(scan["todo"].index("util.py"), scan["todo"].index("try_it.py"))

    def test_auto_prints_must_fix_warnings_for_changed_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            body = "".join(f"    x{i} = {i}\n" for i in range(45))
            (root / "big.py").write_text("def big():\n" + body + "    return 1\n")
            codemap.main(["scan", "--root", str(root)])

            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                codemap.main(["auto", "--root", str(root)])

            self.assertIn("big.py:1 Long Function", err.getvalue())

    def test_bridges_logic_steps_and_failure_paths_reach_the_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            codemap.main(["scan", "--root", str(root)])
            (root / "codemap" / "notes").mkdir()
            (root / "codemap" / "notes" / "turn.json").write_text(json.dumps({
                "features": [{"name": "Greeting", "domain": "Core Logic", "pitch": "Builds greetings.",
                              "files": ["util.py"]}],
                "bridges": [{"from": "main.py::run()", "to": "util.py::greet()", "via": "POST /api/greet"}],
                "flows": [{"name": "Say hi", "steps": [{"file": "main.py", "symbol": "run()", "text": "starts"}],
                           "failure_paths": [{"symptom": "No greeting printed", "origin": "util.py:2",
                                              "why": "name is empty"}]}],
                "files": {"util.py": {"summary": "Builds greetings", "symbols": {"greet()": {
                    "text": "Adds hi", "pitch": "Makes the greeting.",
                    "logic_steps": [{"lines": [2, 2], "kind": "step", "text": "Build the string"}]}}}},
            }))

            codemap.main(["build", "--root", str(root)])

            md = (root / "codemap" / "CODEMAP.md").read_text()
            self.assertIn("## Greeting · Core Logic", md)
            self.assertIn("via POST /api/greet", md)
            self.assertIn("If No greeting printed: check `util.py:2` — name is empty", md)
            self.assertNotIn("Build the string", md)  # recipes stay on the page; an agent reads the code itself
            page = (root / "codemap" / "index.html").read_text()
            self.assertIn("Build the string", page)
            self.assertIn('"note": "Adds hi"', page)

    def test_codemap_md_stays_small_and_issues_go_to_their_own_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            (root / "try_it.py").write_text("def load():\n    try:\n        return int('x')\n    except ValueError:\n"
                                            "        pass\n")
            (root / "zoo.py").write_text("def lonely():\n    return 1\n")
            codemap.main(["scan", "--root", str(root)])
            (root / "codemap" / "notes").mkdir()
            (root / "codemap" / "notes" / "a.json").write_text(json.dumps({
                "features": [{"name": "Greeting", "summary": "Says hi.", "files": ["util.py"]}],
                "flows": [{"name": "Say hi", "summary": "Prints a greeting."}],
                "files": {"util.py": {"summary": "Builds greetings"}}}))

            codemap.main(["build", "--root", str(root)])

            md = (root / "codemap" / "CODEMAP.md").read_text()
            issues = (root / "codemap" / "ISSUES.md").read_text()
            self.assertIn("try_it.py:4", md)  # high severity stays visible
            self.assertNotIn("Orphan Symbol", md)
            self.assertIn("zoo.py:1", issues)
            self.assertIn("try_it.py:4", issues)
            self.assertIn("- `util.py` — Builds greetings\n", md)  # described files don't repeat function names
            self.assertIn("lonely()", md)  # undescribed files do: names are the only clue
            self.assertLess(md.index("Say hi"), md.index("lonely()"))  # most useful parts first

    def test_bad_logic_step_kind_or_bridge_stops_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            codemap.main(["scan", "--root", str(root)])
            (root / "codemap" / "notes").mkdir()
            bad_step = {"files": {"util.py": {"symbols": {"greet()": {
                "text": "x", "logic_steps": [{"lines": [1, 2], "kind": "magic", "text": "t"}]}}}}}
            bad_bridge = {"bridges": [{"from": "a", "to": "b"}]}
            bad_failure = {"flows": [{"name": "f", "failure_paths": [{"symptom": "s"}]}]}
            for bad in (bad_step, bad_bridge, bad_failure):
                (root / "codemap" / "notes" / "b.json").write_text(json.dumps(bad))
                with self.assertRaises(SystemExit, msg=bad):
                    codemap.main(["build", "--root", str(root)])


if __name__ == "__main__":
    unittest.main()
