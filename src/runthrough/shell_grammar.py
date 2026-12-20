"""Words the shell gives a meaning of its own."""

from __future__ import annotations

# bash's and zsh's reserved words. Each is one only at command position, where it
# opens or closes a compound command: `rg do notes.txt` searches for the word.
RESERVED_WORDS = frozenset(
    {
        'if',
        'then',
        'else',
        'elif',
        'fi',
        'for',
        'while',
        'until',
        'do',
        'done',
        'case',
        'esac',
        'select',
        'function',
        'repeat',
        'coproc',
    }
)
