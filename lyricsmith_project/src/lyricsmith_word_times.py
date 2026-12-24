"""The ``.ttml`` word times beside a track: whose file it is, and whether it is stale.

`sync` writes ``<track>.ttml``, a start and an end for every word, beside the ``.lrc`` it
timed. Line 1 is the XML declaration, line 2 a marker comment, and the rest the document
(`sealed`). The marker holds two SHA-256 fingerprints: of the ``.lrc`` the words came from,
and of every byte after line 2.

**Whose file.** A ``.ttml`` is this tool's only when line 1 is exactly the declaration,
line 2 exactly the marker, and the body's fingerprint matches (`read_marker`). Anything
else is a person's: a file edited by hand, one from an editor, a link, one over the size
bound, or one that cannot be read. A person's file is never written over or removed.

**Stale.** This tool's file is stale when the ``.lrc`` beside it is missing, is not a
regular file, is over `MAX_LRC_BYTES`, or has another fingerprint. A player would show it
over the newer ``.lrc``, so every tool that changes a ``.lrc`` calls `drop_noted` once its
change is made. The document is never parsed, and no link is followed. A file seen to be
replaced or rewritten while it is being checked is left alone (`drop_stale`). That narrows
the gap between the check and the removal without closing it: a file saved in the instant
between the last look and the removal is still lost. Nothing here prints.
"""

from __future__ import annotations

import enum
import hashlib
import re
import sys
from pathlib import Path
from typing import Final

_HERE = str(Path(__file__).resolve().parents[1])
sys.path[:] = [_HERE, *(entry for entry in sys.path if entry != _HERE)]
import lyricsmith_project  # noqa: E402 - import follows sys.path bootstrap above

lyricsmith_project.add_shared_libraries()

import album_kit  # noqa: E402, F401 - puts album_kit/src on sys.path for bare imports
from ak_files import NotRegularFileError, read_regular  # noqa: E402 - follows album_kit

TTML_SUFFIX: Final = ".ttml"
LRC_SUFFIX: Final = ".lrc"
#: The largest ``.ttml`` written or read: Navidrome ignores a larger one.
MAX_TTML_BYTES: Final = 1024 * 1024
#: The largest ``.lrc`` hashed. One longer never matches, and `sync` writes none.
MAX_LRC_BYTES: Final = 4 * 1024 * 1024
#: Line 1 of every file this tool writes.
DECLARATION: Final = b'<?xml version="1.0" encoding="UTF-8"?>\n'
_MARKER: Final = re.compile(
    rb"<!-- lyricsmith sync [0-9A-Za-z.+_]+; machine word times; "
    rb"lrc sha256 ([0-9a-f]{64}); body sha256 ([0-9a-f]{64}) -->\n"
)
#: What a version may not hold: a hyphen pair would end the comment early.
_NOT_VERSION: Final = re.compile(r"[^0-9A-Za-z.+_]")


class WordFile(enum.Enum):
    """What sits under a track's ``.ttml`` name."""

    ABSENT = "absent"
    CURRENT = "current"
    STALE = "stale"
    THEIRS = "theirs"


class _UncheckedError(OSError):
    """Whether a ``.ttml`` is stale could not be told, so nothing tried to remove it."""


def digest(data: bytes) -> str:
    """The SHA-256 of *data*, in hex."""
    return hashlib.sha256(data).hexdigest()


def sealed(version: str, lrc_sha256: str, body: bytes) -> bytes:
    """The whole file: the declaration, the marker naming *version*, then *body*."""
    named = _NOT_VERSION.sub("_", version) or "unknown"
    marker = (
        f"<!-- lyricsmith sync {named}; machine word times; "
        f"lrc sha256 {lrc_sha256}; body sha256 {digest(body)} -->\n"
    )
    return DECLARATION + marker.encode("ascii") + body


# fuzz-target
def read_marker(data: bytes) -> str | None:
    """The ``.lrc`` fingerprint in *data*'s marker; None when the file is a person's."""
    if not data.startswith(DECLARATION):
        return None
    marker = _MARKER.match(data, len(DECLARATION))
    if marker is None or marker[2].decode("ascii") != digest(data[marker.end() :]):
        return None
    return marker[1].decode("ascii")


def lrc_digest(lrc: Path) -> str | None:
    """The fingerprint of the file at *lrc*; None when it can match no marker.

    That is when no regular file is there, or one over `MAX_LRC_BYTES`.
    """
    try:
        if lrc.is_symlink():
            return None
        data = read_regular(lrc, MAX_LRC_BYTES + 1, follow=False)
    except (FileNotFoundError, NotRegularFileError):
        return None
    return digest(data) if len(data) <= MAX_LRC_BYTES else None


def word_file(track: Path) -> WordFile:
    """What sits under *track*'s ``.ttml`` name. *track* is the audio or its ``.lrc``.

    Raise an `OSError` when the file is this tool's but the ``.lrc`` beside it is there
    and cannot be read: whether it is stale is then unknown.
    """
    try:
        data = read_regular(
            track.with_suffix(TTML_SUFFIX), MAX_TTML_BYTES + 1, follow=False
        )
    except FileNotFoundError:
        return WordFile.ABSENT
    except OSError:
        return WordFile.THEIRS
    named = read_marker(data) if len(data) <= MAX_TTML_BYTES else None
    if named is None:
        return WordFile.THEIRS
    current = named == lrc_digest(track.with_suffix(LRC_SUFFIX))
    return WordFile.CURRENT if current else WordFile.STALE


def _identity(path: Path) -> tuple[int, int, int, int]:
    """Which file is under *path*'s name, a link itself included, and its last write."""
    status = path.lstat()
    return status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns


def _why(error: OSError) -> str:
    """What went wrong, without the path an `OSError` may add."""
    return error.strerror or str(error)


def drop_stale(track: Path) -> bool:
    """Remove *track*'s ``.ttml`` when it is this tool's and stale; whether it was.

    A removal takes a name, not the file that was read, and reading the ``.lrc`` takes
    time. So the file is looked at before it is read and again just before the removal,
    and stays if anyone replaced or rewrote it in between; the instant after that second
    look is still open. Raise an `OSError` when it could not be checked or removed.
    """
    ttml = track.with_suffix(TTML_SUFFIX)
    try:
        seen = _identity(ttml)
    except OSError:
        return False  # As `word_file` has it: nothing there, or not this tool's.
    try:
        held = word_file(track)
    except OSError as error:
        raise _UncheckedError(_why(error)) from error
    if held is not WordFile.STALE:
        return False
    try:
        if _identity(ttml) != seen:
            return False
        ttml.unlink()
    except FileNotFoundError:
        return False
    return True


def drop_noted(track: Path) -> tuple[str, ...]:
    """`drop_stale`, and the line a row says of it: none, a removal, or a warning.

    Never raises an `OSError`: the ``.lrc`` change it follows is already made.
    """
    name = track.with_suffix(TTML_SUFFIX).name
    try:
        dropped = drop_stale(track)
    except _UncheckedError as error:
        return (f"warning: could not check whether {name} is stale: {_why(error)}",)
    except OSError as error:
        return (f"warning: could not remove the stale {name}: {_why(error)}",)
    return (f"removed {name}: its word times were of an earlier .lrc",) * dropped
