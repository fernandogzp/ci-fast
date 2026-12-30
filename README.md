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
  one (`ruff.toml`, `.ruff.toml`, or a `pyproject.toml` with a `[tool.ruff]` table). Without one it checks only for
  bugs: syntax errors and undefined names (`E9,F63,F7,F82`). A script without `.py` counts if its first line
  names Python.
- **Shell scripts** (`.sh`, or a first line that names `sh` or `bash`), with shellcheck, errors only.
- **JSON, JSONL, TOML and YAML** must load. Custom YAML tags such as `!Ref` pass, and what they stand for is not checked.
  `tsconfig*.json`, `jsconfig*.json`, `devcontainer.json` and `.vscode/*.json` may hold comments and trailing commas.
- **systemd units.** Unknown sections, a broken section header, and keys in the wrong section or before the first one. `OnFailure=` under `[Service]` is
  accepted by systemd and silently ignored, so the alert you wired never fires.
- **Merge-conflict markers.** A line of `=======` alone is a heading in a `.md` or `.rst` file that holds no other
  marker.
- **Invisible characters**: bidi and zero-width characters that make code read differently from what it does. The two joiners
  that emoji and some scripts need (U+200C, U+200D) pass, and so do plain direction marks in a file with Hebrew or Arabic text.
- **Secret-shaped strings**: private key headers and a short list of well-known token formats. The value is
  never printed: what ruff says about that line, or a parser about that file, is not shown either.
- **Files over 2 MB.**

## Three modes

```
ci-fast --staged          what is staged, compared with HEAD            (pre-commit)
ci-fast --base REV        the branch, compared with its merge base      (CI, or a review gate)
ci-fast --all             every tracked file, hard bugs only            (to see the old debt)
```

`-C DIR` runs it in another directory. It always checks the whole repository, from any directory inside it.

The exit code is 1 when something blocks. A ruff or shellcheck that is installed but fails (a broken config, a crash)
blocks too, because a check that did not run is not a clean one. The exit code is 2 when `ci-fast` cannot run at all:
no git repository, or an unknown `REV`.

A renamed file is compared with its old version, so moving old debt does not block. If the rename changes the
extension, the whole file is checked.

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

- git and Python 3.9 or newer. TOML is checked only from 3.11 on (it needs `tomllib`); before that, a repository
  with TOML files gets a line that says they were not checked.
- Optional: ruff, shellcheck, PyYAML. When one is missing, its check is skipped without a message.

Tested in two places: my machine (Python 3.12.3, ruff 0.15.5, shellcheck 0.9.0, git version 2.43.0, Ubuntu 24.04,
arm64) and GitHub's ubuntu-24.04 runner on every push.

## Tests

The same lint and tests run on GitHub on every push: see [`.github/workflows/ci.yml`](.github/workflows/ci.yml).

`python3 test_ci_fast.py` builds a throwaway git repository for each test and runs the real script on it.
This is its real output:

