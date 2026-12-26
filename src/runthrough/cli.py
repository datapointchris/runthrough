"""The front door: record a tape, or ask for one and record that."""

from __future__ import annotations

import importlib.metadata
import json
import platform
import re
import shlex
import shutil
import sys
from pathlib import Path
from typing import Annotated

import typer
import yaml
from pyselfupdate import Config
from pyselfupdate import notify
from pyselfupdate.typercmd import run_update
from rich.console import Console
from rich.table import Table
from rich.text import Text

from runthrough import ask as ask_module
from runthrough import config as config_module
from runthrough import investigate as investigate_module
from runthrough import processes
from runthrough import yaml_files
from runthrough.errors import RunthroughError
from runthrough.errors import YamlInvalid
from runthrough.recorder import Sandbox
from runthrough.recorder import record


def examples(*rows: tuple[str, str]) -> str:
    """A help epilog listing each command beside the situation it answers, commands aligned.
    Keep each row inside 78 characters, the width an 80-column terminal leaves inside rich's padding."""
    width = max(len(command) for command, _ in rows)
    return 'Examples:\n' + '\n'.join(f'{command.ljust(width)}   {situation}' for command, situation in rows)


app = typer.Typer(
    no_args_is_help=True,
    add_completion=True,
    help=(
        'Turn a question about a command into a recorded terminal demo. '
        'The commands run for real, and the demo plays back as an HTML page.\n\n'
        'A tape is the YAML list of commands a demo runs. '
        'ask writes one for you, then records it.'
    ),
    epilog=(
        'Your first demo:\n'
        '1. cd into a directory the demo should run in, such as a git repo.\n'
        '2. runthrough ask --cli git "show what changed and who changed it"\n'
        "   Claude reads git's --help and prints a tape. Nothing has run yet.\n"
        '3. Answer y to "record this? \\[y/N]".\n'
        '   Each command runs, and the page opens in your browser.\n'
        '4. The tape, page and .cast file are kept in $XDG_DATA_HOME/runthrough/,\n'
        '   which is ~/.local/share/runthrough/ by default.\n'
        '\n'
        'Examples:\n'
        'runthrough ask --cli git "<question>"   record a demo of one tool\n'
        'runthrough library                      list every demo you kept, numbered\n'
        'runthrough play 2                       watch demo 2 from library\n'
        'runthrough play 2 --refresh             run its commands again, then watch\n'
        'runthrough investigate "<question>"     a demo across several tools; needs\n'
        '                                        routing set in\n'
        '                                        ~/.config/runthrough/config.yml\n'
        '\n'
        'ask and investigate need Claude Code (claude) installed and logged in.\n'
        'play runs a tape with no model.'
    ),
)
err = Console(stderr=True)
out = Console(highlight=False)

DEFAULT_LIBRARY = config_module.xdg_data_home() / 'runthrough'

# One config for `update` and the notice, so the notice never names a release `update` would not install.
UPDATE_CONFIG = Config(tool='runthrough', owner='datapointchris')


def installed_commit() -> str | None:
    """Read the git commit from the installed dist-info's direct_url.json. uv records
    one for an install from git. An install from a package index records none, so
    `--version` then prints the release alone."""
    try:
        distribution = importlib.metadata.distribution('runthrough')
        direct_url = distribution.read_text('direct_url.json')
        if direct_url:
            return json.loads(direct_url).get('vcs_info', {}).get('commit_id')
    except Exception:
        return None
    return None


def version_callback(asked: bool) -> None:
    """`runthrough --version`, in the one line every CLI here answers it with."""
    if not asked:
        return
    try:
        version = importlib.metadata.version('runthrough')
    except importlib.metadata.PackageNotFoundError:
        version = 'unknown'
    commit = installed_commit()
    print(f'runthrough {version}{f" @ {commit[:8]}" if commit else ""}')
    raise typer.Exit()


@app.callback()
def root(
    ctx: typer.Context,
    version: Annotated[
        bool | None,
        typer.Option('--version', callback=version_callback, is_eager=True, help='Show the installed version and exit.'),
    ] = None,
) -> None:
    """Turn a question about a command into a recorded terminal demo."""
    # `update` is already installing the release the notice would name.
    if ctx.invoked_subcommand != 'update':
        notify(UPDATE_CONFIG)


def open_page(path: Path) -> None:
    opener = 'open' if platform.system() == 'Darwin' else 'xdg-open'
    processes.spawn_detached([opener, path.resolve().as_uri()])


