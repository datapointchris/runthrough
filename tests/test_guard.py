"""The guard decides what is allowed to execute, so its edges are the tests.

Each case is a command a model writes for real. A jq filter full of `|` and a
`--verb apply` filter value are both legitimate, and a guard that counts
characters or checks every word refuses them.
"""

from __future__ import annotations

import pytest

from runthrough.ask import validate_tape
from runthrough.errors import GuardRefused
from runthrough.investigate import READ_COMMANDS
from runthrough.investigate import check_command
from runthrough.investigate import segments
from runthrough.investigate import split_pipeline

ALLOWED = READ_COMMANDS | {'deploy', 'git', 'notes'}


class TestSplitPipeline:
    def test_splits_on_shell_pipes(self):
        assert split_pipeline('deploy runs list | rg staging') == [
            'deploy runs list',
            'rg staging',
        ]

    def test_a_jq_filters_pipes_are_not_shell_pipes(self):
        """Splitting on every `|` refuses the commands most worth teaching."""
        stages = split_pipeline("""jq '..|objects|select(.kind)'""")
        assert len(stages) == 1

    def test_a_quoted_pipe_is_not_a_split(self):
        assert len(split_pipeline("rg '^a|^b' file.txt")) == 1

    def test_empty_stages_are_dropped(self):
        assert split_pipeline('  ') == []


class TestSegments:
    def test_command_substitution_is_inspected_too(self):
        found = segments('jq . "$(deploy runs path 20260811Z-staging)"')
        assert any(stage.startswith('jq') for stage in found)
        assert any(stage.startswith('deploy runs path') for stage in found)


class TestCheckCommand:
    @pytest.mark.parametrize(
        'command',
        [
            'deploy runs list',
            'deploy runs list | rg staging',
            'notes search "deployment rollback" --limit 3',
            'jq . "$(deploy runs path abc123)"',
            'git log --oneline -5',
            'deploy runs list 2>/dev/null | rg staging',
            "sed -n 's/old/new/p' notes.txt",
            "awk -F'|' '{print $2}' notes.txt",
            'rg deploy src/',
            'rg do notes.txt',
            'date -d yesterday +%F',
        ],
    )
    def test_accepts_what_a_person_would_type(self, command):
        check_command(command, ALLOWED)

    def test_accepts_a_real_pipe_into_a_jq_filter_full_of_pipes(self):
        """Four `|` characters, one of them a shell pipe. Counting the character
        instead of splitting on it refuses this, and it is the whole idiom."""
        check_command("deploy runs list | jq '..|objects|select(.a)|.b'", ALLOWED)

    def test_accepts_a_mutating_word_as_a_flag_value(self):
        """`--verb apply` filters for applies; it does not apply anything."""
        check_command('deploy runs list --verb apply', ALLOWED)

    def test_rejects_a_mutating_subcommand(self):
        with pytest.raises(GuardRefused, match='mutating verb'):
            check_command('deploy apply production', ALLOWED)

    @pytest.mark.parametrize(
        'command',
        [
            'deploy runs list > out.txt',
            'deploy runs list >> out.txt',
            'deploy runs list 2>out.txt',
            'deploy runs list && rg staging',
            'deploy runs list; rg staging',
            'bash -c "deploy runs list"',
            'sudo deploy runs list',
            'ssh buildbox deploy runs list',
            "sed -i 's/old/new/' notes.txt",
            "sed 's/old/new/w out.txt' notes.txt",
            'awk \'{system("date")}\' notes.txt',
            'sort -o sorted.txt notes.txt',
            'uniq notes.txt out.txt',
            'find . -delete',
            'find . -fprint out.txt',
            'fd -e md -x cat',
            'zoxide add /tmp',
            'date -s tomorrow',
            'date 010112002027',
            'hostname staging',
        ],
    )
    def test_rejects_what_a_person_would_not_type_inline(self, command):
        with pytest.raises(GuardRefused):
            check_command(command, ALLOWED)

    def test_rejects_a_loop(self):
        with pytest.raises(GuardRefused, match='not something a person types'):
            check_command('for f in *.json do jq . $f done', ALLOWED)

    def test_rejects_a_command_outside_the_allowlist(self):
        with pytest.raises(GuardRefused, match='allowlist'):
            check_command('curl https://example.com', ALLOWED)

    def test_checks_every_stage_not_only_the_first(self):
        with pytest.raises(GuardRefused, match='allowlist'):
            check_command('deploy runs list | xargs rm', ALLOWED)

    def test_rejects_too_many_stages(self):
        with pytest.raises(GuardRefused, match='pipe stages'):
            check_command('cat a | sort | uniq | head | wc -l', ALLOWED)

    def test_rejects_something_too_long_to_type(self):
        with pytest.raises(GuardRefused, match='too long'):
            check_command('notes search "' + 'x' * 200 + '"', ALLOWED)

    @pytest.mark.parametrize('command', ['deploy runs --help', 'deploy runs -h', 'deploy help runs', 'rg --help'])
    def test_rejects_reading_help_as_the_investigation(self, command):
        with pytest.raises(GuardRefused, match='prints help'):
            check_command(command, ALLOWED)

    @pytest.mark.parametrize('command', ['df -h', 'rg help notes.txt', 'deploy runs list --name help'])
    def test_accepts_help_as_a_flag_or_value_of_something_else(self, command):
        check_command(command, ALLOWED)


class TestValidateTape:
    @pytest.mark.parametrize('command', ['deploy runs --help', 'deploy -h', 'deploy help runs'])
    def test_rejects_a_step_that_prints_help(self, command):
        tape = {'steps': [{'run': 'deploy runs list'}, {'run': command}]}
        with pytest.raises(GuardRefused, match='prints help'):
            validate_tape(tape, 'deploy')

    def test_accepts_help_as_a_flag_value(self):
        validate_tape({'steps': [{'run': 'deploy runs list --name help'}]}, 'deploy')

    # Every accepted step runs through a shell, so each refusal is the only
    # thing between a model's reply and an arbitrary command line.
    @pytest.mark.parametrize(
        ('command', 'reason'),
        [
            ('deploy runs; rm x', 'chained'),
            ('deploy runs && rm x', 'chained'),
            ('deploy $(id)', 'chained'),
            ('deploy runs > out.txt', 'redirect'),
            ('deploy runs 2>out.txt', 'redirect'),
            ('rm -rf /tmp/x', 'not deploy'),
        ],
    )
    def test_rejects_a_step_the_shell_would_run_as_something_else(self, command, reason):
        tape = {'steps': [{'run': 'deploy runs list'}, {'run': command}]}
        with pytest.raises(GuardRefused, match=reason):
            validate_tape(tape, 'deploy')
