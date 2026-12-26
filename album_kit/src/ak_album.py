"""The album-level steps of a run: discovery, the album lock, and deferred interrupts.

`discover_tracks` finds every matching track under an album, and the links it skipped,
through `walk_album`, which a caller can also ask to raise on a folder it cannot list;
`album_lock` lets one run, or one undo, change an album at a time; and
`deferred_interrupt` holds a Ctrl-C while a file is saved in place, then raises it.
Nothing here prints.

The lock is a kernel lock on a file, taken through an injected *acquire* (the entry
point binds the shared ``run_lock`` library's), so the kernel releases it when its
holder dies, however it dies, and no process id is ever guessed at. The lock lives in
the tool's run folder configured by `ToolLayout`. A link at the run folder or at the
lock is refused before anything is created (`refuse_linked_run_folder`), so nothing can
land outside the album.
"""

from __future__ import annotations

import errno
import os
import signal
import stat
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Protocol

from ak_errors import AlbumKitError
from ak_errors import AlbumUnusableError as AlbumUnusableError
from ak_files import is_link_entry
from ak_layout import ToolLayout
from ak_run_folders import RunFolderLinkError as RunFolderLinkError
from ak_run_folders import is_link_or_junction
from ak_run_folders import refuse_linked_run_folder as refuse_linked_run_folder

if sys.platform == "win32":
    pass  # pragma: only-on win32
else:  # pragma: only-on posix
    import fcntl

#: Lock file creation mode for `acquire_album_lock`: readable by the running user alone.
_ALBUM_LOCK_MODE: Final = 0o600


class HeldLock(Protocol):
    """A lock this process holds until it calls `release`."""

    def release(self) -> None:
        """Drop the lock."""


#: Take the lock on a path without waiting: the held lock, or None when another has it.
AcquireLock = Callable[[Path], HeldLock | None]


class LockHeldError(AlbumKitError):
    """Another run, or an undo, holds the album lock."""


# --- Discovery -----------------------------------------------------------------------


def resolve_album(album: Path) -> Path:
    """*album* resolved once, so a symlinked album works; raise unless it is a folder."""
    resolved = Path(os.path.realpath(album))
    if not resolved.is_dir() or is_link_or_junction(resolved):
        raise AlbumUnusableError(f"{album} is not a directory")
    return resolved


def _is_skipped(name: str, layout: ToolLayout) -> bool:
    """True for a hidden name, the tool's run/lock folder, or an ignored entry."""
    return (
        name.startswith(".")
        or name == layout.run_folder_name
        or name == layout.lock_folder
        or name in layout.ignored_entries
    )


@dataclass(frozen=True)
class Discovery:
    """An album's tracks, and the links under it that were skipped, each sorted."""

    tracks: tuple[Path, ...]
    links: tuple[Path, ...]


def _visible(folder: Path, names: Sequence[str], layout: ToolLayout) -> Iterator[Path]:
    """The paths of *names* in *folder* that discovery inspects."""
    return (folder / name for name in names if not _is_skipped(name, layout))


def _album_order(album: Path, paths: Sequence[Path]) -> tuple[Path, ...]:
    """*paths* sorted by their album-relative POSIX path, for a stable report order."""
    return tuple(sorted(paths, key=lambda path: path.relative_to(album).as_posix()))


def walk_album(
    album: Path,
    layout: ToolLayout,
    *,
    onerror: Callable[[OSError], None] | None = None,
) -> Discovery:
    """Every track matching *layout* under *album*, recursively, and every link skipped.

    Hidden folders, the tool's run folder, and `layout.ignored_entries` are pruned. A
    linked track or folder is skipped and reported, never followed, so neither the run
    folder nor another album reached through a link joins the run. A junction counts as
    a linked folder: `os.walk` would enter one, since it reads as no symbolic link, so
    it is taken out of the walk here. A folder that cannot be listed is passed over
    unless *onerror* (`os.walk`'s own) raises.
    """
    tracks: list[Path] = []
    links: list[Path] = []
    for folder, dirs, files in os.walk(album, onerror=onerror, followlinks=False):
        here = Path(folder)
        if here != album:
            try:
                here_stat = os.lstat(here)
            except OSError:
                dirs.clear()
                continue
            if is_link_entry(here_stat) or not stat.S_ISDIR(here_stat.st_mode):
                dirs.clear()
                continue
        dir_set = set(dirs)
        file_set = set(files)
        keep_dirs: list[str] = []
        for path in _visible(here, [*dirs, *files], layout):
            try:
                entry_stat = os.lstat(path)
            except OSError:
                continue
            if is_link_entry(entry_stat):
                if path.name in dir_set or layout.is_track_name(path.name):
                    links.append(path)
            elif path.name in dir_set and stat.S_ISDIR(entry_stat.st_mode):
                keep_dirs.append(path.name)
            elif (
                path.name in file_set
                and layout.is_track_name(path.name)
                and stat.S_ISREG(entry_stat.st_mode)
            ):
                tracks.append(path)
        dirs[:] = keep_dirs
    return Discovery(_album_order(album, tracks), _album_order(album, links))


