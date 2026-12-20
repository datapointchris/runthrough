"""The one reader of the YAML files runthrough parses: the kept tapes and the config.

`library` and `play` parse every kept tape, and every command parses the config, so
the loader is libyaml's where PyYAML was built with it, as its wheels are. It parses
several times faster than the pure-Python loader, and resolves the same values.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from runthrough.errors import YamlInvalid

try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:  # a PyYAML built without libyaml
    from yaml import SafeLoader  # type: ignore[assignment]


def read(path: Path) -> Any:
    """The YAML document in `path`, or None for an empty file.

    A file that does not parse is named with the line and column where parsing
    stopped, counted from 1 as an editor counts them."""
    try:
        with path.open('rb') as handle:
            return yaml.load(handle, Loader=SafeLoader)  # noqa: S506 - SafeLoader builds plain values only
    except yaml.YAMLError as error:
        mark = getattr(error, 'problem_mark', None)
        where = f' at line {mark.line + 1}, column {mark.column + 1}' if mark is not None else ''
        raise YamlInvalid(f'{path}: not valid YAML{where}') from None
