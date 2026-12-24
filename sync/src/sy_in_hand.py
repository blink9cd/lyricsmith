"""The track a run had in hand when a Ctrl-C stopped it, and whether it wrote its file.

A run notes each track as it takes it in hand (`InHand`): its place in the plan, its plan,
and the entry, just before, of the file it writes (`lrc_identity`): its .lrc, or its .ttml
when its words alone are wanted (`written_file`). A Ctrl-C that lands after
that file was written but before its result was kept leaves no result for it;
`written_in_hand` tells that case apart from the file's mere presence, and from a .lrc
another program wrote meanwhile, so the stopped run's footer and record both count the
track as timed only when this run timed it.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Final

import sy_located  # noqa: F401 - puts the shared libraries on sys.path
from lyrics_album import deferred_interrupt
from lyricsmith_word_times import TTML_SUFFIX, WordFile, lrc_digest, word_file
from sy_types import LRC_SUFFIX, Action, Outcome, Planned, TrackResult


@contextmanager
def absorbed_interrupt() -> Iterator[None]:
    """Hold a Ctrl-C until the block ends, then drop it.

    For a run a first Ctrl-C has stopped already: a second one, while the run records its
    last track and prints its footer, asks for nothing more and must cost neither.
    """
    try:
        with deferred_interrupt():
            yield
    except KeyboardInterrupt:
        return


#: Each action that writes a file, and the outcome a write it finished ends as.
WRITING_OUTCOMES: Final = MappingProxyType(
    {
        Action.TIME: Outcome.TIMED,
        Action.RETIME: Outcome.RETIMED,
        Action.FILL: Outcome.WORDS_ADDED,
    }
)
#: A directory entry's identity: its inode and its modification time in nanoseconds.
Identity = tuple[int, int]


@dataclass(frozen=True)
class InHand:
    """The track being timed: its place in the plan, its plan, and what was done to it.

    *before* is the entry of the file it writes (`written_file`) as it was before.
    """

    index: int
    planned: Planned
    before: Identity | None
    #: Each stale .ttml removed for it, or why not, until its rows have printed.
    notes: list[str] = field(default_factory=list)
    #: The fingerprint of the .lrc text about to be written, once there is one.
    intended: list[str] = field(default_factory=list)


def written_file(planned: Planned) -> Path:
    """The file *planned* writes: the .ttml when its words alone are wanted, or the .lrc."""
    suffix = TTML_SUFFIX if planned.action is Action.FILL else LRC_SUFFIX
    return planned.audio.with_suffix(suffix)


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


def _holds_words(audio: Path) -> bool:
    """True when *audio*'s .ttml is this tool's and current, so not one a person saved."""
    try:
        return word_file(audio) is WordFile.CURRENT
    except OSError:
        return False


def _holds_intended(in_hand: InHand) -> bool:
    """True when the track's .lrc is the text this run set out to write there."""
    try:
        return lrc_digest(written_file(in_hand.planned)) in in_hand.intended
    except OSError:
        return False


def written_in_hand(in_hand: InHand | None, done: int) -> tuple[TrackResult, ...]:
    """The result of the track a Ctrl-C stopped in hand, when it wrote its .lrc.

    *done* counts the results kept; a track in hand at that place has none. A .lrc
    may sit beside a track planned to be timed and stay there (a stamps-only file a
    .txt with words outranks, a link, a folder), so only a regular file whose entry
    differs from the one before the track was taken counts. The write replaces the
    entry atomically, under a new inode, so a re-time is told apart too. Another program
    can write there meanwhile, so a .lrc counts only when it holds what this run was
    writing, and a fill only when the .ttml there is this tool's and current.
    """
    if in_hand is None or in_hand.index != done:
        return ()
    outcome = WRITING_OUTCOMES.get(in_hand.planned.action)
    audio = in_hand.planned.audio
    entry = _entry(written_file(in_hand.planned))
    if outcome is None or entry is None or not stat.S_ISREG(entry.st_mode):
        return ()
    if _identity(entry) == in_hand.before:
        return ()
    fills = outcome is Outcome.WORDS_ADDED
    if not (_holds_words(audio) if fills else _holds_intended(in_hand)):
        return ()
    return (TrackResult(audio, outcome, tuple(in_hand.notes)),)
