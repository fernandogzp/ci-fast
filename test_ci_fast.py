#!/usr/bin/env python3
"""Tests for ci-fast. Each one builds a throwaway git repository and runs the real script on it.

    python3 test_ci_fast.py

The ruff and shellcheck tests are skipped when that tool is not installed.
"""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = str(Path(__file__).resolve().parent / "ci-fast")
KEY = "AKIA" + "ABCDEFGHIJKLMNOP"          # shaped like a cloud access key; put together here so no scanner sees it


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

    def test_ruff_unparseable_output_reports_stderr_truncated_to_200_chars(self):
        import importlib.machinery
        import importlib.util
        import os
        from unittest import mock

        loader = importlib.machinery.SourceFileLoader("ci_fast_under_test", SCRIPT)
        spec = importlib.util.spec_from_loader("ci_fast_under_test", loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        with tempfile.TemporaryDirectory() as bin_dir:
            fake = Path(bin_dir) / "ruff"
            fake.write_text("#!/usr/bin/env python3\nimport sys\nsys.stdout.write('not json')\n"
                            "sys.stderr.write('e' * 250)\nsys.exit(1)\n", encoding="utf-8")
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}):
                result = module.ruff_findings(self.r.dir, "m.py", b"x = 1\n", [])
        self.assertEqual(result, [("ruff", 0, "e" * 200)])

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

    def test_systemd_line_with_unclosed_section_bracket_is_ignored(self):
        self.r.write("job.service", "[Broken\nExecStart=/bin/true\n")
        self.passes()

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
        self.r.write("pyproject.toml", "[lint]\nselect = [\"F401\"]\n")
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
        from unittest import mock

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
