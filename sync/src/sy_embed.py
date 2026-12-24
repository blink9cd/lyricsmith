"""--embed: run the album tool offline on each album that gained or changed a .lrc.

Delegates the shared implementation to `lyricsmith_project/src/lyricsmith_embed.py` while
keeping `sync`'s own defaults (`lyrics_records.is_track_name` and `sweep_child.album_argv`).
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import sy_located  # noqa: F401 - puts the other tools and libraries on sys.path
import album_kit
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


def check_changed_list(changed_list: Path | None) -> list[str]:
    """Return a setup problem list when an existing *changed_list* cannot be read."""
    if changed_list is None:
        return []
    try:
        album_kit.ak_changed.existing_paths(changed_list)
    except album_kit.ak_changed.ChangedListError as error:
        return [str(error)]
    return []


def embed_folders(
    folders: EmbedUnits,
    entry: Path,
    run: AlbumRunner = run_album,
    *,
    union: album_kit.ak_changed.ChangedUnion | None = None,
) -> list[EmbedResult]:
    """Run album on each unit in turn until one is interrupted; each result, loose last."""

    def _argv(album_entry: Path, folder: Path, changed_list: Path | None) -> list[str]:
        return album_argv(
            album_entry, folder, lang=None, offline=True, changed_list=changed_list
        )

    return lyricsmith_embed.embed_folders(
        folders, entry, run, union=union, build_argv=_argv
    )


def _stderr_notice(text: str) -> None:  # pragma: no cover - stderr writer seam
    """Write a single notice line to stderr."""
    print(text, file=sys.stderr, flush=True)


def embed_with_changed_list(
    folders: EmbedUnits,
    entry: Path,
    run: AlbumRunner,
    *,
    changed_list: Path | None,
    notice: Callable[[str], None] = _stderr_notice,
) -> tuple[list[EmbedResult], bool]:
    """Embed *folders*, merging child changed lists into *changed_list* when given."""
    try:
        with contextlib.ExitStack() as stack:
            union = (
                stack.enter_context(
                    album_kit.ak_changed.changed_union(
                        changed_list, notice, layout=lyricsmith_embed.EMBED_LAYOUT
                    )
                )
                if changed_list is not None
                else None
            )
            embeds = embed_folders(folders, entry, run, union=union)
    except album_kit.ak_changed.ChangedListError as error:
        notice(str(error))
        return [], False
    union_error = union.error if union is not None else None
    if union_error is not None:
        notice(union_error)
    return embeds, union_error is None
