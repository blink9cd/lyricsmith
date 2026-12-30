"""Generic text-summary helpers for album tools: headers, tables, counts, and command hints.

Every line passes through `stdio_utf8.spell_unsafe`, and every table cell before its
column is measured, so a name holding a control character prints as visible escapes and
its row still lines up. Pure: this module builds strings and never prints.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

# Resolve sibling stdio_utf8 library relative to this module.
_STDIO_UTF8_DIR = Path(__file__).resolve().parents[2] / "stdio_utf8"
if (
    _STDIO_UTF8_DIR.is_dir() and str(_STDIO_UTF8_DIR) not in sys.path
):  # pragma: no cover - import-time path bootstrap
    sys.path.append(str(_STDIO_UTF8_DIR))
from stdio_utf8 import spell_unsafe  # noqa: E402 - follows sibling stdio_utf8 bootstrap

#: What fills a cell with nothing to say.
EMPTY = "-"
#: A track the run never reached, because it was interrupted first.
NOT_REACHED = "not reached"
#: Between entries of a closing counts line.
DOT = " · "
#: Between two table columns.
_GAP = "  "
#: The narrowest the row-number column is, so a short table still lines up its header.
_NUMBER_WIDTH = 2


def header_lines(prog: str, what: str, counted: str, album: Path) -> list[str]:
    """The report's first line and the blank line after it.

    *what* names the report, *counted* what it covers (``3 tracks``).
    """
    return [f"{Path(prog).stem} {what}: {counted} under {album.name}", ""]


def report_text(lines: Iterable[str]) -> str:
    """The report's *lines* as printed text, each one through `spell_unsafe`."""
    return "".join(f"{spell_unsafe(line)}\n" for line in lines)


def table(
    headers: Sequence[str], rows: Sequence[Sequence[str]], notes: Sequence[str]
) -> list[str]:
    """Numbered rows under *headers*, columns padded, each row's note at its end.

    The first column is the row number, right-aligned; the last is not padded, so no
    line ends in spaces.
    """
    numbered = [[str(i), *map(spell_unsafe, row)] for i, row in enumerate(rows, 1)]
    cells = [list(headers), *numbered]
    widths = [max(len(row[col]) for row in cells) for col in range(len(headers))]
    widths[0] = max(widths[0], _NUMBER_WIDTH)
    lines = []
    for row, note in zip(cells, ["", *map(spell_unsafe, notes)], strict=True):
        padded = [row[0].rjust(widths[0])]
        padded += [cell.ljust(width) for cell, width in zip(row[1:-1], widths[1:-1])]
        lines.append(_GAP.join([*padded, row[-1], note]).rstrip())
    return lines


def counts_line(*pairs: tuple[str, int | str]) -> str:
    """The closing counts line, one name and value per pair."""
    return DOT.join(f"{name} {value}" for name, value in pairs)


def quote_command(words: Sequence[str]) -> str:
    """Join *words* into a paste-back shell command for the host OS."""
    if os.name == "nt":
        return subprocess.list2cmdline(words)
    return shlex.join(words)


def command_prefix(display: str, given: str | None) -> str:
    """The words a printed command starts with, quoted for a shell.

    Run alone (*given* None), the tool's *display* name is one word whatever it holds.
    Given, it is a dispatcher's ``<dispatcher> <subcommand>``, split on its spaces.
    """
    words = (display,) if given is None else tuple(given.split(" "))
    return quote_command(words)
