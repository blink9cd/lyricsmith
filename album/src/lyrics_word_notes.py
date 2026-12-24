"""Remove a ``.ttml`` whose ``.lrc`` just changed, and keep what to say of it.

`sync --word-times` writes ``<track>.ttml`` from the ``.lrc`` beside it. Every function here
that writes, renames, restores or removes a sidecar calls `drop_stale_words` once its own
change is made, and also when it fails part-way, since the ``.lrc`` may have changed by
then: a ``.ttml`` still matching its ``.lrc`` stays. None can print, and what they return
goes into the run's record, whose format does not change for this; so the lines wait here
until the entry point takes them (`take_notes`) and prints them. One process runs one
mode, on one thread.
"""

from __future__ import annotations

import os
from pathlib import Path

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
from lyricsmith_word_times import drop_noted

#: Each line, with the folder of the track it is about.
_NOTES: list[tuple[Path, str]] = []


def drop_stale_words(mp3: Path) -> None:
    """Remove *mp3*'s stale ``.ttml``, if it has one; never raises an `OSError`."""
    _NOTES.extend((mp3.parent, line) for line in drop_noted(mp3))


def _resolved(album: Path) -> Path | None:
    """*album* as a mode resolves it (`ak_album.resolve_album`); None when it cannot be.

    A relative one cannot once the working folder is gone.
    """
    try:
        return Path(os.path.realpath(album))
    except OSError:
        return None


def _placed(folder: Path, line: str, root: Path | None) -> str:
    """*line*, which names only a file, after its *folder*; as it is in *root* itself.

    With no *root* to place it under, a folder goes by its own name.
    """
    if folder == root:
        return line
    if root is None or not folder.is_relative_to(root):
        return f"{folder.name}: {line}"
    return f"{folder.relative_to(root).as_posix()}: {line}"


def take_notes(album: Path) -> tuple[str, ...]:
    """Every line kept since the last call, in order; none are kept after it.

    One about a track in a folder under *album* opens with that folder, relative to it,
    since two discs can hold the same file name. Never raises an `OSError`: the entry
    point calls this on its way out, where one would replace the exit code.
    """
    root = _resolved(album)
    notes = tuple(_placed(folder, line, root) for folder, line in _NOTES)
    _NOTES.clear()
    return notes
