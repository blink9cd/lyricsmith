"""--embed and --changed-list wiring for `transcribe`, via `lyricsmith_embed`."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

import at_located  # noqa: F401 - puts shared libraries on sys.path
import album_kit
import lyricsmith_embed
from at_types import LRC_SUFFIX, FileResult, Outcome, SetupError

#: The outcomes that wrote a sidecar pair.
WRITTEN: Final = frozenset({Outcome.TRANSCRIBED, Outcome.OVERWRITTEN})
#: Default album entry script, beside the sibling tools under the project root.
DEFAULT_ALBUM_ENTRY: Final = Path(__file__).resolve().parents[2] / "album" / "album.py"


def check_changed_list(changed_list: Path) -> None:
    """Verify an existing *changed_list* is readable; raise `SetupError` if not."""
    try:
        album_kit.ak_changed.existing_paths(changed_list)
    except album_kit.ak_changed.ChangedListError as error:
        raise SetupError(str(error)) from error


def album_prog(prog: str, entry_name: str) -> tuple[str, ...]:
    """The album tool's command words matching *prog*."""
    parts = prog.split()
    return (entry_name,) if len(parts) < 2 else (*parts[:-1], "album")


def embed_written(
    results: Sequence[FileResult],
    discovered: Sequence[Path],
    root: Path | None,
    *,
    entry: Path,
    run: lyricsmith_embed.AlbumRunner,
    changed_list: Path | None,
    prog: str,
    notice: Callable[[str], None],
) -> tuple[list[str], bool]:
    """Embed written tracks through `lyricsmith_embed`; return stdout lines and ok flag."""
    written = tuple(r.audio for r in results if r.outcome in WRITTEN)
    units = lyricsmith_embed.embed_units(written, discovered, root)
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
            embeds = lyricsmith_embed.embed_folders(units, entry, run, union=union)
    except album_kit.ak_changed.ChangedListError as error:
        notice(str(error))
        return [], False
    union_error = union.error if union is not None else None
    if union_error is not None:
        notice(union_error)
    album = album_prog(prog, entry.name)
    lines = lyricsmith_embed.embed_lines(embeds, album)
    lines += [
        f"stays a sidecar: {track.with_suffix(LRC_SUFFIX)}"
        f" (album embeds {lyricsmith_embed.SUPPORTED_FORMATS_LABEL} only)"
        for track in units.sidecars
    ]
    ok = all(item.ok for item in embeds) and union_error is None
    return lines, ok
