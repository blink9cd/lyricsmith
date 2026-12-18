"""The album-level steps of a run: discovery, album lock, and deferred interrupts.

Delegates to `ak_album` with `LYRICSMITH_LAYOUT` bound while preserving lyricsmith's
existing function signatures and error wording. Nothing here prints.
"""

from __future__ import annotations

import signal as signal
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
import ak_album
from ak_album import AcquireLock as AcquireLock
from ak_album import AlbumUnusableError as AlbumUnusableError
from ak_album import Discovery as Discovery
from ak_album import HeldLock as HeldLock
from ak_album import LockHeldError as LockHeldError
from ak_album import RunFolderLinkError as RunFolderLinkError
from ak_album import album_relative as album_relative
from ak_album import deferred_interrupt as deferred_interrupt
from ak_album import resolve_album as resolve_album
from ak_album import track_selection as track_selection
from lyrics_run_folders import LOCK_NAME as LOCK_NAME
from lyrics_run_folders import LYRICSMITH_LAYOUT
from lyrics_run_folders import refuse_linked_run_folder as refuse_linked_run_folder


def walk_album(
    album: Path, *, onerror: Callable[[OSError], None] | None = None
) -> Discovery:
    """Every MP3 under *album*, recursively, and every link skipped; none is no error."""
    return ak_album.walk_album(album, LYRICSMITH_LAYOUT, onerror=onerror)


def discover_tracks(album: Path) -> Discovery:
    """`walk_album` of *album*; raise `AlbumUnusableError` when it holds no supported audio file."""
    found = walk_album(album)
    if not found.tracks:
        links = found.links
        skipped = f" ({len(links)} link{'' if len(links) == 1 else 's'} skipped)"
        raise AlbumUnusableError(
            f"no supported audio file under {album}{skipped if links else ''}"
        )
    return found


def album_lock(album: Path, *, acquire: AcquireLock) -> AbstractContextManager[Path]:
    """Hold *album*'s lock for the block: one run or undo per album at a time."""
    return ak_album.album_lock(album, LYRICSMITH_LAYOUT, acquire=acquire)