def discover_tracks(album: Path, layout: ToolLayout) -> Discovery:
    """`walk_album` of *album*; raise `AlbumUnusableError` when it holds no tracks."""
    found = walk_album(album, layout)
    if not found.tracks:
        links = found.links
        skipped = f" ({len(links)} link{'' if len(links) == 1 else 's'} skipped)"
        raise AlbumUnusableError(f"no tracks under {album}{skipped if links else ''}")
    return found


def album_relative(album: Path, path: Path) -> str:
    """*path*'s album-relative POSIX path, as a manifest names it; refuse one outside.

    Precondition: *album* is already resolved (as returned by `resolve_album`).
    """
    resolved = Path(os.path.realpath(path))
    if is_link_or_junction(resolved) or not resolved.is_relative_to(album):
        raise AlbumUnusableError(f"{path} is not under {album}")
    return resolved.relative_to(album).as_posix()


def track_selection(
    album: Path, found: Discovery, track: Path | None
) -> tuple[Path, ...]:
    """Every track found, or the one --track names; AlbumUnusableError when not found."""
    if track is None:
        return found.tracks
    relative = album_relative(album, track)
    chosen = album / relative
    if chosen not in found.tracks:
        raise AlbumUnusableError(f"--track {relative} is not a track of {album}")
    return (chosen,)


# --- The album lock ------------------------------------------------------------------


class _PosixAlbumLock:  # pragma: only-on posix
    """POSIX ``flock`` handle returned by `acquire_album_lock`."""

    def __init__(self, fd: int) -> None:
        self._fd = fd

    def release(self) -> None:
        """Drop the ``flock`` and close the descriptor."""
        if sys.platform == "win32":  # pragma: only-on win32
            return
        else:  # pragma: only-on posix
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)


def acquire_album_lock(path: Path) -> HeldLock | None:
    """Acquire an album lock at *path* without waiting; None when another holds it.

    On POSIX, opens with ``O_NOFOLLOW``, ``O_NONBLOCK``, and mode ``0o600``, verifies
    the opened descriptor is a regular file via ``fstat``, and takes a non-blocking
    exclusive ``flock``. On Windows, delegates to ``run_lock.acquire``.
    """
    if sys.platform == "win32":  # pragma: only-on win32
        import run_lock

        return run_lock.acquire(path, mode=_ALBUM_LOCK_MODE)
    else:  # pragma: only-on posix
        path.parent.mkdir(parents=True, exist_ok=True)
        flags = (
            os.O_RDWR
            | os.O_CREAT
            | os.O_NOFOLLOW
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOCTTY", 0)
        )
        fd = os.open(path, flags, _ALBUM_LOCK_MODE)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError(
                    errno.ENOTDIR, "album lock is not a regular file", str(path)
                )
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                return None
        except BaseException:
            os.close(fd)
            raise
        return _PosixAlbumLock(fd)


@contextmanager
def album_lock(
    album: Path, layout: ToolLayout, *, acquire: AcquireLock = acquire_album_lock
) -> Iterator[Path]:
    """Hold *album*'s lock for the block: one run or undo per album at a time.

    Raise `LockHeldError` when another holder has it, `RunFolderLinkError` before
    anything is created (or if a link was raced in during acquisition) when a run
    folder or the lock is a link, and the `OSError` *acquire* raises when the lock
    cannot be taken at all (a read-only album). A lock file left by a holder that died
    holds no lock, so it is simply taken. The lock lives in `layout.lock_folder`, which
    another layout may share.
    """
    refuse_linked_run_folder(album, layout)
    path = album / layout.lock_folder / layout.lock_name
    lock = acquire(path)
    if lock is None:
        raise LockHeldError(f"{path} is held by another run of this album")
    try:
        refuse_linked_run_folder(album, layout)
        yield path
    finally:
        lock.release()


# --- The deferred interrupt ----------------------------------------------------------


@dataclass
class _Received:
    """Whether a SIGINT arrived while it was deferred."""

    signals: list[int] = field(default_factory=list)

    def __call__(self, signum: int, _frame: object) -> None:
        """Record the signal instead of raising."""
        self.signals.append(signum)


@contextmanager
def deferred_interrupt() -> Iterator[None]:
    """Hold a Ctrl-C until the block ends, then raise `KeyboardInterrupt`.

    For a save in place, which an interrupt part-way would leave half-written. Off the
    main thread, when the current handler was not installed from Python (and so could
    not be put back), or when Ctrl-C is ignored (so there is nothing to raise), nothing
    is deferred.
    """
    previous = signal.getsignal(signal.SIGINT)
    off_main = threading.current_thread() is not threading.main_thread()
    if off_main or previous is None or previous is signal.SIG_IGN:
        yield
        return
    received = _Received()
    signal.signal(signal.SIGINT, received)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)
        if received.signals:
            raise KeyboardInterrupt
