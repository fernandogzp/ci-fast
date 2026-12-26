# ci-fast

A cheap gate for commits. Every check costs milliseconds, so it can run on every commit, and it blocks
only what the change adds.

## The idea

Most checkers judge the whole file. On an old codebase that means the first commit after you turn one on
fails for a hundred reasons that are not yours, and people learn to skip the hook.

`ci-fast` compares each changed file with its version before the change. A problem that was already there
passes. A problem the change adds blocks. The old debt stays visible with `--all`, and it never stands
between you and an unrelated fix.

## What it checks

- **Python**, with [ruff](https://docs.astral.sh/ruff/). It uses the repository's own ruff config if there is
  one. Without one it checks only for bugs: syntax errors and undefined names (`E9,F63,F7,F82`).
- **Shell scripts**, with shellcheck, errors only.
- **JSON, JSONL, TOML and YAML** must parse.
- **systemd units.** Unknown sections, and keys in the wrong section. `OnFailure=` under `[Service]` is
  accepted by systemd and silently ignored, so the alert you wired never fires.
- **Merge-conflict markers.**
- **Invisible characters**: bidi and zero-width characters that make code read differently from what it does.
- **Secret-shaped strings**: private key headers and a short list of well-known token formats. The value is
  never printed.
- **Files over 2 MB.**

## Three modes

```
ci-fast --staged          what is staged, compared with HEAD            (pre-commit)
ci-fast --base REV        the branch, compared with its merge base      (CI, or a review gate)
ci-fast --all             every tracked file, hard bugs only            (to see the old debt)
```

`-C DIR` runs it in another directory. The exit code is 1 when something blocks.

## A real session

This is the output of a script that prints each command and then runs it, in an empty directory. Nothing
below was typed by hand. `shop.py` starts with an old bug, an undefined name.

```
$ git init -q -b main . && printf "[Unit]\nDescription=nightly job\n\n[Service]\nExecStart=/usr/bin/true\n" > job.service
$ printf "def total(items):\n    return sum(prices)\n" > shop.py     # an old bug: "prices" is not defined
$ git add . && git commit -q -m "start" && echo committed
committed
$ echo "OnFailure=alert.service" >> job.service && git add job.service
$ ci-fast --staged; echo "exit code: $?"
job.service:6: systemd OnFailure= belongs in [Unit]; systemd ignores it in [Service]
ci-fast: 1 problem(s) in 0.1s — fix them, or skip once with --no-verify
exit code: 1
$ git restore --staged --worktree job.service
$ printf "\n\nTAX = 0.19\n" >> shop.py && git add shop.py           # a change that adds no new problem
$ ci-fast --staged; echo "exit code: $?"
ci-fast: clean (0.0s)
exit code: 0
$ printf "\n\ndef pay():\n    return charge(card)\n" >> shop.py && git add shop.py
$ ci-fast --staged; echo "exit code: $?"
shop.py:9: F821 Undefined name `charge`
shop.py:9: F821 Undefined name `card`
ci-fast: 2 problem(s) in 0.0s — fix them, or skip once with --no-verify
exit code: 1
$ ci-fast --all; echo "exit code: $?"
shop.py:2: F821 Undefined name `prices`
shop.py:9: F821 Undefined name `charge`
shop.py:9: F821 Undefined name `card`
ci-fast: 3 problem(s) in 0.1s — fix them, or skip once with --no-verify
exit code: 1
```

What to read in it:

- A systemd key in the wrong section blocks the commit.
- A change to `shop.py` that adds no problem passes, although the old undefined name is still in the file.
- A change that adds two new undefined names blocks, and only those two are reported.
- `--all` shows all three.

## Install

It is one Python file. Copy `ci-fast` to a directory in your `PATH`.

For a pre-commit hook, copy [`hooks/pre-commit`](hooks/pre-commit) to `.git/hooks/pre-commit` and make it
executable, or call `ci-fast --staged` from the hook you already have.

## Requirements

- git and Python 3.11 or newer (it uses `tomllib`).
- Optional: ruff, shellcheck, PyYAML. When one is missing, its check is skipped without a message.

Tested in two places: my machine (Python 3.12.3, ruff 0.15.5, shellcheck 0.9.0, git version 2.43.0, Ubuntu 24.04,
arm64) and GitHub's ubuntu-24.04 runner on every push.

## Tests

The same lint and tests run on GitHub on every push: see [`.github/workflows/ci.yml`](.github/workflows/ci.yml).

`python3 test_ci_fast.py` builds a throwaway git repository for each test and runs the real script on it.
This is its real output:

```
test_a_removed_line_is_not_flagged_as_an_added_line (__main__.CiFast.test_a_removed_line_is_not_flagged_as_an_added_line) ... ok
test_added_lines_with_a_bad_rev_range_returns_empty_instead_of_raising (__main__.CiFast.test_added_lines_with_a_bad_rev_range_returns_empty_instead_of_raising) ... ok
test_added_secret_blocks_and_is_not_printed (__main__.CiFast.test_added_secret_blocks_and_is_not_printed) ... ok
test_all_mode_blocks_secret_in_non_fixture_file (__main__.CiFast.test_all_mode_blocks_secret_in_non_fixture_file) ... ok
test_all_mode_ignores_secret_in_fixture_file (__main__.CiFast.test_all_mode_ignores_secret_in_fixture_file) ... ok
test_all_mode_reads_every_tracked_file (__main__.CiFast.test_all_mode_reads_every_tracked_file) ... ok
test_all_mode_report_first_line_number (__main__.CiFast.test_all_mode_report_first_line_number) ... ok
test_all_mode_reports_ruff_problems (__main__.CiFast.test_all_mode_reports_ruff_problems) ... ok
test_base_mode_judges_the_whole_branch (__main__.CiFast.test_base_mode_judges_the_whole_branch) ... ok
test_broken_json_blocks (__main__.CiFast.test_broken_json_blocks) ... ok
test_broken_json_reports_line_zero (__main__.CiFast.test_broken_json_reports_line_zero) ... ok
test_broken_toml_blocks (__main__.CiFast.test_broken_toml_blocks) ... ok
test_check_without_mode_arguments_scans_all_tracked_files (__main__.CiFast.test_check_without_mode_arguments_scans_all_tracked_files) ... ok
test_clean_change_passes (__main__.CiFast.test_clean_change_passes) ... ok
test_conflict_marker_blocks (__main__.CiFast.test_conflict_marker_blocks) ... ok
test_file_exactly_at_the_size_limit_passes (__main__.CiFast.test_file_exactly_at_the_size_limit_passes) ... ok
test_file_grown_past_the_limit_from_exactly_the_limit_blocks (__main__.CiFast.test_file_grown_past_the_limit_from_exactly_the_limit_blocks) ... ok
test_file_with_shell_shebang_is_checked (__main__.CiFast.test_file_with_shell_shebang_is_checked) ... ok
test_help_says_what_the_program_is (__main__.CiFast.test_help_says_what_the_program_is) ... ok
test_invisible_character_blocks (__main__.CiFast.test_invisible_character_blocks) ... ok
test_json_that_was_already_broken_passes (__main__.CiFast.test_json_that_was_already_broken_passes) ... ok
test_jsonl_parse_error_reports_the_bad_line_number (__main__.CiFast.test_jsonl_parse_error_reports_the_bad_line_number) ... ok
test_large_file_blocks (__main__.CiFast.test_large_file_blocks) ... ok
test_large_file_reports_line_zero (__main__.CiFast.test_large_file_reports_line_zero) ... ok
test_large_file_size_message_uses_kb_from_the_limit (__main__.CiFast.test_large_file_size_message_uses_kb_from_the_limit) ... ok
test_mode_argument_is_required (__main__.CiFast.test_mode_argument_is_required) ... ok
test_nul_after_the_binary_prefix_is_not_skipped (__main__.CiFast.test_nul_after_the_binary_prefix_is_not_skipped) ... ok
test_parse_error_message_keeps_at_most_200_chars (__main__.CiFast.test_parse_error_message_keeps_at_most_200_chars) ... ok
test_parse_problem_jsonl_returns_the_line_prefixed_error (__main__.CiFast.test_parse_problem_jsonl_returns_the_line_prefixed_error) ... ok
test_repo_ruff_config_is_used_when_present (__main__.CiFast.test_repo_ruff_config_is_used_when_present) ... ok
test_ruff_blocks_only_what_the_change_adds (__main__.CiFast.test_ruff_blocks_only_what_the_change_adds) ... ok
test_ruff_unparseable_output_reports_stderr_truncated_to_200_chars (__main__.CiFast.test_ruff_unparseable_output_reports_stderr_truncated_to_200_chars) ... ok
test_secret_already_committed_does_not_block_a_later_change (__main__.CiFast.test_secret_already_committed_does_not_block_a_later_change) ... ok
test_shell_script_without_shebang_is_checked (__main__.CiFast.test_shell_script_without_shebang_is_checked) ... ok
test_shell_syntax_error_blocks (__main__.CiFast.test_shell_syntax_error_blocks) ... ok
test_staged_ruff_config_is_used_before_it_is_committed (__main__.CiFast.test_staged_ruff_config_is_used_before_it_is_committed) ... ok
test_systemd_key_already_misplaced_does_not_block_a_later_change (__main__.CiFast.test_systemd_key_already_misplaced_does_not_block_a_later_change) ... ok
test_systemd_key_in_the_wrong_section_blocks (__main__.CiFast.test_systemd_key_in_the_wrong_section_blocks) ... ok
test_systemd_line_with_unclosed_section_bracket_is_ignored (__main__.CiFast.test_systemd_line_with_unclosed_section_bracket_is_ignored) ... ok
test_systemd_reports_the_real_line_number (__main__.CiFast.test_systemd_reports_the_real_line_number) ... ok
test_the_time_it_reports_is_the_time_it_took (__main__.CiFast.test_the_time_it_reports_is_the_time_it_took) ... ok
test_valid_systemd_unit_has_no_problems (__main__.CiFast.test_valid_systemd_unit_has_no_problems) ... ok

----------------------------------------------------------------------
Ran 42 tests in 10.637s

OK
```

To see that the tests can fail, I removed the secret check in a copy of the script. One test went red.

## Limits

- **It is not a secret scanner.** It knows a handful of token shapes. Use a real scanner as well.
- **The comparison counts messages.** A file with two copies of the same problem and a change that removes
  one and adds another passes, because the count did not grow.
- **Moving code can look like adding it.** For conflict markers, invisible characters and secrets it reads
  the added lines of the diff, so a line that moves counts as added.
- **Test fixtures are treated differently.** Paths under `tests/`, `test/` or `fixtures/` may contain
  invisible characters, and in `--all` mode their secret-shaped strings are ignored.
- **Binary files are skipped**, and so is YAML when PyYAML is not installed.
- **`--all` finds Python bugs only with ruff installed.**
- **It does not run tests.** It is the cheap gate. The expensive one is still yours to run.
- Tools like pre-commit and lefthook run many checkers for you. This is one file that does a few checks
  and judges them against the previous version.

## Licence

MIT. See [LICENSE](LICENSE).

Fernando Gutiérrez Pardo