```
test_a_broken_ruff_config_blocks (__main__.CiFast.test_a_broken_ruff_config_blocks) ... ok
test_a_byte_order_mark_at_the_start_passes (__main__.CiFast.test_a_byte_order_mark_at_the_start_passes) ... ok
test_a_comment_behind_a_section_header_blocks (__main__.CiFast.test_a_comment_behind_a_section_header_blocks) ... ok
test_a_declared_encoding_is_used_and_a_missing_or_wrong_one_blocks (__main__.CiFast.test_a_declared_encoding_is_used_and_a_missing_or_wrong_one_blocks) ... ok
test_a_file_whose_name_is_not_utf8_is_checked (__main__.CiFast.test_a_file_whose_name_is_not_utf8_is_checked) ... ok
test_a_file_whose_name_starts_with_a_dash_is_checked (__main__.CiFast.test_a_file_whose_name_starts_with_a_dash_is_checked) ... ok
test_a_key_before_the_first_section_of_a_unit (__main__.CiFast.test_a_key_before_the_first_section_of_a_unit) ... ok
test_a_key_in_the_wrong_section_of_a_unit (__main__.CiFast.test_a_key_in_the_wrong_section_of_a_unit) ... ok
test_a_link_in_place_of_a_file_is_not_read_as_code (__main__.CiFast.test_a_link_in_place_of_a_file_is_not_read_as_code) ... ok
test_a_markdown_heading_is_not_a_conflict_marker (__main__.CiFast.test_a_markdown_heading_is_not_a_conflict_marker) ... ok
test_a_parser_says_nothing_about_a_file_with_a_token (__main__.CiFast.test_a_parser_says_nothing_about_a_file_with_a_token) ... ok
test_a_pyproject_without_a_ruff_table_does_not_widen_the_rules (__main__.CiFast.test_a_pyproject_without_a_ruff_table_does_not_widen_the_rules) ... ok
test_a_real_conflict_in_markdown_blocks (__main__.CiFast.test_a_real_conflict_in_markdown_blocks) ... ok
test_a_removed_line_is_not_flagged_as_an_added_line (__main__.CiFast.test_a_removed_line_is_not_flagged_as_an_added_line) ... ok
test_a_ruff_message_does_not_print_a_token (__main__.CiFast.test_a_ruff_message_does_not_print_a_token) ... ok
test_a_script_that_names_python_by_path_is_checked (__main__.CiFast.test_a_script_that_names_python_by_path_is_checked) ... ok
test_a_section_header_without_its_bracket_blocks (__main__.CiFast.test_a_section_header_without_its_bracket_blocks) ... ok
test_a_shellcheck_that_fails_blocks (__main__.CiFast.test_a_shellcheck_that_fails_blocks) ... ok
test_a_token_with_dashes_is_not_printed_in_pieces (__main__.CiFast.test_a_token_with_dashes_is_not_printed_in_pieces) ... ok
test_a_yaml_value_that_does_not_load_names_its_line (__main__.CiFast.test_a_yaml_value_that_does_not_load_names_its_line) ... ok
test_added_lines_with_a_bad_rev_range_returns_empty_instead_of_raising (__main__.CiFast.test_added_lines_with_a_bad_rev_range_returns_empty_instead_of_raising) ... ok
test_added_secret_blocks_and_is_not_printed (__main__.CiFast.test_added_secret_blocks_and_is_not_printed) ... ok
test_all_leaves_out_what_the_ruff_config_excludes_in_any_encoding (__main__.CiFast.test_all_leaves_out_what_the_ruff_config_excludes_in_any_encoding) ... ok
test_all_mode_blocks_secret_in_non_fixture_file (__main__.CiFast.test_all_mode_blocks_secret_in_non_fixture_file) ... ok
test_all_mode_checks_a_python_script_without_an_extension (__main__.CiFast.test_all_mode_checks_a_python_script_without_an_extension) ... ok
test_all_mode_ignores_secret_in_fixture_file (__main__.CiFast.test_all_mode_ignores_secret_in_fixture_file) ... ok
test_all_mode_reads_every_tracked_file (__main__.CiFast.test_all_mode_reads_every_tracked_file) ... ok
test_all_mode_report_first_line_number (__main__.CiFast.test_all_mode_report_first_line_number) ... ok
test_all_mode_reports_a_python_syntax_error (__main__.CiFast.test_all_mode_reports_a_python_syntax_error) ... ok
test_all_mode_reports_a_shell_syntax_error (__main__.CiFast.test_all_mode_reports_a_shell_syntax_error) ... ok
test_all_mode_reports_ruff_problems (__main__.CiFast.test_all_mode_reports_ruff_problems) ... ok
test_all_mode_ruff_output_names_the_file_relative_to_the_repo (__main__.CiFast.test_all_mode_ruff_output_names_the_file_relative_to_the_repo) ... ok
test_all_mode_ruff_problems_name_the_file_relative_to_the_repo (__main__.CiFast.test_all_mode_ruff_problems_name_the_file_relative_to_the_repo) ... ok
test_an_accent_after_the_coding_declaration_is_fine (__main__.CiFast.test_an_accent_after_the_coding_declaration_is_fine) ... ok
test_an_extension_in_capitals_is_the_same_kind_of_file (__main__.CiFast.test_an_extension_in_capitals_is_the_same_kind_of_file) ... ok
test_an_old_yaml_value_that_does_not_load_does_not_hide_new_broken_syntax (__main__.CiFast.test_an_old_yaml_value_that_does_not_load_does_not_hide_new_broken_syntax) ... ok
test_an_unknown_base_says_so_without_a_traceback (__main__.CiFast.test_an_unknown_base_says_so_without_a_traceback) ... ok
test_base_mode_judges_the_whole_branch (__main__.CiFast.test_base_mode_judges_the_whole_branch) ... ok
test_broken_json_blocks (__main__.CiFast.test_broken_json_blocks) ... ok
test_broken_json_reports_line_zero (__main__.CiFast.test_broken_json_reports_line_zero) ... ok
test_broken_toml_blocks (__main__.CiFast.test_broken_toml_blocks) ... ok
test_check_without_mode_arguments_scans_all_tracked_files (__main__.CiFast.test_check_without_mode_arguments_scans_all_tracked_files) ... ok
test_clean_change_passes (__main__.CiFast.test_clean_change_passes) ... ok
test_conflict_marker_blocks (__main__.CiFast.test_conflict_marker_blocks) ... ok
test_direction_marks_pass_in_a_file_with_right_to_left_text (__main__.CiFast.test_direction_marks_pass_in_a_file_with_right_to_left_text) ... ok
test_file_exactly_at_the_size_limit_passes (__main__.CiFast.test_file_exactly_at_the_size_limit_passes) ... ok
test_file_grown_past_the_limit_from_exactly_the_limit_blocks (__main__.CiFast.test_file_grown_past_the_limit_from_exactly_the_limit_blocks) ... ok
test_file_with_shell_shebang_is_checked (__main__.CiFast.test_file_with_shell_shebang_is_checked) ... ok
test_help_says_what_the_program_is (__main__.CiFast.test_help_says_what_the_program_is) ... ok
test_invisible_character_blocks (__main__.CiFast.test_invisible_character_blocks) ... ok
test_its_own_source_holds_no_secret_shaped_string (__main__.CiFast.test_its_own_source_holds_no_secret_shaped_string) ... ok
test_json_that_was_already_broken_passes (__main__.CiFast.test_json_that_was_already_broken_passes) ... ok
test_jsonl_parse_error_reports_the_bad_line_number (__main__.CiFast.test_jsonl_parse_error_reports_the_bad_line_number) ... ok
test_large_file_blocks (__main__.CiFast.test_large_file_blocks) ... ok
test_large_file_reports_line_zero (__main__.CiFast.test_large_file_reports_line_zero) ... ok
test_large_file_size_message_uses_kb_from_the_limit (__main__.CiFast.test_large_file_size_message_uses_kb_from_the_limit) ... ok
test_main_returns_zero_on_a_clean_run (__main__.CiFast.test_main_returns_zero_on_a_clean_run) ... ci-fast: clean (0.0s)
ok
test_marks_that_turn_the_reading_direction_block_and_joiners_pass (__main__.CiFast.test_marks_that_turn_the_reading_direction_block_and_joiners_pass) ... ok
test_mode_argument_is_required (__main__.CiFast.test_mode_argument_is_required) ... ok
test_moving_a_file_with_old_debt_passes (__main__.CiFast.test_moving_a_file_with_old_debt_passes) ... ok
test_no_piece_of_a_token_from_a_notebook_or_an_untracked_file (__main__.CiFast.test_no_piece_of_a_token_from_a_notebook_or_an_untracked_file) ... ok
test_no_piece_of_a_token_is_printed_where_the_token_itself_is_not_reported (__main__.CiFast.test_no_piece_of_a_token_is_printed_where_the_token_itself_is_not_reported) ... ok
test_no_piece_of_a_token_where_a_lone_carriage_return_ends_a_line (__main__.CiFast.test_no_piece_of_a_token_where_a_lone_carriage_return_ends_a_line) ... ok
test_non_unit_path_is_ignored_by_the_checker (__main__.CiFast.test_non_unit_path_is_ignored_by_the_checker) ... ok
test_nul_after_the_binary_prefix_is_not_skipped (__main__.CiFast.test_nul_after_the_binary_prefix_is_not_skipped) ... ok
test_other_files_that_end_in_service_pass_and_nothing_of_them_is_printed (__main__.CiFast.test_other_files_that_end_in_service_pass_and_nothing_of_them_is_printed) ... ok
test_parse_error_message_keeps_at_most_200_chars (__main__.CiFast.test_parse_error_message_keeps_at_most_200_chars) ... ok
test_parse_problem_jsonl_returns_the_line_prefixed_error (__main__.CiFast.test_parse_problem_jsonl_returns_the_line_prefixed_error) ... ok
test_private_key_headers_block (__main__.CiFast.test_private_key_headers_block) ... ok
test_private_keys_of_other_programs_block (__main__.CiFast.test_private_keys_of_other_programs_block) ... ok
test_python_in_another_encoding_is_checked_not_refused (__main__.CiFast.test_python_in_another_encoding_is_checked_not_refused) ... ok
test_renaming_a_file_into_a_checked_type_checks_all_of_it (__main__.CiFast.test_renaming_a_file_into_a_checked_type_checks_all_of_it) ... ok
test_repo_ruff_config_is_used_when_present (__main__.CiFast.test_repo_ruff_config_is_used_when_present) ... ok
test_ruff_blocks_only_what_the_change_adds (__main__.CiFast.test_ruff_blocks_only_what_the_change_adds) ... ok
test_ruff_unparseable_output_reports_both_ends_of_a_long_stderr (__main__.CiFast.test_ruff_unparseable_output_reports_both_ends_of_a_long_stderr) ... ok
test_secret_after_a_line_separator_character_blocks (__main__.CiFast.test_secret_after_a_line_separator_character_blocks) ... ok
test_secret_already_committed_does_not_block_a_later_change (__main__.CiFast.test_secret_already_committed_does_not_block_a_later_change) ... ok
test_secret_in_a_file_that_replaces_a_symlink_blocks (__main__.CiFast.test_secret_in_a_file_that_replaces_a_symlink_blocks) ... ok
test_secret_in_a_file_with_pathspec_characters_in_its_name_blocks (__main__.CiFast.test_secret_in_a_file_with_pathspec_characters_in_its_name_blocks) ... ok
test_secret_in_a_line_that_starts_with_two_plus_signs_blocks (__main__.CiFast.test_secret_in_a_line_that_starts_with_two_plus_signs_blocks) ... ok
test_shell_script_without_shebang_is_checked (__main__.CiFast.test_shell_script_without_shebang_is_checked) ... ok
test_shell_syntax_error_blocks (__main__.CiFast.test_shell_syntax_error_blocks) ... ok
test_staged_ruff_config_is_used_before_it_is_committed (__main__.CiFast.test_staged_ruff_config_is_used_before_it_is_committed) ... ok
test_staged_secret_is_found_from_a_subdirectory (__main__.CiFast.test_staged_secret_is_found_from_a_subdirectory) ... ok
test_staged_secret_is_found_with_a_textconv (__main__.CiFast.test_staged_secret_is_found_with_a_textconv) ... ok
test_staged_secret_is_found_with_an_external_diff (__main__.CiFast.test_staged_secret_is_found_with_an_external_diff) ... ok
test_systemd_key_already_misplaced_does_not_block_a_later_change (__main__.CiFast.test_systemd_key_already_misplaced_does_not_block_a_later_change) ... ok
test_systemd_key_in_the_wrong_section_blocks (__main__.CiFast.test_systemd_key_in_the_wrong_section_blocks) ... ok
test_systemd_reports_the_real_line_number (__main__.CiFast.test_systemd_reports_the_real_line_number) ... ok
test_the_time_it_reports_is_the_time_it_took (__main__.CiFast.test_the_time_it_reports_is_the_time_it_took) ... ok
test_tsconfig_may_have_comments_and_other_json_may_not (__main__.CiFast.test_tsconfig_may_have_comments_and_other_json_may_not) ... ok
test_unknown_base_revision_fails_instead_of_reporting_clean (__main__.CiFast.test_unknown_base_revision_fails_instead_of_reporting_clean) ... ok
test_unknown_section_in_a_unit_blocks (__main__.CiFast.test_unknown_section_in_a_unit_blocks) ... ok
test_valid_systemd_unit_has_no_problems (__main__.CiFast.test_valid_systemd_unit_has_no_problems) ... ok
test_what_systemd_takes_passes (__main__.CiFast.test_what_systemd_takes_passes) ... ok
test_where_the_value_of_a_unit_ends (__main__.CiFast.test_where_the_value_of_a_unit_ends) ... ok
test_without_tomllib_it_still_runs_and_says_toml_was_not_checked (__main__.CiFast.test_without_tomllib_it_still_runs_and_says_toml_was_not_checked) ... ok
test_x_dash_section_prefix_passes_the_checker (__main__.CiFast.test_x_dash_section_prefix_passes_the_checker) ... ok
test_yaml_that_does_not_load_blocks (__main__.CiFast.test_yaml_that_does_not_load_blocks) ... ok
test_yaml_with_a_custom_tag_passes_and_broken_yaml_blocks (__main__.CiFast.test_yaml_with_a_custom_tag_passes_and_broken_yaml_blocks) ... ok

----------------------------------------------------------------------
Ran 100 tests in 24.583s

OK
```

To see that the tests can fail, I ran the same 100 against the script as it was before this round of fixes
(commit `8b522fa`): 9 went red.

## Limits

- **It is not a secret scanner.** It knows a handful of token shapes. Use a real scanner as well.
- **The comparison counts messages.** A file with two copies of the same problem and a change that removes
  one and adds another passes, because the count did not grow.
- **Moving code can look like adding it.** For conflict markers, invisible characters and secrets it reads
  the added lines of the diff, so a line that moves (other than with a renamed file) counts as added.
- **Test fixtures are treated differently.** Paths under `tests/`, `test/` or `fixtures/` may contain
  invisible characters, and in `--all` mode their secret-shaped strings are ignored.
- **Binary files are skipped** (that includes UTF-16 text), and so is YAML when PyYAML is not installed.
- **`--all` finds Python bugs only with ruff installed.**
- **It does not run tests.** It is the cheap gate. The expensive one is still yours to run.
- Tools like pre-commit and lefthook run many checkers for you. This is one file that does a few checks
  and judges them against the previous version.

## Licence

MIT. See [LICENSE](LICENSE).

Fernando Gutiérrez Pardo
