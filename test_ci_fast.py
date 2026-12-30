#!/usr/bin/env python3
"""Tests for ci-fast. Each one builds a throwaway git repository and runs the real script on it.

    python3 test_ci_fast.py

The ruff and shellcheck tests are skipped when that tool is not installed.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = str(Path(__file__).resolve().parent / "ci-fast")
KEY = "AKIA" + "ABCDEFGHIJKLMNOP"          # shaped like a cloud access key; put together here so no scanner sees it
TOKEN = "ghp_" + "a1B2" * 9               # the same for a GitHub token


class Repo:
    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="ci-fast-test-")
        self.git("init", "-q", "-b", "main")
        self.write("README.md", "hello\n")
        self.commit("start")

    def git(self, *args):
        cmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=t", "-c", "user.email=t@example.org",
               "-c", "commit.gpgsign=false", *args]
        return subprocess.run(cmd, cwd=self.dir, capture_output=True, text=True, check=True).stdout

    def write(self, name, text):
        path = Path(self.dir) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.git("add", name)

    def commit(self, msg):
        self.git("commit", "-q", "-m", msg)

    def run(self, *args):
        r = subprocess.run([sys.executable, SCRIPT, *args, "-C", self.dir], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class CiFast(unittest.TestCase):
    def setUp(self):
        self.r = Repo()
        self.addCleanup(self.r.close)

    def blocked(self, code, *args):
        rc, out = self.r.run(*(args or ("--staged",)))
        self.assertEqual(rc, 1, out)
        self.assertIn(f" {code} ", out)
        return out

    def passes(self, *args):
        rc, out = self.r.run(*(args or ("--staged",)))
        self.assertEqual(rc, 0, out)
        self.assertIn("ci-fast: clean", out)

    def test_clean_change_passes(self):
        self.r.write("notes.txt", "nothing wrong here\n")
        self.passes()

    def test_added_secret_blocks_and_is_not_printed(self):
        self.r.write("config.txt", f"key = {KEY}\n")
        out = self.blocked("secret")
        self.assertNotIn(KEY, out)

    def test_secret_already_committed_does_not_block_a_later_change(self):
        self.r.write("config.txt", f"key = {KEY}\nname = a\n")
        self.r.commit("old debt")
        self.r.write("config.txt", f"key = {KEY}\nname = b\n")
        self.passes()

    def test_conflict_marker_blocks(self):
        self.r.write("a.txt", "<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> other\n")
        self.blocked("conflict")

    def test_invisible_character_blocks(self):
        self.r.write("a.py", "x = 'a" + chr(0x202E) + "b'\n")
        self.blocked("bidi")

    def test_broken_json_blocks(self):
        self.r.write("data.json", '{"a": 1,}\n')
        self.blocked("parse")

    def test_json_that_was_already_broken_passes(self):
        self.r.write("data.json", '{"a": 1,}\n')
        self.r.commit("old debt")
        self.r.write("data.json", '{"a": 2,}\n')
        self.passes()

    def test_broken_toml_blocks(self):
        self.r.write("conf.toml", "a = \n")
        self.blocked("parse")

    def test_systemd_key_in_the_wrong_section_blocks(self):
        self.r.write("job.service", "[Unit]\nDescription=job\n\n[Service]\nExecStart=/bin/true\nOnFailure=alert.service\n")
        out = self.blocked("systemd")
        self.assertIn("OnFailure= belongs in [Unit]", out)

    def test_large_file_blocks(self):
        self.r.write("big.txt", "x" * (2 * 1024 * 1024 + 1))
        self.blocked("size")

    def test_large_file_reports_line_zero(self):
        self.r.write("big.txt", "x" * (2 * 1024 * 1024 + 1))
        out = self.blocked("size")
        self.assertIn("big.txt:0: size", out)

    def test_file_grown_past_the_limit_from_exactly_the_limit_blocks(self):
        limit = 2 * 1024 * 1024
        self.r.write("big.txt", "x" * limit)
        self.r.commit("file exactly at the limit")
        self.r.write("big.txt", "x" * (limit + 1))
        self.blocked("size")

    def test_check_without_mode_arguments_scans_all_tracked_files(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("ci_fast_under_test", SCRIPT)
        spec = importlib.util.spec_from_loader("ci_fast_under_test", loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        self.r.write("data.json", "{broken\n")
        self.r.commit("broken json, nothing staged")
        problems = module.check(self.r.dir)
        self.assertTrue(any(code == "parse" for _, _, code, _ in problems), problems)

    def test_base_mode_judges_the_whole_branch(self):
        self.r.git("checkout", "-q", "-b", "work")
        self.r.write("a.txt", "fine\n")
        self.r.commit("one")
        self.r.write("b.txt", "=======\n")
        self.r.commit("two")
        self.blocked("conflict", "--base", "main")

    def test_all_mode_reads_every_tracked_file(self):
        self.r.write("data.json", "{broken\n")
        self.r.commit("broken json")
        self.blocked("parse", "--all")

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_ruff_blocks_only_what_the_change_adds(self):
        self.r.write("m.py", "def f():\n    return missing_one\n")
        self.r.commit("old debt: an undefined name")
        self.r.write("m.py", "def f():\n    return missing_one\n\n\nX = 1\n")
        self.passes()
        self.r.write("m.py", "def f():\n    return missing_one\n\n\ndef g():\n    return missing_two\n")
        out = self.blocked("F821")
        self.assertIn("missing_two", out)
        self.assertNotIn("missing_one", out)

    def test_ruff_unparseable_output_reports_both_ends_of_a_long_stderr(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("ci_fast_under_test", SCRIPT)
        spec = importlib.util.spec_from_loader("ci_fast_under_test", loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        with tempfile.TemporaryDirectory() as bin_dir:
            fake = Path(bin_dir) / "ruff"
            fake.write_text("#!/usr/bin/env python3\nimport sys\nsys.stdout.write('not json')\n"
                            "sys.stderr.write('ruff failed: selct ' + 'e' * 600 + ' the reason')\nsys.exit(1)\n", encoding="utf-8")
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}):
                result = module.ruff_findings(self.r.dir, "m.py", b"x = 1\n", [])
        (tool, line, why), = result
        self.assertEqual((tool, line, len(why)), ("ruff", 0, 400))
        self.assertTrue(why.startswith("ruff failed: selct eee") and why.endswith("eee the reason"), why)

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck is not installed")
    def test_shell_syntax_error_blocks(self):
        self.r.write("run.sh", "#!/bin/bash\nif true; then\n  echo hi\n")
        rc, out = self.r.run("--staged")
        self.assertEqual(rc, 1, out)
        self.assertIn(" SC", out)

    def test_broken_json_reports_line_zero(self):
        self.r.write("data.json", '{"a": 1,}\n')
        out = self.blocked("parse")
        self.assertIn("data.json:0: parse", out)

    def test_systemd_key_already_misplaced_does_not_block_a_later_change(self):
        self.r.write("job.service",
                     "[Unit]\nDescription=job\n\n[Service]\nExecStart=/bin/true\nOnFailure=alert.service\n")
        self.r.commit("old debt: misplaced OnFailure")
        self.r.write("job.service",
                     "[Unit]\nDescription=job\n\n[Service]\nExecStart=/bin/false\nOnFailure=alert.service\n")
        self.passes()

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck is not installed")
    def test_shell_script_without_shebang_is_checked(self):
        self.r.write("run.sh", "if true; then\n  echo hi\n")
        rc, out = self.r.run("--staged")
        self.assertEqual(rc, 1, out)
        self.assertIn(" SC", out)

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck is not installed")
    def test_file_with_shell_shebang_is_checked(self):
        self.r.write("run", "#!/bin/bash\nif true; then\n  echo hi\n")
        rc, out = self.r.run("--staged")
        self.assertEqual(rc, 1, out)
        self.assertIn(" SC", out)

    def test_systemd_reports_the_real_line_number(self):
        self.r.write("job.service",
                     "[Unit]\nDescription=job\n\n[Service]\nExecStart=/bin/true\nOnFailure=alert.service\n")
        out = self.blocked("systemd")
        self.assertIn("job.service:6: systemd OnFailure= belongs in [Unit]", out)

    def test_a_section_header_without_its_bracket_blocks(self):
        rc, out = self.unit("[Service\nExecStart=/bin/true\nOnFailure=x\n")
        self.assertEqual(rc, 1)
        self.assertIn("job.service:1: systemd broken section header", out)
        self.assertEqual(out.count("job.service:"), 1)

    def test_valid_systemd_unit_has_no_problems(self):
        self.r.write("job.service", "[Unit]\nDescription=job\n\n[Service]\nExecStart=/bin/true\n")
        self.passes()

    def test_file_exactly_at_the_size_limit_passes(self):
        limit = 2 * 1024 * 1024
        self.r.write("big.txt", "x" * limit)
        self.passes()

    def test_large_file_size_message_uses_kb_from_the_limit(self):
        self.r.write("big.txt", "x" * (2 * 1024 * 1024 + 1))
        out = self.blocked("size")
        self.assertIn("big.txt:0: size 2048 KB file", out)

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_repo_ruff_config_is_used_when_present(self):
        for name in ("ruff.toml", ".ruff.toml", "pyproject.toml"):
            self.r.write(name, "[lint]\nselect = [\"F401\"]\n")
        self.r.commit("add ruff config")
        self.r.write("m.py", "import os\n")
        self.blocked("F401")

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_staged_ruff_config_is_used_before_it_is_committed(self):
        self.r.write("pyproject.toml", "[tool.ruff.lint]\nselect = [\"F401\"]\n")
        self.r.write("m.py", "import os\n")
        self.blocked("F401")

    def test_nul_after_the_binary_prefix_is_not_skipped(self):
        self.r.write("data.json", '{"a": "' + "x" * 7993 + "\0" + '"}\n')
        self.blocked("parse")

    def test_all_mode_report_first_line_number(self):
        self.r.write("a.txt", "<<<<<<< HEAD\nmine\n")
        out = self.blocked("conflict", "--all")
        self.assertIn("a.txt:1: conflict", out)

    def test_all_mode_blocks_secret_in_non_fixture_file(self):
        self.r.write("config.txt", f"key = {KEY}\n")
        self.r.commit("committed secret")
        out = self.blocked("secret", "--all")
        self.assertNotIn(KEY, out)

    def test_all_mode_ignores_secret_in_fixture_file(self):
        self.r.write("tests/fixture.txt", f"key = {KEY}\n")
        self.r.commit("fixture secret")
        self.passes("--all")

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_all_mode_reports_ruff_problems(self):
        self.r.write("m.py", "def f():\n    return missing_one\n")
        self.r.commit("undefined name")
        out = self.blocked("F821", "--all")
        self.assertIn("missing_one", out)

    def test_added_lines_with_a_bad_rev_range_returns_empty_instead_of_raising(self):
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader("ci_fast_under_test", SCRIPT)
        spec = importlib.util.spec_from_loader("ci_fast_under_test", loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        self.assertEqual(module.added_lines(self.r.dir, "README.md", ["no-such-rev..HEAD"]), [])

    def test_a_removed_line_is_not_flagged_as_an_added_line(self):
        self.r.write("config.txt", f"key = {KEY}\nkeep = 1\n")
        self.r.commit("old debt: secret-shaped string in the file")
        self.r.write("config.txt", "keep = 1\n")  # the change only removes a line
        rc, out = self.r.run("--staged")
        self.assertEqual(rc, 0, out)
        self.assertIn("ci-fast: clean", out)

    def test_help_says_what_the_program_is(self):
        r = subprocess.run([sys.executable, SCRIPT, "--help"], capture_output=True, text=True)
        self.assertIn("ci-fast — the cheap gate", r.stdout)

    def test_mode_argument_is_required(self):
        r = subprocess.run([sys.executable, SCRIPT, "-C", self.r.dir], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("is required", r.stderr)

    def test_jsonl_parse_error_reports_the_bad_line_number(self):
        self.r.write("data.jsonl", '{"a": 1}\n{"b": 2}\nnot json\n')
        out = self.blocked("parse")
        self.assertIn("data.jsonl:0: parse line 3:", out)

    def test_parse_problem_jsonl_returns_the_line_prefixed_error(self):
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader("ci_fast_under_test", SCRIPT)
        spec = importlib.util.spec_from_loader("ci_fast_under_test", loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        result = module.parse_problem("data.jsonl", '{"a": 1}\nnot json\n')
        self.assertIsNotNone(result)
        self.assertTrue(result.startswith("line 2: "), result)

    def test_parse_error_message_keeps_at_most_200_chars(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("ci_fast_under_test", SCRIPT)
        spec = importlib.util.spec_from_loader("ci_fast_under_test", loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        with mock.patch.object(module.json, "loads", side_effect=ValueError("e" * 250)):
            result = module.parse_problem("data.json", "{}")
        self.assertEqual(result, "e" * 200)

    def test_the_time_it_reports_is_the_time_it_took(self):
        self.r.write("notes.txt", "nothing wrong\n")
        rc, out = self.r.run("--staged")
        self.assertEqual(rc, 0, out)
        import re
        m = re.search(r"clean \(([0-9.]+)s\)", out)
        self.assertIsNotNone(m, out)
        self.assertLess(float(m.group(1)), 600)

    def test_all_mode_ruff_problems_name_the_file_relative_to_the_repo(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("ci_fast_under_test", SCRIPT)
        spec = importlib.util.spec_from_loader("ci_fast_under_test", loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        self.r.write("m.py", "def f():\n    return missing_one\n")
        self.r.commit("undefined name")
        with tempfile.TemporaryDirectory() as bin_dir:
            fake = Path(bin_dir) / "ruff"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json\n"
                "import os\n"
                "base = os.path.realpath(os.getcwd())\n"
                "print(json.dumps([{'filename': os.path.join(base, 'm.py'),\n"
                "                   'location': {'row': 2, 'column': 12},\n"
                "                   'code': 'F821',\n"
                "                   'message': 'Undefined name `missing_one'}]))\n",
                encoding="utf-8")
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}):
                problems = module.check(self.r.dir)
        hits = [p for p in problems if p[2] == "F821"]
        self.assertTrue(hits, problems)
        path, row = hits[0][0], hits[0][1]
        self.assertEqual((path, row), ("m.py", 2))

    def test_all_mode_ruff_output_names_the_file_relative_to_the_repo(self):
        self.r.write("m.py", "def f():\n    return missing_one\n")
        self.r.commit("undefined name")
        with tempfile.TemporaryDirectory() as bin_dir:
            fake = Path(bin_dir) / "ruff"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json\n"
                "import os\n"
                "base = os.path.realpath(os.getcwd())\n"
                "print(json.dumps([{'filename': os.path.join(base, 'm.py'),\n"
                "                   'location': {'row': 2, 'column': 12},\n"
                "                   'code': 'F821',\n"
                "                   'message': 'Undefined name `missing_one'}]))\n",
                encoding="utf-8")
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}):
                rc, out = self.r.run("--all")
        self.assertEqual(rc, 1, out)
        hits = [line for line in out.splitlines() if "F821" in line]
        self.assertTrue(hits, out)
        for line in hits:
            self.assertTrue(line.startswith("m.py:2: F821"), out)
        self.assertNotIn(self.r.dir, out)

    def test_unknown_base_revision_fails_instead_of_reporting_clean(self):
        rc, out = self.r.run("--base", "no-such-rev")
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn("ci-fast: clean", out)

    def test_main_returns_zero_on_a_clean_run(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("ci_fast_under_test", SCRIPT)
        spec = importlib.util.spec_from_loader("ci_fast_under_test", loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        self.r.write("notes.txt", "nothing wrong here\n")
        with mock.patch.object(sys, "argv", ["ci-fast", "--staged", "-C", self.r.dir]):
            rc = module.main()
        self.assertEqual(rc, 0)

    # --- --all reports the hard bugs ---

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck is not installed")
    def test_all_mode_reports_a_shell_syntax_error(self):
        self.r.write("run.sh", "#!/bin/bash\nif true; then\n  echo hi\n")
        self.r.commit("broken shell")
        rc, out = self.r.run("--all")
        self.assertEqual(rc, 1, out)
        self.assertIn("run.sh:", out)

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_all_mode_reports_a_python_syntax_error(self):
        self.r.write("m.py", "def f(:\n")
        self.r.commit("broken python")
        rc, out = self.r.run("--all")
        self.assertEqual(rc, 1, out)
        self.assertIn("m.py:1:", out)

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_all_mode_checks_a_python_script_without_an_extension(self):
        self.r.write("tool", "#!/usr/bin/env python3\ndef f(:\n")
        self.r.commit("broken script")
        rc, out = self.r.run("--all")
        self.assertEqual(rc, 1, out)
        self.assertIn("tool:2:", out)

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_a_script_that_names_python_by_path_is_checked(self):
        self.r.write("tool", "#!/usr/bin/python3\nmissing_one\n")
        self.blocked("F821")

    # --- what is staged is what is read ---

    def test_staged_secret_is_found_from_a_subdirectory(self):
        self.r.write("sub/config.txt", f"key = {KEY}\n")
        for args, cwd in ((["--staged"], f"{self.r.dir}/sub"), (["--staged", "-C", "sub"], self.r.dir)):
            r = subprocess.run([sys.executable, SCRIPT, *args], cwd=cwd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("sub/config.txt:1: secret", r.stdout)

    def test_staged_secret_is_found_with_an_external_diff(self):
        self.r.git("config", "diff.external", "true")
        self.r.write("config.txt", f"key = {KEY}\n")
        self.blocked("secret")

    def test_staged_secret_is_found_with_a_textconv(self):
        self.r.git("config", "diff.hide.textconv", "true")
        self.r.write(".gitattributes", "*.txt diff=hide\n")
        self.r.write("config.txt", f"key = {KEY}\n")
        self.blocked("secret")

    def test_secret_in_a_line_that_starts_with_two_plus_signs_blocks(self):
        self.r.write("config.txt", f"++ key = {KEY}\n")
        self.blocked("secret")

    def test_secret_after_a_line_separator_character_blocks(self):
        self.r.write("config.txt", "a" + chr(0x2028) + f"key = {KEY}\n")
        out = self.blocked("secret")
        self.assertIn("config.txt:1: secret", out)

    def test_secret_in_a_file_that_replaces_a_symlink_blocks(self):
        os.symlink("README.md", f"{self.r.dir}/link")
        self.r.git("add", "link")
        self.r.commit("a symlink")
        os.remove(f"{self.r.dir}/link")
        self.r.write("link", f"key = {KEY}\n")
        self.blocked("secret")

    def test_secret_in_a_file_with_pathspec_characters_in_its_name_blocks(self):
        oid = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.r.dir, input=f"{KEY}\n",
                             capture_output=True, text=True, check=True).stdout.strip()
        for name in (":(x)", "1:x"):
            self.r.git("update-index", "--add", "--cacheinfo", f"100644,{oid},{name}")
        out = self.blocked("secret")
        self.assertIn(":(x):1: secret", out)
        self.assertIn("1:x:1: secret", out)

    # --- private keys ---

    def test_private_key_headers_block(self):
        for n, kind in enumerate(("PGP PRIVATE KEY BLOCK", "ENCRYPTED PRIVATE KEY", "PRIVATE KEY",
                                  "OPENSSH PRIVATE KEY")):
            self.r.write(f"k{n}.txt", "-----BEGIN " + kind + "-----\n")
        out = self.blocked("secret")
        for n in range(4):
            self.assertIn(f"k{n}.txt:1: secret", out)

    def test_its_own_source_holds_no_secret_shaped_string(self):
        for name in (SCRIPT, __file__):
            self.r.write(Path(name).name, Path(name).read_text(encoding="utf-8"))
        rc, out = self.r.run("--staged")
        self.assertNotIn(" secret ", out)

    # --- a check that could not run is not a clean check ---

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_a_broken_ruff_config_blocks(self):
        for n, config in enumerate(("line-lenght = 3\n", '[lint]\nselect = ["NOPE"]\n')):
            self.r.write("ruff.toml", config)
            self.r.commit(f"broken config {n}")
            self.r.write("m.py", f"X = missing_{n}\n")
            for mode in ("--staged", "--all"):
                rc, out = self.r.run(mode)
                self.assertEqual(rc, 1, out)
                self.assertIn(" ruff ", out)

    def test_a_shellcheck_that_fails_blocks(self):
        self.r.write("run.sh", "echo a\n")
        self.r.commit("a script")
        self.r.write("run.sh", "echo b\n")
        with tempfile.TemporaryDirectory() as bin_dir:
            fake = Path(bin_dir) / "shellcheck"
            fake.write_text("#!/bin/sh\necho 'cannot run' >&2\nexit 3\n", encoding="utf-8")
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}):
                for mode in ("--staged", "--all"):
                    rc, out = self.r.run(mode)
                    self.assertEqual(rc, 1, out)
                    self.assertIn("cannot run", out)

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_a_file_whose_name_starts_with_a_dash_is_checked(self):
        self.r.write("README.md", "x\n")
        Path(self.r.dir, "-x.py").write_text("X = 1\n", encoding="utf-8")
        self.r.git("add", "--", "-x.py")
        self.r.commit("a dash name")
        Path(self.r.dir, "-x.py").write_text("X = missing_one\n", encoding="utf-8")
        self.r.git("add", "--", "-x.py")
        self.blocked("F821")

    def test_a_file_whose_name_is_not_utf8_is_checked(self):
        oid = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.r.dir, input=f"{KEY}\n",
                             capture_output=True, text=True, check=True).stdout.strip()
        subprocess.run(["git", "update-index", "--add", "--cacheinfo", b"100644," + oid.encode() + b",caf\xe9.txt"],
                       cwd=self.r.dir, check=True)
        out = self.blocked("secret")
        self.assertIn("caf", out)

    # --- no token in the output ---

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_a_ruff_message_does_not_print_a_token(self):
        self.r.write("m.py", f"X = {TOKEN}\n")
        for mode in ("--staged", "--all"):
            out = self.blocked("F821", mode)
            self.assertNotIn(TOKEN, out)
            self.assertNotIn(TOKEN[:20], out)

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_a_token_with_dashes_is_not_printed_in_pieces(self):
        for start in ("sk-" + "ant-api03-", "xox" + "b-"):
            tail = "Zq9" * 12
            self.r.write("m.py", f"X = {start}{tail}\n")
            out = self.blocked("secret")
            self.assertNotIn(tail, out)
            self.assertIn("m.py:1: secret", out)

    # --- the repository's own ruff config ---

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_a_pyproject_without_a_ruff_table_does_not_widen_the_rules(self):
        self.r.write("pyproject.toml", '[project]\nname = "a"\nversion = "1"\n')
        self.r.write("m.py", "import os\n")
        self.passes()

    # --- no false blocks ---

    def test_a_markdown_heading_is_not_a_conflict_marker(self):
        self.r.write("doc.md", "Title\n=======\n")
        self.r.write("doc.rst", "Title\n=======\n")
        self.passes()

    def test_a_real_conflict_in_markdown_blocks(self):
        self.r.write("doc.md", "<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> other\n")
        out = self.blocked("conflict")
        self.assertIn("doc.md:3: conflict", out)

    def test_a_byte_order_mark_at_the_start_passes(self):
        self.r.write("data.json", chr(0xFEFF) + "{}\n")
        self.r.write("a.txt", chr(0xFEFF) + "hello\n")
        self.passes()

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_python_in_another_encoding_is_checked_not_refused(self):
        head = b"# -*- coding: latin-1 -*-\nx = \"caf\xe9\"\n"
        with open(os.path.join(self.r.dir, "a.py"), "wb") as f:
            f.write(head)
        self.r.git("add", "a.py")
        self.passes()
        with open(os.path.join(self.r.dir, "a.py"), "wb") as f:
            f.write(head + b"print(missing_one)\n")
        self.r.git("add", "a.py")
        self.assertIn("missing_one", self.blocked("F821"))

    def raw(self, name, data):
        path = os.path.join(self.r.dir, name)
        with open(path, "wb") as f:
            f.write(data)
        self.r.git("add", name)

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_a_declared_encoding_is_used_and_a_missing_or_wrong_one_blocks(self):
        good = {"shift_jis": "\u8868", "gbk": "\u4f60\u597d", "cp1251": "\u0434\u0430", "latin-1": "caf\u00e9"}
        for codec, word in good.items():
            self.raw("a.py", f'# coding: {codec}\nx = "{word}"\n'.encode(codec))
            for mode in ("--staged", "--all"):
                self.passes(mode)
            self.raw("a.py", f'# coding: {codec}\nx = "{word}"\nprint(missing_one)\n'.encode(codec))
            for mode in ("--staged", "--all"):
                self.assertIn("missing_one", self.blocked("F821", mode))
        for head in (b"# notes\n", b"# coding: utf-8\n", b"# coding: no-such-codec\n"):
            self.raw("a.py", head + b'x = "caf\xe9"\n')          # Python refuses each of these
            for mode in ("--staged", "--all"):
                self.assertEqual(self.blocked("ruff", mode).count("a.py:"), 1)

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_no_piece_of_a_token_is_printed_where_the_token_itself_is_not_reported(self):
        tail = "Zq9" * 12
        line = f"X = sk-ant-{'api03'}-{tail}\n"
        self.r.write("tests/t.py", line)
        self.assertNotIn(tail, self.blocked("F821", "--all"))
        self.r.write("t.py", line)
        self.r.commit("it was there before")
        self.r.write("t.py", line + "y = 1\n" + line)
        self.assertNotIn(tail, self.blocked("secret"))

    def unit(self, text, name="job.service"):
        self.r.write(name, text)
        return self.r.run("--staged")

    def test_a_key_in_the_wrong_section_of_a_unit(self):
        for name, text, key, home, where in (
                ("a.service", "[Unit]\nExecStart=/bin/true\n", "ExecStart", "Service", "Unit"), ("a.service", "[Service]\nWantedBy=x\n", "WantedBy", "Install", "Service"),
                ("a.service", "[Service]\nRequisite=x\n", "Requisite", "Unit", "Service"), ("a.service", "[Service]\nConditionHost=x\n", "ConditionHost", "Unit", "Service"),
                ("a.timer", "[Unit]\nOnCalendar=daily\n", "OnCalendar", "Timer", "Unit"), ("a.service", "[Install]\nAfter=x\n", "After", "Unit", "Install"),
                ("a.timer", "[Timer]\nStartLimitBurst=3\n", "StartLimitBurst", "Unit", "Timer"), ("a.service", "\ufeff[Service]\nOnFailure=x\n", "OnFailure", "Unit", "Service")):
            rc, out = self.unit(text, name)
            self.assertEqual(rc, 1, (text, out))
            self.assertIn(f"{key}= belongs in [{home}]; systemd ignores it in [{where}]", out)

    def test_private_keys_of_other_programs_block(self):
        for head in ("---- BEGIN SSH2 {}PRIVATE KEY ----".format("ENCRYPTED "), "---- BEGIN SSH2 {}PRIVATE KEY ----".format(""), "PuTTY-User-Key-File-{}: ssh-ed25519".format(3)):
            self.r.write("key.txt", head + "\nx\n")
            self.assertIn("key.txt:1", self.blocked("secret"))
        self.r.write("key.txt", "---- BEGIN SSH2 PUBLIC KEY ----\n")
        self.passes()

    def test_a_comment_behind_a_section_header_blocks(self):
        rc, out = self.unit("[Unit]\nDescription=x\n[Service] # the service\nOnFailure=x\n")
        self.assertEqual(rc, 1)
        self.assertIn("job.service:3: systemd broken section header", out)

    def test_a_key_before_the_first_section_of_a_unit(self):
        rc, out = self.unit("OnFailure=x\n[Service]\nExecStart=/bin/true\n")
        self.assertEqual(rc, 1)
        self.assertIn("job.service:1: systemd OnFailure= stands before the first section", out)

    def test_what_systemd_takes_passes(self):
        for name, text in (("a.service", "# After=x\n[Unit]\nDescription=x\n[Service]\nStartLimitBurst=3\nStartLimitInterval=10\nExecStart=/bin/echo a \\\n  After=b \\\n# note\n  WantedBy=c\n"
                            "Environment=After=1\nUnheardOf=1\n[Install]\nWantedBy=default.target\n[X-Mine]\nAfter=x\n"),
                           ("a.timer", "[Timer]\nOnCalendar=daily\nPersistent=true\nUnit=b.service\n[Install]\nWantedBy=timers.target\n"),
                           ("a.path", "[Path]\nPathChanged=/x\n"), ("a.socket", "[Socket]\nListenStream=1\nAccept=yes\n")):
            rc, out = self.unit(text, name)
            self.assertEqual(rc, 0, (name, out))

    def test_where_the_value_of_a_unit_ends(self):
        end = "\n[Install]\nWantedBy=default.target\n"
        for name, body, bad in (("an empty line ends it", "ExecStart=/bin/echo a \\\n  b \\\n\n[Install]\nWantedBy=default.target\n", None),
                                ("... and what follows is read", "ExecStart=/bin/echo a \\\n\nOnFailure=x\n", "OnFailure"),
                                ("a space behind the backslash ends it", "ExecStart=/bin/echo a \\ \nOnFailure=x\n", "OnFailure"),
                                ("two backslashes are a letter", "ExecStart=/bin/echo a \\\\\nOnFailure=x\n", "OnFailure"),
                                ("a comment in between does not end it", "ExecStart=/bin/echo a \\\n# note\n  OnFailure=x\n" + end, None)):
            rc, out = self.unit("[Service]\n" + body)
            self.assertEqual(rc, 1 if bad else 0, (name, out))
            if bad:
                self.assertIn(f"{bad}= belongs in [Unit]", out)

    def test_other_files_that_end_in_service_pass_and_nothing_of_them_is_printed(self):
        avahi = '<?xml version="1.0" standalone=\'no\'?>\n<service-group>\n  <service><type>_x._tcp</type><port n="1">80</port></service>\n</service-group>\n'
        for text in (avahi, '{% set name = "x" %}\n[Service]\nExecStart=/bin/true\n'):
            self.assertEqual(self.unit(text)[0], 0, text)
        rc, out = self.unit("QUJDREVGR0g=\n[Service]\nExecStart=/bin/true\n")
        self.assertNotIn("QUJD", out)

    def test_direction_marks_pass_in_a_file_with_right_to_left_text(self):
        for name, text in (("he.json", '{"a": "\u05e9\u05dc\u05d5\u05dd \u200eGitHub\u200e!",\n "b": "\u200eGitHub\u200e"}\n'), ("README.ar.md", "\u0645\u0631\u062d\u0628\u0627 \u200fci-fast\u061c\n")):
            self.r.write(name, text)
            self.passes()
            self.r.write(name, text + "x \u202e y\n" if name.endswith("md") else text.replace("GitHub", "Git\u202eHub", 1))
            self.blocked("bidi")
            self.r.git("rm", "-qf", name)

    def test_marks_that_turn_the_reading_direction_block_and_joiners_pass(self):
        for mark in "\u200e\u200f\u061c\u202e\u2066\u200b":
            self.r.write("a.txt", f"x = {mark}1\n")
            self.assertIn("a.txt:1", self.blocked("bidi"))
        self.r.write("a.txt", "a family: \U0001f468\u200d\U0001f469 and a joiner\u200c here\n")
        self.passes()

    def test_an_extension_in_capitals_is_the_same_kind_of_file(self):
        for name, text in (("a.JSON", "{"), ("a.Yaml", "a: ["), ("a.JSONL", "{}\n{\n")):
            self.r.write(name, text)
            self.assertIn(name, self.blocked("parse"))
            self.r.git("rm", "-qf", name)

    def test_an_old_yaml_value_that_does_not_load_does_not_hide_new_broken_syntax(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("PyYAML is not installed")
        for old in ("v: {{ x }}\n", "d: 0000-00-00\n", "? [a, b]\n: 1\n"):
            with self.subTest(old):
                self.r.write("v.yaml", old)
                self.r.commit("old")
                self.r.write("v.yaml", old + "c: 1\n")
                self.passes()                                   # its old debt is not the change's
                self.r.write("v.yaml", old + "b: [\n")
                self.blocked("parse")

    def test_a_yaml_value_that_does_not_load_names_its_line(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("PyYAML is not installed")
        for value in ("0000-00-00", "2025-02-30", "!!timestamp soon", '!!int ""'):
            self.r.write("v.yaml", f"a: 1\nb: {value}\n")
            self.assertIn("(line 2)", self.blocked("parse"), value)

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_no_piece_of_a_token_where_a_lone_carriage_return_ends_a_line(self):
        tail = "Zq9" * 12
        line = f"X = sk-ant-{'api03'}-{tail}"
        for text in (f"# title\r\r\n\r\r\n{line}\r\r\n", f"y = 1\r{line}\r"):
            self.raw("a.py", text.encode())
            for mode in ("--staged", "--all"):
                self.assertNotIn(tail, self.blocked("secret", mode))

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_an_accent_after_the_coding_declaration_is_fine(self):
        self.raw("a.py", b"# -*- coding: latin-1 -*- caf\xe9\nx = 1\n")
        for mode in ("--staged", "--all"):
            self.passes(mode)

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_no_piece_of_a_token_from_a_notebook_or_an_untracked_file(self):
        tail = "Zq9" * 12
        cells = [{"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": [line]}
                 for line in ("x = 1", f"X = sk-ant-{'api03'}-{tail}")]
        self.r.write("n.ipynb", json.dumps({"cells": cells, "metadata": {"language_info": {"name": "python"}}, "nbformat": 4, "nbformat_minor": 5}, indent=1))
        out = self.blocked("F821", "--all")
        self.assertNotIn(tail, out)
        self.assertIn("message not shown", out)
        self.r.git("rm", "-q", "--cached", "n.ipynb")
        os.remove(os.path.join(self.r.dir, "n.ipynb"))
        with open(os.path.join(self.r.dir, "scratch.py"), "w", encoding="utf-8") as f:
            f.write(f"X = sk-ant-{'api03'}-{tail}\n")
        self.assertNotIn(tail, self.blocked("F821", "--all"))

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_all_leaves_out_what_the_ruff_config_excludes_in_any_encoding(self):
        self.r.write("ruff.toml", 'extend-exclude = ["vendor"]\n')
        os.makedirs(os.path.join(self.r.dir, "vendor"))
        self.raw("vendor/old.py", b"# coding: latin-1\nx = 'caf\xe9'\nprint 'hi'\n")
        self.raw("vendor/older.py", b"x = 'caf\xe9'\n")
        self.passes("--all")
        self.raw("mine.py", b"# coding: latin-1\nx = 'caf\xe9'\nprint 'hi'\n")
        self.assertIn("mine.py:3:", self.blocked("invalid-syntax", "--all"))

    def test_a_parser_says_nothing_about_a_file_with_a_token(self):
        self.r.write("c.json", '{"a": ' + TOKEN + "}\n")
        for mode in ("--staged", "--all"):
            self.assertIn("c.json:0: parse message not shown", self.blocked("parse", mode))

    def test_a_link_in_place_of_a_file_is_not_read_as_code(self):
        self.r.write("lib/x.py", "x = 1\n")
        self.r.write("lib/c.json", "{}\n")
        self.r.write("x.py", "x = 1\n")
        self.r.write("c.json", "{}\n")
        self.r.commit("files")
        for name in ("x.py", "c.json"):
            os.remove(os.path.join(self.r.dir, name))
            os.symlink("lib/" + name, os.path.join(self.r.dir, name))
        self.r.git("add", "-A")
        self.r.write("notes.txt", "not json\n")
        for name in ("new.json", "new.py"):
            os.symlink("notes.txt", os.path.join(self.r.dir, name))
        self.r.git("add", "-A")
        for mode in ("--staged", "--all"):
            self.passes(mode)

    def test_yaml_that_does_not_load_blocks(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("PyYAML is not installed")
        for text, why in (("a: 1\nversion: {{ version }}\n", "found unhashable key (line 2)"), ("a: 2026-99-99\n", "month must be in 1..12 (line 1)"),
                          ("a: [\n", "(line 2)")):
            self.r.write("v.yaml", text)
            self.assertIn(why, self.blocked("parse"))
        for text in ("a: !Sub '${x}'\nb: !GetAtt [a, b]\nc: !Ref\n  d: 1\n",
                     "emoji_index: !!python/name:material.extensions.emoji.twemoji\n",
                     "<<: !include common.yaml\na: 1\n", "<<: [!include a.yaml, {b: 1}]\na: 1\n", "x: &a {b: 1}\ny:\n  <<: *a\n",
                     "%TAG !u! tag:unity3d.com,2011:\n--- !u!1 &1\nGameObject:\n  m_Name: x\n", "- =\n", "a: !<tag:example.org,2026:x> 1\n"):
            with self.subTest(text):
                self.r.write("v.yaml", text)
                self.passes()

    def test_yaml_with_a_custom_tag_passes_and_broken_yaml_blocks(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("PyYAML is not installed")
        self.r.write("t.yaml", "a: !Ref thing\n")
        self.passes()
        self.r.write("bad.yaml", "a: [\n")
        self.blocked("parse")

    def test_tsconfig_may_have_comments_and_other_json_may_not(self):
        self.r.write("tsconfig.json", '{\n  // paths\n  "paths": {"@/*": ["./*"]},\n  /* more */\n  "a": "//",\n}\n')
        self.passes()
        self.r.write("data.json", '{ // no\n}\n')
        self.r.write("tsconfig.base.json", '{"a" 1}\n')
        out = self.blocked("parse")
        self.assertIn("data.json:0: parse", out)
        self.assertIn("tsconfig.base.json:0: parse", out)

    def test_moving_a_file_with_old_debt_passes(self):
        self.r.write("data.json", '{"a": 1,}\n')
        self.r.write("config.txt", f"key = {KEY}\nb\nc\nd\n")
        self.r.commit("old debt")
        self.r.git("mv", "data.json", "moved.json")
        self.r.git("mv", "config.txt", "moved.txt")
        self.passes()
        self.r.write("moved.txt", f"key = {KEY}\nb\nc\nd\nkey = {KEY}\n")
        out = self.blocked("secret")
        self.assertIn("moved.txt:5: secret", out)
        self.assertNotIn("moved.txt:1:", out)

    def test_renaming_a_file_into_a_checked_type_checks_all_of_it(self):
        self.r.write("data.txt", '{"a": 1,}\n')
        self.r.commit("not json yet")
        self.r.git("mv", "data.txt", "data.json")
        self.blocked("parse")

    # --- it says why it cannot run ---

    def test_an_unknown_base_says_so_without_a_traceback(self):
        rc, out = self.r.run("--base", "no-such-rev")
        self.assertEqual(rc, 2, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("no-such-rev", out)

    def test_without_tomllib_it_still_runs_and_says_toml_was_not_checked(self):
        code = ("import runpy, sys; sys.modules['tomllib'] = None; sys.argv = sys.argv[1:]; "
                "runpy.run_path(sys.argv[0], run_name='__main__')")
        self.r.write("conf.toml", "a = \n")
        self.r.write("sub/a.txt", "x\n")
        r = subprocess.run([sys.executable, "-c", code, SCRIPT, "--staged", "-C", f"{self.r.dir}/sub"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("TOML not checked", r.stderr)
    def test_non_unit_path_is_ignored_by_the_checker(self):
        self.r.write("notes.txt", "[Foo]\nOnFailure=x\n")
        self.passes()

    def test_x_dash_section_prefix_passes_the_checker(self):
        self.r.write("job.service",
                     "[Unit]\nDescription=job\n\n[X-Custom]\nFoo=1\n\n[Service]\nExecStart=/bin/true\n")
        self.passes()

    def test_unknown_section_in_a_unit_blocks(self):
        self.r.write("job.service",
                     "[Unit]\nDescription=job\n\n[Foo]\nExecStart=/bin/true\n")
        out = self.blocked("systemd")
        self.assertIn("unknown section [Foo] for a .service unit", out)

if __name__ == "__main__":
    unittest.main(verbosity=2)