def preflight(cli: str | None = None, routing: config_module.Routing | None = None) -> None:
    """Stop before any work, naming every missing prerequisite in one message."""
    problems = []
    if shutil.which('claude') is None:
        problems.append(
            'claude is not on PATH. ask and investigate write the tape through Claude Code.\n'
            'Install it from https://code.claude.com/docs/en/setup, then run: claude auth login'
        )
    elif ask_module.claude_logged_in() is False:
        problems.append('claude is installed but not logged in. Run: claude auth login\nSetting ANTHROPIC_API_KEY works too.')
    if cli is not None and shutil.which(cli) is None:
        problems.append(f'{cli} is not installed, so there is no help to read. --cli takes a command on your PATH.')
    if routing is not None and not routing.configured:
        problems.append(config_module.ROUTING_HELP.format(path=config_module.CONFIG_PATH))
    if problems:
        err.print('\n\n'.join(problems), markup=False, highlight=False, soft_wrap=True)
        raise typer.Exit(1)


def must_confirm(yes: bool, no_input: bool) -> bool:
    """Whether to ask "record this?" before recording, settled before any model call.

    A prompt runs only on a terminal. Off one, or under --no-input, nobody can answer it,
    so the command stops at once as a usage error naming the flag that answers it."""
    if yes:
        return False
    if no_input or not sys.stdin.isatty():
        err.print(
            'Recording waits for an answer to "record this?", and with --no-input or no terminal on stdin '
            'nobody can give it. Pass --yes (-y) to record without asking.',
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
        raise typer.Exit(2)
    return True


def slugify(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:48]


TAPE_SUFFIX = '.tape.yml'


def tape_path_for(library: Path, slug: str) -> Path:
    """Where the library keeps the tape named `slug`."""
    return library / f'{slug}{TAPE_SUFFIX}'


def tape_stem(tape_path: Path) -> str:
    """The slug a kept tape is filed under: `demo.tape.yml` gives `demo`."""
    return tape_path.name.removesuffix(TAPE_SUFFIX)


def page_for(tape_path: Path) -> Path:
    """The page recorded from a tape sits beside it: `demo.tape.yml` becomes `demo.html`."""
    return tape_path.with_suffix('').with_suffix('.html')


def produce(tape: dict, question: str, library: Path, confirm: bool, watch: bool) -> Path:
    body = yaml.safe_dump(tape, sort_keys=False, width=88, allow_unicode=True)
    err.print(body)

    if confirm and input('record this? [y/N] ').strip().lower() != 'y':
        raise typer.Exit(1)

    library.mkdir(parents=True, exist_ok=True)
    slug = slugify(question)
    tape_path = tape_path_for(library, slug)
    page_path = page_for(tape_path)
    tape_path.write_text(body)

    record(tape_path, page_path, cast_path=page_path.with_suffix('.cast'))
    if watch:
        open_page(page_path)
    err.print(f'tape kept at {tape_path}')
    name = tape.get('name') or slug
    err.print(f'watch it again with:  runthrough play {shlex.quote(str(name).lower())}', markup=False, highlight=False)
    return page_path


def kept_tapes(library: Path) -> list[dict]:
    """Every readable tape in the library, in the order `library` numbers them.

    One tape that does not parse is named on stderr and left out, so the rest still
    list and play rather than one file stopping both."""
    kept = []
    for tape in sorted(library.glob(f'*{TAPE_SUFFIX}')):
        try:
            loaded = yaml_files.read(tape) or {}
        except YamlInvalid as fault:
            err.print(f'{fault}; skipped', markup=False, highlight=False, soft_wrap=True)
            continue
        if not isinstance(loaded, dict):
            err.print(f'{tape}: holds no tape, only a YAML {type(loaded).__name__}; skipped', markup=False, highlight=False, soft_wrap=True)
            continue
        page = page_for(tape)
        kept.append(
            {
                'name': str(loaded.get('name') or tape_stem(tape)),
                'title': loaded.get('title', ''),
                'tags': loaded.get('tags', []),
                'steps': len(loaded.get('steps', [])),
                'tape': str(tape),
                'page': str(page) if page.exists() else None,
            }
        )
    return kept


def print_numbered(kept: list[dict]) -> None:
    """The kept tapes, numbered for `play`, at the width the terminal reports.

    A long title wraps inside its own column, so the numbers stay a clean column."""
    table = Table(box=None, show_header=False, pad_edge=False, padding=(0, 2, 0, 0))
    table.add_column(justify='right', no_wrap=True)
    table.add_column(overflow='fold')
    table.add_column(overflow='fold')
    unrecorded = any(not entry['page'] for entry in kept)
    if unrecorded:
        table.add_column(no_wrap=True)
    for number, entry in enumerate(kept, 1):
        cells = [Text(str(number)), Text(entry['name']), Text(str(entry['title'] or ''))]
        if unrecorded:
            cells.append(Text('' if entry['page'] else '(never recorded)'))
        table.add_row(*cells)
    # rich pads every cell to its column's width. The listing carries no style, so
    # each line is printed without that padding, and a pipe reads no trailing spaces.
    with out.capture() as rendered:
        out.print(table)
    print('\n'.join(line.rstrip() for line in rendered.get().splitlines()))
    sys.stdout.flush()


def stem(entry: dict) -> str:
    return tape_stem(Path(entry['tape']))


def choose_tape(given: str | None, library: Path) -> Path:
    """Read a tape path, a number from `library`, or any part of a kept tape's name.

    What was typed that selects no single tape exits 2, the usage-error code, so a
    caller can tell it from a recording that ran and failed. An empty library exits 1,
    because no argument would select anything there."""
    if given and Path(given).expanduser().is_file():
        return Path(given).expanduser()
    kept = kept_tapes(library)
    if given and names_a_file(given):
        err.print(f'{given}: no such tape file.', markup=False, highlight=False)
        if kept:
            err.print('Play a kept demo by number instead:', markup=False)
            print_numbered(kept)
        raise typer.Exit(2)
    if not kept:
        err.print(f'No demos kept in {library} yet. Make one with:  runthrough ask --cli git "what changed"', markup=False)
        raise typer.Exit(1)
    if given is None:
        print_numbered(kept)
        if not sys.stdin.isatty():
            err.print('Name one:  runthrough play <number or name>', markup=False)
            raise typer.Exit(2)
        given = input('play which? ').strip()
    if given.isdigit() and 1 <= int(given) <= len(kept):
        return Path(kept[int(given) - 1]['tape'])
    wanted = given.lower()
    exact = [e for e in kept if wanted in (e['name'].lower(), stem(e))]
    matches = exact or [e for e in kept if wanted in e['name'].lower() or wanted in stem(e)]
    if len(matches) == 1:
        return Path(matches[0]['tape'])
    if given.isdigit() and not matches:
        numbers = '1' if len(kept) == 1 else f'1 to {len(kept)}'
        err.print(f'There is no demo {given}. Pick one from {numbers}:', markup=False, highlight=False)
    else:
        err.print(f'{"Several" if matches else "No"} kept demos match "{given}". Pick one by number:', markup=False)
    print_numbered(kept)
    raise typer.Exit(2)


def names_a_file(given: str) -> bool:
    """Whether what was typed after `play` reads as a tape's path rather than a name."""
    return '/' in given or given.endswith(('.yml', '.yaml'))


@app.command(
    rich_help_panel='Make a demo',
    epilog=examples(
        ('runthrough ask --cli git "who changed what"', 'write a tape, record on y'),
        ('runthrough ask --cli git --yes "who changed what"', 'record without asking'),
    ),
)
def ask(
    question: Annotated[list[str], typer.Argument(metavar='QUESTION...', help='What you want shown, in English.')],
    cli: Annotated[str, typer.Option('--cli', metavar='COMMAND', help='The installed command to demonstrate, such as git.')],
    sandbox: Annotated[
        bool,
        typer.Option(
            '--sandbox', help='For a demo that writes: point the XDG roots at sandbox/ beside the page, which is kept between recordings.'
        ),
    ] = False,
    yes: Annotated[bool, typer.Option('--yes', '-y', help='Record without confirming the tape.')] = False,
    no_input: Annotated[bool, typer.Option('--no-input', help='Never prompt. Without --yes, stop before any work.')] = False,
    budget: Annotated[int, typer.Option('--budget', help='Help-text characters to read.')] = 40000,
    library: Annotated[Path, typer.Option('--library', help='Where tapes are kept.')] = DEFAULT_LIBRARY,
    watch: Annotated[bool, typer.Option('--watch/--no-watch', help='Open the page when done.')] = True,
) -> None:
    """Demo one command: Claude reads its --help, writes a tape, and you record it."""
    confirm = must_confirm(yes, no_input)
    preflight(cli=cli)
    asked = ' '.join(question)
    err.print(f'reading {cli} help')
    help_text = ask_module.gather_help(cli, budget)

    err.print('authoring tape')
    tape = ask_module.validate_tape(ask_module.author_tape(cli, asked, help_text, sandbox), cli)
    if sandbox:
        tape['sandbox'] = Sandbox.XDG.value

    produce(tape, asked, library, confirm=confirm, watch=watch)


@app.command(
    rich_help_panel='Make a demo',
    epilog=examples(
        ('runthrough investigate "what failed today"', 'probe data, write a tape'),
        ('runthrough investigate --yes "what failed today"', 'record without asking'),
    ),
)
def investigate(
    question: Annotated[list[str], typer.Argument(metavar='QUESTION...', help='What you want answered, in English.')],
    yes: Annotated[bool, typer.Option('--yes', '-y', help='Record without confirming the tape.')] = False,
    no_input: Annotated[bool, typer.Option('--no-input', help='Never prompt. Without --yes, stop before any work.')] = False,
    budget: Annotated[int, typer.Option('--budget', help='Help-text characters to read.')] = 30000,
    library: Annotated[Path, typer.Option('--library', help='Where tapes are kept.')] = DEFAULT_LIBRARY,
    watch: Annotated[bool, typer.Option('--watch/--no-watch', help='Open the page when done.')] = True,
) -> None:
    """Demo a question that spans tools: it picks the tools, writes a tape, and you record it."""
    confirm = must_confirm(yes, no_input)
    routing = config_module.load().routing
    preflight(routing=routing)
    asked = ' '.join(question)

    err.print('routing')
    paths = investigate_module.route(asked, routing)
    err.print(f'  tools: {paths}')

    help_text, allowed = investigate_module.help_and_allowlist(paths, budget)

    err.print('probing')
    observations = investigate_module.probe(asked, help_text, allowed)

    err.print('authoring')
    tape = investigate_module.validate_tape(investigate_module.author(asked, help_text, observations), allowed)

    produce(tape, asked, library, confirm=confirm, watch=watch)


@app.command(
    rich_help_panel='Use what you kept',
    epilog=examples(
        ('runthrough play 2', 'watch demo 2 from library'),
        ('runthrough play trace', 'watch the demo whose name has "trace"'),
        ('runthrough play', 'list your demos and pick one'),
        ('runthrough play 2 --refresh', 'run its commands again, then watch'),
    ),
)
def play(
    which: Annotated[
        list[str] | None, typer.Argument(metavar='[DEMO...]', help='A number or name from library, or a tape file. Leave out to pick.')
    ] = None,
    refresh: Annotated[bool, typer.Option('--refresh', help="Run the demo's commands again and record a new page first.")] = False,
    out: Annotated[
        Path | None,
        typer.Option(
            '--out',
            metavar='PATH',
            help='Open the page at PATH, not the one beside the tape. '
            'If PATH is missing, or with --refresh or --cast, run the tape and write the page there first.',
        ),
    ] = None,
    cast: Annotated[
        Path | None, typer.Option('--cast', metavar='PATH', help='Run the tape again and also write an asciicast v2 file there.')
    ] = None,
    fps: Annotated[int, typer.Option('--fps', help='Screen samples per second, when recording.')] = 14,
    library: Annotated[Path, typer.Option('--library', help='Where tapes are kept.')] = DEFAULT_LIBRARY,
    watch: Annotated[bool, typer.Option('--watch/--no-watch', help='Open the page.')] = True,
) -> None:
    """Watch a demo you kept. --refresh records it again first."""
    tape = choose_tape(' '.join(which) if which else None, library)
    page = out or page_for(tape)
    if refresh or cast is not None or not page.exists():
        record(tape, page, cast_path=cast, fps=fps)
    if watch:
        open_page(page)


@app.command(
    rich_help_panel='Use what you kept',
    epilog=examples(
        ('runthrough library', 'every kept tape, and which have no page'),
        ('runthrough library --json', 'the same list as JSON, for a script'),
    ),
)
def library(
    path: Annotated[Path, typer.Option('--library', help='Where tapes are kept.')] = DEFAULT_LIBRARY,
    as_json: Annotated[bool, typer.Option('--json', help='Output as JSON to stdout.')] = False,
) -> None:
    """List the demos you kept, numbered for play."""
    recorded = kept_tapes(path)
    if as_json:
        print(json.dumps(recorded))
        return

    if not recorded:
        err.print(f'Nothing recorded yet in {path}.', markup=False)
        err.print('Record one with:  runthrough ask --cli <command> "what you want shown"', markup=False)
        return

    print_numbered(recorded)
    err.print('\nWatch one with:  runthrough play <number>', markup=False)


@app.command(
    rich_help_panel='Update',
    epilog=examples(
        ('runthrough update --check', 'whether a newer release exists'),
        ('runthrough update', 'install the newest release over this one'),
    ),
)
def update(
    check_only: Annotated[bool, typer.Option('--check', help='Report whether an update is available without installing it.')] = False,
) -> None:
    """Update runthrough to the newest release its install source offers.

    An install from a package index takes the newest version that index serves,
    read from the index uv recorded at install. A git install takes the newest
    release published on GitHub, installed from the repository at its tag.
    """
    run_update(UPDATE_CONFIG, check_only=check_only)


def main() -> None:
    try:
        app()
    except KeyboardInterrupt:
        sys.exit(130)
    except RunthroughError as fault:
        err.print(str(fault), markup=False, highlight=False, soft_wrap=True)
        sys.exit(1)


if __name__ == '__main__':
    main()
