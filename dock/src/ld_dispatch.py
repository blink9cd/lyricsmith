"""Dispatch a dropped album folder or audio track to ``lyricsmith.py album``.

Called internally by ``dock.py`` when invoked with ``--dispatch <run|undo|accept> --item
<path>`` from ``lyricsmith.py`` / ``lyricsmith.dock.json``. Resolves whether ``--item``
is an album folder or a single supported audio track and builds the matching argv.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

import help_formatter
import stdio_utf8

#: The project's main CLI dispatcher, invoked for album runs, undo, and accept.
LYRICSMITH_SCRIPT: Final = Path(__file__).resolve().parents[2] / "lyricsmith.py"
#: The album dispatch modes accepted under ``--dispatch``.
DISPATCH_MODES: Final = ("run", "undo", "accept")
#: File suffixes treated as a single track rather than an album folder.
_TRACK_SUFFIXES: Final = frozenset({".mp3", ".flac", ".m4a", ".ogg", ".opus"})


def _is_track_item(item: Path) -> bool:
    """Whether *item* names a single track file rather than an album folder."""
    if item.is_dir():
        return False
    return item.is_file() or item.suffix.lower() in _TRACK_SUFFIXES


def album_argv(
    mode: str,
    item: Path,
    *,
    python: str = sys.executable,
    script: Path = LYRICSMITH_SCRIPT,
) -> list[str]:
    """Build the ``lyricsmith.py album`` argv for *mode* on *item* (folder or track).

    For a single supported audio track, ``--album`` points at its parent folder and ``run``/``undo``
    also pass ``--track``. ``accept`` always targets the whole album folder.
    """
    if mode not in DISPATCH_MODES:
        raise ValueError(f"unsupported dispatch mode: {mode}")
    single_track = _is_track_item(item)
    album = item.parent if single_track else item
    argv = [python, str(script), "album", "--album", str(album)]
    if single_track and mode in ("run", "undo"):
        argv.extend(["--track", str(item)])
    argv.extend(["--mode", mode])
    if mode == "run":
        argv.append("--progress-lines")
    elif mode == "accept":
        argv.append("--apply")
    return argv


def _parser() -> argparse.ArgumentParser:
    """Argument parser for internal ``--dispatch`` invocations from the dock manifest."""
    parser = argparse.ArgumentParser(
        prog=os.path.basename(sys.argv[0]),
        description="Dispatch a dropped album folder or audio track to lyricsmith album.",
        formatter_class=help_formatter.RawNoneHidingFormatter,
    )
    parser.add_argument(
        "--dispatch",
        required=True,
        choices=DISPATCH_MODES,
        help="Album action to dispatch.",
    )
    parser.add_argument(
        "--item",
        required=True,
        type=Path,
        help="Dropped album folder or supported audio track path.",
    )
    return parser


def _exec_argv(
    argv: list[str],
) -> int:  # pragma: no cover - replaces process via os.execv
    """Replace this process with *argv* so dock_kit signals reach lyricsmith directly."""
    os.execv(argv[0], argv)
    return 0


def main(
    argv: Sequence[str],
    *,
    runner: Callable[[list[str]], int] = _exec_argv,
) -> int:
    """Parse ``--dispatch`` and ``--item`` and invoke *runner* with the album argv."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    try:
        parsed = _parser().parse_args(list(argv))
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    return runner(album_argv(parsed.dispatch, parsed.item))
