"""The track a run had in hand when a Ctrl-C stopped it, and whether it wrote its .lrc.

A run notes each track as it takes it in hand (`InHand`): its place in the plan, its plan,
and its .lrc entry just before it was timed (`lrc_identity`). A Ctrl-C that lands after
the track's .lrc was written but before its result was kept leaves no result for it;
`written_in_hand` tells that case apart from the file's mere presence, so the stopped
run's footer and record both count the track as timed.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

from sy_types import LRC_SUFFIX, Action, Outcome, Planned, TrackResult

#: Each action that writes a .lrc, and the outcome a write it finished ends as.
WRITING_OUTCOMES: Final = MappingProxyType(
    {Action.TIME: Outcome.TIMED, Action.RETIME: Outcome.RETIMED}
)
#: A directory entry's identity: its inode and its modification time in nanoseconds.
Identity = tuple[int, int]


@dataclass(frozen=True)
class InHand:
    """The track being timed: its place in the plan, its plan, its .lrc entry before."""

    index: int
    planned: Planned
    before: Identity | None


def _entry(lrc: Path) -> os.stat_result | None:
    """The entry named *lrc*, never followed; None when there is none to read."""
    try:
        return os.lstat(lrc)
    except OSError:
        return None


def _identity(entry: os.stat_result) -> Identity:
    """*entry*'s inode and modification time, which an atomic replace both change."""
    return entry.st_ino, entry.st_mtime_ns


def lrc_identity(lrc: Path) -> Identity | None:
    """The identity of the entry named *lrc*, never followed; None when there is none."""
    entry = _entry(lrc)
    return None if entry is None else _identity(entry)


def written_in_hand(in_hand: InHand | None, done: int) -> tuple[TrackResult, ...]:
    """The result of the track a Ctrl-C stopped in hand, when it wrote its .lrc.

    *done* counts the results kept; a track in hand at that place has none. A .lrc
    may sit beside a track planned to be timed and stay there (a stamps-only file a
    .txt with words outranks, a link, a folder), so only a regular file whose entry
    differs from the one before the track was taken counts. The write replaces the
    entry atomically, under a new inode, so a re-time is told apart too.
    """
    if in_hand is None or in_hand.index != done:
        return ()
    outcome = WRITING_OUTCOMES.get(in_hand.planned.action)
    audio = in_hand.planned.audio
    entry = _entry(audio.with_suffix(LRC_SUFFIX))
    if outcome is None or entry is None or not stat.S_ISREG(entry.st_mode):
        return ()
    if _identity(entry) == in_hand.before:
        return ()
    return (TrackResult(audio, outcome),)
