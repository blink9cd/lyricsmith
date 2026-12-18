"""Where an album's runs live: the ``.lyricsmith`` run folder, delegated to `ak_run_folders`.

Defines `LYRICSMITH_LAYOUT` once and binds it for every run-folder lookup helper so callers
keep their existing signatures while sharing the underlying implementation with `album_kit`.
"""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final, Protocol

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
import ak_run_folders
from ak_errors import AlbumUnusableError as AlbumUnusableError
from ak_errors import NoRunError as NoRunError
from ak_layout import ToolLayout
from ak_run_folders import MANIFEST_NAME as MANIFEST_NAME
from ak_run_folders import NO_SUFFIX as NO_SUFFIX
from ak_run_folders import RUN_ID_FORMAT as RUN_ID_FORMAT
from ak_run_folders import RUN_ID_PATTERN as RUN_ID_PATTERN
from ak_run_folders import RunFolderLinkError as RunFolderLinkError
from ak_run_folders import RunIdFormatError as RunIdFormatError
from ak_run_folders import is_link_or_junction as is_link_or_junction
from ak_run_folders import make_exclusive_dir as make_exclusive_dir
from ak_run_folders import run_id_pattern as run_id_pattern
from ak_run_folders import run_id_regex as run_id_regex
from ak_run_folders import run_order as run_order

#: The hidden folder under an album that holds the lock and each run's folder.
RUN_FOLDER_NAME: Final = ".lyricsmith"
#: The lock file's name in the run folder.
LOCK_NAME: Final = "lock"
#: The folder in the run folder where sync timing keeps its own records.
SYNC_RECORDS_NAME: Final = "sync"


class _Lstat(Protocol):
    """Protocol matching `os.lstat` for the junction-test seam on this module."""

    def __call__(
        self,
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        *,
        dir_fd: int | None = None,
    ) -> os.stat_result:
        """Return stat metadata for *path* without following symbolic links."""


#: File suffixes recognized as supported audio tracks (compared case-insensitively).
TRACK_SUFFIXES: Final = frozenset({".mp3", ".flac", ".m4a", ".ogg", ".opus"})


def _is_track_name(name: str) -> bool:
    """Whether *name* ends with a supported track extension (case-insensitive).

    A name that is the suffix alone, such as ``.mp3`` or ``.flac``, has no suffix in
    `PurePosixPath` and is treated as a hidden file, not a track.
    """
    return PurePosixPath(name).suffix.casefold() in TRACK_SUFFIXES


#: Tool layout shared across lyricsmith's album_kit delegations.
LYRICSMITH_LAYOUT: Final = ToolLayout(
    tool_name="lyricsmith",
    run_folder_name=RUN_FOLDER_NAME,
    is_track_name=_is_track_name,
    lock_name=LOCK_NAME,
    ignored_entries=frozenset({SYNC_RECORDS_NAME}),
)


def refuse_linked_run_folder(album: Path) -> None:
    """Raise `RunFolderLinkError` when *album*'s run folder, or its lock, is a link."""
    ak_run_folders.refuse_linked_run_folder(album, LYRICSMITH_LAYOUT)


def run_parent(album: Path) -> Path | None:
    """*album*'s run folder when it exists and is no link or junction, else None."""
    return ak_run_folders.run_parent(album, LYRICSMITH_LAYOUT)


def run_folder(album: Path, run_id: str) -> Path:
    """Where run *run_id* lives, or would be created: its name in the run folder."""
    return ak_run_folders.run_folder(album, run_id, LYRICSMITH_LAYOUT)


def run_ids(album: Path) -> frozenset[str]:
    """The ids of *album*'s runs: each valid run folder holding a manifest."""
    return ak_run_folders.run_ids(album, LYRICSMITH_LAYOUT)


def select_run(album: Path, run_id: str | None) -> Path:
    """The folder of run *run_id* under *album*, or of the newest run when it is None."""
    return ak_run_folders.select_run(album, run_id, LYRICSMITH_LAYOUT)


def newer_runs(album: Path, run_id: str) -> tuple[str, ...]:
    """The ids of *album*'s runs that sort after *run_id*, oldest first."""
    return ak_run_folders.newer_runs(album, run_id, LYRICSMITH_LAYOUT)


def runs_newest_first(album: Path) -> tuple[Path, ...]:
    """*album*'s run folders, newest first, sorted as `select_run` sorts them."""
    return ak_run_folders.runs_newest_first(album, LYRICSMITH_LAYOUT)


if TYPE_CHECKING:  # pragma: no cover - static re-export for type checkers only
    from ak_run_folders import manifest_present as manifest_present


class _ManifestPresent(Protocol):
    """Protocol matching `ak_run_folders.manifest_present` for the test seam."""

    def __call__(self, run_dir: Path) -> bool:
        """Return whether *run_dir* holds a ``manifest.json`` entry."""


#: Original `ak_run_folders.manifest_present` restored when a patch exits.
_ORIG_MANIFEST_PRESENT: Final[_ManifestPresent] = ak_run_folders.manifest_present


class _RunFoldersModule(types.ModuleType):
    """Module proxy forwarding `lstat` and `manifest_present` patches to `ak_run_folders`."""

    @property
    def lstat(self) -> _Lstat:
        """The `lstat` callable used by `ak_run_folders` link/junction guards."""
        return ak_run_folders.lstat

    @lstat.setter
    def lstat(self, value: _Lstat) -> None:
        ak_run_folders.lstat = value

    @lstat.deleter
    def lstat(self) -> None:
        ak_run_folders.lstat = os.lstat

    @property
    def manifest_present(self) -> _ManifestPresent:
        """The `manifest_present` callable used by `ak_run_folders`."""
        return ak_run_folders.manifest_present

    @manifest_present.setter
    def manifest_present(self, value: _ManifestPresent) -> None:
        ak_run_folders.manifest_present = value

    @manifest_present.deleter
    def manifest_present(self) -> None:
        ak_run_folders.manifest_present = _ORIG_MANIFEST_PRESENT


sys.modules[__name__].__class__ = _RunFoldersModule
