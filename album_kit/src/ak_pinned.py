"""One name held to one file while a step writes it: `pinned`, and the open's check.

A workflow step matches a track to its planned record by file identity, verifies the
track's name still names that file, then opens it by name across subsequent stages.
Inside `pinned`, every open of the pinned path calls `refuse_unless_pinned`, which checks
the opened descriptor's own `os.fstat` identity. If another file was swapped in under the
name since the check, the descriptor is closed and `PinnedFileError` is raised. Any other
path opens unchanged. Nothing here prints.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

#: A file's identity: its device and its file number, the same for every spelling of
#: its path.
FileIdentity = tuple[int, int]


class PinnedFileError(OSError):
    """The file opened under a pinned name is not the file the name was pinned to."""


@dataclass(frozen=True)
class _Pin:
    """One name held to one file, and why another file under it is refused."""

    path: Path
    identity: FileIdentity
    why: str


#: The pin the running step holds, if any. A context variable rather than a module
#: global, so a thread the step starts sees none and a pin ends with its block alone.
_PIN: ContextVar[_Pin | None] = ContextVar("album_kit_pin", default=None)


@contextlib.contextmanager
def pinned(path: Path, identity: FileIdentity, why: str) -> Iterator[None]:
    """Hold every checked open of *path* in the block to the file *identity* names.

    An open that finds another file under *path* closes its descriptor and raises
    `PinnedFileError` saying *why*. The pin is matched by *path* as given.
    """
    token = _PIN.set(_Pin(path, identity, why))
    try:
        yield
    finally:
        _PIN.reset(token)


def refuse_unless_pinned(descriptor: int, path: Path) -> None:
    """Raise `PinnedFileError` when *path* is pinned to another file than *descriptor*'s.

    Raises what `os.fstat` raises, too. Any error raised here closes *descriptor*
    first, so a refused open never leaks it.
    """
    pin = _PIN.get()
    if pin is None or pin.path != path:
        return
    try:
        opened = os.fstat(descriptor)
        if (opened.st_dev, opened.st_ino) != pin.identity:
            raise PinnedFileError(pin.why)
    except BaseException:
        os.close(descriptor)
        raise
