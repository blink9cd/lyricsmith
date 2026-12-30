"""The ``--changed-list`` file and ``--hold-for-genius`` list for lyricsmith album.

Re-exports the generic list codec and atomic save helpers from `ak_changed` while keeping
lyricsmith-specific track selection (`run_changed`, `undo_changed`, `held_changed`) and
`HOLD_FLAG`. Nothing here prints.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
from ak_changed import CHANGED_FLAG as CHANGED_FLAG
from ak_changed import REASON_CR as REASON_CR
from ak_changed import REASON_LINEFEED as REASON_LINEFEED
from ak_changed import REASON_NOT_UTF8 as REASON_NOT_UTF8
from ak_changed import REASON_NUL as REASON_NUL
from ak_changed import REASON_RELATIVE as REASON_RELATIVE
from ak_changed import LeftOut as LeftOut
from ak_changed import format_changed_list as format_changed_list
from ak_changed import joined as joined
from ak_changed import left_out_notice as left_out_notice
from ak_changed import parse_changed_list as parse_changed_list
from ak_changed import refusal as refusal
from ak_changed import said_once as said_once
from ak_changed import save_changed_list as save_changed_list
from ak_changed import write_changed_list as write_changed_list
from lyrics_outcomes import HELD_FOR_GENIUS
from lyrics_records import (
    ErrorStage,
    ManifestTrack,
    OutcomeStatus,
    UndoTrackResult,
)

#: The option naming a fix's held tracks, as the album tool and the sweep take it.
HOLD_FLAG = "--hold-for-genius"

#: The stages whose step saves the track itself: a track whose error was raised in one
#: may have been saved before it (a save whose read-back then failed, say).
_SAVING_STAGES = frozenset({ErrorStage.EMBED, ErrorStage.STRIP})


def _listed(album: Path, relative: str) -> str:
    """The absolute path a list names a track of *album* by; the track's never resolved."""
    return os.path.abspath(album / relative)


def run_changed(album: Path, tracks: Iterable[ManifestTrack]) -> tuple[str, ...]:
    """The MP3s of a run's or a strip's *tracks* it saved, in run order.

    A track whose frames were written or stripped is listed, and so is one whose
    error was raised while its MP3 was being saved (`_SAVING_STAGES`): a save whose
    read-back then failed changed the file, though no frames are recorded as written.
    A track never reached is not.
    """
    return tuple(
        _listed(album, track.path)
        for track in tracks
        if track.after is not None
        and (
            track.after.frames_written
            or (
                track.after.error is not None
                and track.after.error.stage in _SAVING_STAGES
            )
        )
    )


def undo_changed(album: Path, results: Iterable[UndoTrackResult]) -> tuple[str, ...]:
    """The MP3s an undo saved, or may have saved before failing, in undo order."""
    return tuple(_listed(album, result.path) for result in results if result.saved)


def held_changed(album: Path, tracks: Iterable[ManifestTrack]) -> tuple[str, ...]:
    """The MP3s of a fix's *tracks* it held for Genius, in run order: none was saved."""
    return tuple(
        _listed(album, track.path)
        for track in tracks
        if track.after is not None
        and track.after.status is OutcomeStatus.KEPT_EXISTING
        and track.after.withheld == HELD_FOR_GENIUS
    )
