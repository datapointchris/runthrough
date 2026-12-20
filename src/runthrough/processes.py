"""The one door for every process runthrough starts.

A timeout, the stream handling and a test stub attach here once. ruff's banned-api
refuses a direct subprocess call in every other module. Each caller keeps its own
except clause, because each decides what a failed process means for its question.
"""

from __future__ import annotations

import subprocess


def run(argv: list[str], timeout: float, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run a fixed argv with no shell, its output captured as text, and return it
    whatever its exit status. OSError and TimeoutExpired reach the caller."""
    return subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout, check=False)


def run_shell(command: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    """Run a shell command line: the routing commands from the user's config, and
    the probe commands that passed `check_command`. Shell, because both carry pipes
    a person writes."""
    return subprocess.run(command, shell=True, capture_output=True, text=True, timeout=timeout, check=False)


def spawn_detached(argv: list[str]) -> None:
    """Start a program in its own session with its output discarded, and wait for nothing."""
    subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def spawn_on_terminal(command: str, environment: dict[str, str], terminal: int) -> subprocess.Popen[bytes]:
    """Start a tape step through the shell with a pty's terminal end as all three
    streams, because the recorder reads the screen from the terminal it drives."""
    return subprocess.Popen(
        command,
        shell=True,
        stdin=terminal,
        stdout=terminal,
        stderr=terminal,
        env=environment,
        close_fds=True,
        start_new_session=True,
    )
