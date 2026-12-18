"""--embed: run the album tool offline on each album that gained or changed a .lrc.

Delegates the shared implementation to `lyricsmith_project/src/lyricsmith_embed.py` while
keeping `sync`'s own defaults (`lyrics_records.is_track_name` and `sweep_child.album_argv`).
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path

import sy_located  # noqa: F401 - puts the other tools and libraries on sys.path
import lyricsmith_embed
from lyrics_records import is_track_name
from lyricsmith_embed import (
    ALBUM_TIMEOUT_S as ALBUM_TIMEOUT_S,
    LIBRARY_DEPTH as LIBRARY_DEPTH,
    AlbumRunner as AlbumRunner,
    EmbedResult as EmbedResult,
    EmbedStop as EmbedStop,
    EmbedUnits as EmbedUnits,
    embed_result as embed_result,
)
from sweep_child import ChildResult, Spawn, album_argv, run_child as run_child


def embed_units(
    written: Sequence[Path], discovered: Sequence[Path], root: Path
) -> EmbedUnits:
    """The folders that embed *written*, given every track *discovered* under *root*."""
    return lyricsmith_embed.embed_units(
        written, discovered, root, is_embeddable=is_track_name
    )


def run_album(
    argv: Sequence[str], timeout: float, *, popen: Spawn = subprocess.Popen
) -> ChildResult:
    """Run *argv* bounded by *timeout*; how it ended."""
    return lyricsmith_embed.run_album(argv, timeout, popen=popen)


def embed_folders(
    folders: EmbedUnits, entry: Path, run: AlbumRunner = run_album
) -> list[EmbedResult]:
    """Run album on each unit in turn until one is interrupted; each result, loose last."""

    def _argv(album_entry: Path, folder: Path, changed_list: Path | None) -> list[str]:
        return album_argv(
            album_entry, folder, lang=None, offline=True, changed_list=changed_list
        )

    return lyricsmith_embed.embed_folders(folders, entry, run, build_argv=_argv)
