"""The one reader of the YAML files runthrough parses: the kept tapes and the config.

`library` and `play` parse every kept tape, and every command parses the config, so
the loader is libyaml's where PyYAML was built with it, as its wheels are. It parses
several times faster than the pure-Python loader, and resolves the same values.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:  # a PyYAML built without libyaml
    from yaml import SafeLoader  # type: ignore[assignment]


def read(path: Path) -> Any:
    """The YAML document in `path`, or None for an empty file."""
    with path.open('rb') as handle:
        return yaml.load(handle, Loader=SafeLoader)  # noqa: S506 - SafeLoader builds plain values only
