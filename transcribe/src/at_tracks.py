"""Strict ``--tracks-from`` reader shared with the transcribe option and mode layers.

Reads one absolute path per line, UTF-8, LF-terminated, never through a symlink, using
the same ``album_kit`` helpers as ``sync`` and ``sweep``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

import at_located  # noqa: F401 - puts shared libraries on sys.path
import album_kit
from at_types import SetupError

#: Maximum size of a --tracks-from file, matching album_kit's --changed-list bound.
MAX_TRACKS_FROM_BYTES: Final = album_kit.ak_changed.MAX_CHANGED_LIST_BYTES


def read_tracks_from(target: Path) -> tuple[Path, ...]:
    """Return the deduplicated absolute track paths in *target*, preserving order."""
    try:
        data = album_kit.ak_sweep_ledger.read_unlinked(
            target, MAX_TRACKS_FROM_BYTES + 1
        )
    except OSError as error:
        raise SetupError(f"--tracks-from {target}: cannot be read ({error})") from None
    if len(data) > MAX_TRACKS_FROM_BYTES:
        raise SetupError(
            f"--tracks-from {target}: more than {MAX_TRACKS_FROM_BYTES} bytes"
        )
    paths = album_kit.ak_changed.parse_changed_list(data)
    if paths is None:
        raise SetupError(
            f"--tracks-from {target}: not a track list (one absolute path per line, "
            "UTF-8, each line ended by a linefeed)"
        )
    return tuple(Path(item) for item in dict.fromkeys(paths))


def listed_error(audio: Path, root: Path | None) -> str | None:
    """Return why a listed *audio* is unsafe under *root* (or standalone when None)."""
    return link_error(audio) if root is None else containment_error(audio, root)


def link_error(audio: Path) -> str | None:
    """Return why *audio* or any of its ancestor folders is a symlink/junction, or None."""
    if album_kit.ak_run_folders.is_link_or_junction(audio):
        return "is a symbolic link"
    for current in audio.parents:
        if album_kit.ak_run_folders.is_link_or_junction(current):
            return "is inside a symbolic link"
    return None


def containment_error(audio: Path, root: Path) -> str | None:
    """Return why a listed *audio* escapes *root* or crosses a symlink, or None."""
    real_root = os.path.realpath(root)
    real_audio = os.path.realpath(audio)
    try:
        inside = os.path.commonpath((real_root, real_audio)) == real_root
    except ValueError:  # pragma: no cover - Windows different drives only
        inside = False
    if not inside or real_audio == real_root:
        return f"not under --path {root}"
    if album_kit.ak_run_folders.is_link_or_junction(audio):
        return "is a symbolic link"
    for current in audio.parents:
        if current == root or os.path.realpath(current) == real_root:
            return None
        if album_kit.ak_run_folders.is_link_or_junction(current):
            return "is inside a symbolic link"
    return None  # pragma: no cover - real_audio is strictly inside real_root
