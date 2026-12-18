"""A sweep's ``--changed-list``: the union of every album's list, rewritten as it goes.

Delegates the generic list union and existing-list reader to `ak_changed` with
`LYRICSMITH_LAYOUT` bound, keeping lyricsmith's ``--hold-for-genius`` list (`HELD`,
`sweep_lists`) and preserving the module's existing constructor signature and test
seams. Nothing here prints.
"""

from __future__ import annotations

import sys
import tempfile as tempfile
import types
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import sweep_located  # noqa: F401 - puts album and the libraries on sys.path
import ak_changed
import lyrics_album
import lyrics_changed
from ak_changed import CHANGED as CHANGED
from ak_changed import ChangedListError as ChangedListError
from ak_changed import ExistingListError as ExistingListError
from ak_changed import ListKind as ListKind
from ak_changed import ScratchFolderError as ScratchFolderError
from ak_changed import _Pending as _Pending
from ak_changed import existing_paths as existing_paths
from ak_changed import list_errors as list_errors
from ak_changed import made_something as made_something
from ak_layout import ToolLayout
from lyrics_run_folders import LYRICSMITH_LAYOUT

#: The list of tracks a fix pass held for Genius.
HELD = ListKind(
    lyrics_changed.HOLD_FLAG,
    every_mp3=False,
    advice="hold what it names apart, then remove it or name another file",
)


@dataclass
class ChangedUnion(ak_changed.ChangedUnion):
    """The union of the albums' lists so far, bound to `LYRICSMITH_LAYOUT` by default."""

    layout: ToolLayout = LYRICSMITH_LAYOUT

    def _discover_tracks(self, album: Path) -> lyrics_album.Discovery:
        """Discover *album*'s MP3s through `lyrics_album.discover_tracks`."""
        return lyrics_album.discover_tracks(album)


@contextmanager
def changed_union(
    target: Path | None,
    notice: Callable[[str], None],
    *,
    restart: bool = False,
    kind: ListKind = CHANGED,
) -> Iterator[ChangedUnion | None]:
    """A union writing to *target* for the block, closed however it ends; None for None."""
    with ak_changed.open_changed_union(
        target,
        notice,
        layout=LYRICSMITH_LAYOUT,
        union_cls=ChangedUnion,
        restart=restart,
        kind=kind,
    ) as union:
        yield union


@contextmanager
def sweep_lists(
    changed: Path | None,
    held: Path | None,
    notice: Callable[[str], None],
    *,
    restart: bool = False,
) -> Iterator[tuple[ChangedUnion | None, ChangedUnion | None]]:
    """The ``--changed-list`` union and the ``--hold-for-genius`` one, for the block.

    Each is `changed_union`'s, None for a list not asked for; the held one is opened
    second, so an existing changed list that cannot be read is said first.
    """
    with (
        changed_union(changed, notice, restart=restart) as changed_kept,
        changed_union(held, notice, restart=restart, kind=HELD) as held_kept,
    ):
        yield changed_kept, held_kept


if TYPE_CHECKING:  # pragma: no cover - static re-export for type checkers only
    from ak_changed import MAX_CHANGED_LIST_BYTES as MAX_CHANGED_LIST_BYTES

#: Original `ak_changed.MAX_CHANGED_LIST_BYTES` restored when a patch exits.
_ORIG_MAX_CHANGED_LIST_BYTES: Final[int] = ak_changed.MAX_CHANGED_LIST_BYTES


class _ChangedModule(types.ModuleType):
    """Module proxy forwarding `MAX_CHANGED_LIST_BYTES` patches to `ak_changed`."""

    @property
    def MAX_CHANGED_LIST_BYTES(self) -> int:
        """The largest existing list read by `ak_changed.existing_paths`."""
        return ak_changed.MAX_CHANGED_LIST_BYTES

    @MAX_CHANGED_LIST_BYTES.setter
    def MAX_CHANGED_LIST_BYTES(self, value: int) -> None:
        ak_changed.MAX_CHANGED_LIST_BYTES = value

    @MAX_CHANGED_LIST_BYTES.deleter
    def MAX_CHANGED_LIST_BYTES(self) -> None:
        ak_changed.MAX_CHANGED_LIST_BYTES = _ORIG_MAX_CHANGED_LIST_BYTES


sys.modules[__name__].__class__ = _ChangedModule
