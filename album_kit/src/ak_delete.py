"""Safe folder deletion that never traverses symbolic links, junctions, or swaps.

`chosen_delete` picks the deletion function on every host. Where
``shutil.rmtree.avoids_symlink_attacks`` is true it returns `shutil.rmtree`, whose walk
holds each folder open by descriptor and so cannot be led out of it. Where that flag is
false (Windows Python, or a POSIX Python without descriptor-relative calls) it returns
`delete_tree`, this module's own walk.

**What it guards against.** The deleted folder may sit inside an untrusted directory that
holds symbolic links, Windows junctions, or other reparse points pointing outside. The
delete removes such entries as links and never touches their targets, and refuses to
continue if a folder is swapped for another folder or a link while the walk is inside it.

**The walk.** `delete_tree` inspects every entry with `os.lstat`, which never follows the
entry itself. An entry is treated as a link when its mode says so or, on Windows, when
``st_file_attributes`` carries ``FILE_ATTRIBUTE_REPARSE_POINT``. A link is removed as
itself: with `os.rmdir` when it carries the directory bit (a Windows folder link or
junction), and with `os.unlink` otherwise. Real folders are traversed using an explicit
stack so arbitrary nesting cannot exhaust the interpreter stack. A top path that is a
link or not a folder raises `TreeChangedError`.

**The identity check.** Each entered folder's `os.lstat` result is retained and
re-verified before listing, after listing, before removing each entry, and before its own
`os.rmdir`. A mismatch raises `TreeChangedError` and stops deleting immediately.
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Final, Protocol


class StatLike(Protocol):
    """The parts of an `os.lstat` result the walk reads."""

    @property
    def st_mode(self) -> int:
        """The file type and permission bits."""

    @property
    def st_dev(self) -> int:
        """The device (on Windows, the volume serial) the entry is on."""

    @property
    def st_ino(self) -> int:
        """The entry's inode (on Windows, its file ID)."""


#: How the walk reads one entry without following it; a test passes a stand-in.
Lstat = Callable[[Path], StatLike]
#: How a folder is deleted.
DeleteFolder = Callable[[Path], None]

#: The Windows attribute bits a link is known by, read with `getattr` so any host's
#: result serves: POSIX results carry no ``st_file_attributes`` at all.
_REPARSE: Final = stat.FILE_ATTRIBUTE_REPARSE_POINT
_FOLDER_BIT: Final = stat.FILE_ATTRIBUTE_DIRECTORY
#: What a refused folder's error says.
_CHANGED: Final = "is a link, not a folder, or another folder than the one entered"


class TreeChangedError(OSError):
    """A folder the walk was given or entered is a link, no folder, or another since."""


def chosen_delete(avoids_symlink_attacks: bool | None = None) -> DeleteFolder:
    """Return `shutil.rmtree` where it resists links, else `delete_tree`.

    *avoids_symlink_attacks* None reads this Python's own flag, and reads
    `shutil.rmtree` at call time rather than import time so tests patching either one
    reach what they patched.
    """
    rmtree = shutil.rmtree
    if avoids_symlink_attacks is None:
        avoids_symlink_attacks = rmtree.avoids_symlink_attacks
    return rmtree if avoids_symlink_attacks else delete_tree


def is_link(found: StatLike) -> bool:
    """Whether *found* is a symbolic link, a junction, or any other reparse point."""
    attributes = int(getattr(found, "st_file_attributes", 0))
    return stat.S_ISLNK(found.st_mode) or bool(attributes & _REPARSE)


def is_folder(found: StatLike) -> bool:
    """Whether *found* is a folder the walk may enter: a folder, and no link."""
    return stat.S_ISDIR(found.st_mode) and not is_link(found)


def same_folder(now: StatLike, decided: StatLike) -> bool:
    """Whether *now* is still the folder *decided* was: no link, the same identity."""
    return is_folder(now) and (now.st_dev, now.st_ino) == (
        decided.st_dev,
        decided.st_ino,
    )


def delete_tree(top: Path, *, lstat: Lstat = os.lstat) -> None:
    """Delete the folder *top* and everything in it, never through a link.

    Raises `TreeChangedError` when *top* is a link or no folder, or when a folder the
    walk entered reads as another before a step inside it; the `OSError` a removal
    raises, as a busy or read-only entry's would, stops it too. Whatever is not yet
    deleted then stays.
    """
    first = lstat(top)
    if not is_folder(first):
        raise TreeChangedError(errno.ENOTDIR, _CHANGED, str(top))
    pending: list[tuple[Path, StatLike, bool]] = [(top, first, False)]
    while pending:
        folder, decided, emptied = pending.pop()
        if emptied:
            _confirm(folder, decided, lstat)
            os.rmdir(folder)
            continue
        # Pushed back first, so it is popped, and removed, after every folder in it.
        pending.append((folder, decided, True))
        pending.extend(_clear(folder, decided, lstat))


def _clear(
    folder: Path,
    decided: StatLike,
    lstat: Lstat,
) -> list[tuple[Path, StatLike, bool]]:
    """Remove every entry of *folder* that is no folder; return its folders to enter.

    The entries are listed whole before any is removed, so the listing never reads a
    folder that is changing under it.
    """
    _confirm(folder, decided, lstat)
    with os.scandir(folder) as entries:
        names = [entry.name for entry in entries]
    _confirm(folder, decided, lstat)
    inner: list[tuple[Path, StatLike, bool]] = []
    for name in names:
        entry = folder / name
        found = lstat(entry)
        if is_folder(found):
            inner.append((entry, found, False))
            continue
        _confirm(folder, decided, lstat)
        _remove_entry(entry, found)
    return inner


def _remove_entry(entry: Path, found: StatLike) -> None:
    """Remove *entry*, a file or a link, as itself and never what it points to.

    A folder link or a junction carries the folder bit on Windows, and `os.rmdir`
    removes it without touching its target; a POSIX link to a folder carries none, and
    `os.unlink` removes it.
    """
    attributes = int(getattr(found, "st_file_attributes", 0))
    if stat.S_ISDIR(found.st_mode) or attributes & _FOLDER_BIT:
        os.rmdir(entry)
    else:
        os.unlink(entry)


def _confirm(folder: Path, decided: StatLike, lstat: Lstat) -> None:
    """Raise `TreeChangedError` unless *folder*'s path still names the folder decided on."""
    if not same_folder(lstat(folder), decided):
        raise TreeChangedError(errno.ENOTDIR, _CHANGED, str(folder))
