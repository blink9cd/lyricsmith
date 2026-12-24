"""Each track's planned action, read from its sidecars by album's own rules.

album's `plan_sidecars` decides what a track's sidecars hold: the same names and
suffixes, a link followed only inside the track's folder, the same decode and size cap.
So this tool and album never disagree about a track. Two tracks sharing one .lrc are
caught here too: the first keeps its plan, each later one is refused. Nothing here writes.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import Final

import sy_located  # noqa: F401 - puts the other tools and libraries on sys.path
from lyrics_heard import text_fingerprint
from lyrics_heard_store import HeardRecord
from lyrics_model import WORD_STAMP, PlainLyrics, Source, SyncedLyrics
from lyrics_sidecar import (
    UNREADABLE,
    plan_sidecars,
    read_sidecar_text,
)
from lyrics_slots import Slot, sidecar_entry
from lyricsmith_word_times import TTML_SUFFIX, WordFile, word_file
from sy_lrc import lrc_seen
from sy_text import text_lines, tokenize
from sy_types import LRC_SUFFIX, TXT_SUFFIX, Action, Planned, TimedLrc

#: A walked name's rows that are no track: a skipped link, or not a regular file.
UNCLAIMED = frozenset({Action.SKIP_LINKED, Action.ERROR_AUDIO})
#: The plans that would run a child, which a --by-hand-list row turns into a skip.
_TIMING = frozenset({Action.TIME, Action.RETIME, Action.FILL})
#: Why a .lrc someone else timed gets no .ttml when it holds word stamps itself.
OWN_WORDS: Final = "its .lrc has word times already"
#: How often a track is planned while its .lrc is replaced under the plan.
PLAN_TRIES: Final = 3


def plan_track(audio: Path, *, overwrite: bool, word_times: bool = False) -> Planned:
    """*audio*'s action: time it, re-time it, skip it, or refuse its unreadable text.

    With *word_times*, a timed track that has no current ``.ttml`` is filled, whoever
    timed it. Under *overwrite* one this tool timed is re-timed instead.

    The ``.lrc`` is looked at before and after it is read, and planned again when it
    was replaced in between, so the plan's lines and its fingerprint are of one file.
    """
    try:
        for _ in range(PLAN_TRIES):
            seen = lrc_seen(audio)
            planned = _plan_from(audio, seen, overwrite=overwrite, words=word_times)
            if lrc_seen(audio) == seen:
                return replace(planned, lrc_seen=seen)
    except OSError as error:
        detail = _open_error(audio, error, LRC_SUFFIX)
        return Planned(audio, Action.ERROR_TEXT, detail=detail)
    name = audio.with_suffix(LRC_SUFFIX).name
    detail = f"{name} kept changing while it was read"
    return Planned(audio, Action.ERROR_TEXT, detail=detail)


def _plan_from(audio: Path, seen: str, *, overwrite: bool, words: bool) -> Planned:
    """`plan_track`'s action from the sidecars as they are, *seen* its ``.lrc``'s look."""
    try:
        state = plan_sidecars(audio, audio.parent)
    except UNREADABLE as error:
        return Planned(audio, Action.ERROR_TEXT, detail=str(error))
    except OSError as error:
        return Planned(audio, Action.ERROR_TEXT, detail=_open_error(audio, error))
    lyrics = state.lyrics
    if isinstance(lyrics, SyncedLyrics):
        is_file = _lrc_is_a_file(audio)
        ours = state.label is Source.MACHINE_TIMED and is_file
        if words and is_file and not (ours and overwrite):
            return _plan_fill(audio, lyrics, seen, ours=ours)
        return _plan_timed(audio, lyrics, ours=ours, overwrite=overwrite)
    if isinstance(lyrics, PlainLyrics):
        return _plan_untimed(audio, lyrics, renamed=bool(state.renamed))
    return Planned(audio, Action.SKIP_NO_TEXT)


def _open_error(audio: Path, error: OSError, unnamed: str = TXT_SUFFIX) -> str:
    """A sidecar that exists but cannot be opened: its name, then the system's reason.

    album's decode errors name the file themselves; an OSError names it only in
    *filename*, and when it carries none the sidecar meant is the one of suffix
    *unnamed*, the track's .txt unless the caller read another.
    """
    named = Path(str(error.filename)) if error.filename else audio.with_suffix(unnamed)
    return f"{named.name}: {error.strerror}"


def _lrc_is_a_file(audio: Path) -> bool:
    """True when *audio*'s .lrc name holds a file itself, not a link to one.

    album reads a link through to a file inside the folder, labeled or not, but a re-time
    writes over the name it reads, so a link would be replaced: it is left alone.
    """
    return sidecar_entry(audio.with_suffix(LRC_SUFFIX)) is Slot.FILE


def _plan_timed(
    audio: Path, lyrics: SyncedLyrics, *, ours: bool, overwrite: bool
) -> Planned:
    """A timed .lrc: re-timed from its own lines when it is *ours* and asked; else skipped.

    *ours* is album's own reading of the label, so the two tools never disagree on it.
    album removes the .txt once a timed .lrc is embedded, so a re-time takes its words
    from the .lrc. An empty stamped line there is a blank line between verses: it is kept.
    """
    if overwrite and ours:
        lines = text_lines(lyrics.plain_text())
        if not tokenize(lines).ids:
            return Planned(audio, Action.SKIP_NO_TEXT)
        return Planned(audio, Action.RETIME, lines=lines)
    return Planned(audio, Action.SKIP_TIMED)


def _plan_fill(audio: Path, lyrics: SyncedLyrics, seen: str, *, ours: bool) -> Planned:
    """A timed ``.lrc``: its words added, unless its ``.ttml`` is current.

    A person's ``.ttml`` is left alone, and the row says so. A ``.lrc`` that is not
    *ours* and holds word times itself gets none, and the row says that. Each of the
    ``.lrc``'s lines is planned with its stamp, and with *seen*, the file's fingerprint,
    so a change to it while the track is aligned shows.
    """
    ttml, lrc = audio.with_suffix(TTML_SUFFIX).name, audio.with_suffix(LRC_SUFFIX)
    try:
        held = word_file(audio)
        own_words = not ours and WORD_STAMP.search(read_sidecar_text(lrc)) is not None
    except UNREADABLE as error:
        return Planned(audio, Action.ERROR_TEXT, detail=str(error))
    except OSError as error:
        # Only the .lrc's reads raise here: a .ttml that cannot be read is a person's.
        detail = _open_error(audio, error, LRC_SUFFIX)
        return Planned(audio, Action.ERROR_TEXT, detail=detail)
    if held is WordFile.THEIRS:
        detail = f"{ttml} is not this tool's: left alone"
        return Planned(audio, Action.SKIP_TIMED, detail=detail)
    if own_words:
        return Planned(audio, Action.SKIP_TIMED, detail=OWN_WORDS)
    if held is WordFile.CURRENT:
        return Planned(audio, Action.SKIP_TIMED)
    lines = tuple(line.text.strip() for line in lyrics.lines)
    if not tokenize(lines).ids:
        return Planned(audio, Action.SKIP_TIMED)
    timed = TimedLrc(tuple(line.ms for line in lyrics.lines), seen, ours=ours)
    return Planned(audio, Action.FILL, lines=lines, timed=timed)


def _plan_untimed(audio: Path, lyrics: PlainLyrics, *, renamed: bool) -> Planned:
    """Untimed text: timed from a .txt; an untimed .lrc is left for album to rename.

    A link at the .lrc name is refused rather than written over.
    """
    if renamed:
        return Planned(audio, Action.SKIP_UNTIMED_LRC)
    lines = text_lines(lyrics.text)
    if not tokenize(lines).ids:
        return Planned(audio, Action.SKIP_NO_TEXT)
    lrc = audio.with_suffix(LRC_SUFFIX)
    if sidecar_entry(lrc) is Slot.LINK:
        # The atomic write would replace the link itself, as a re-time would.
        detail = f"{lrc.name} is a link: never replaced"
        return Planned(audio, Action.ERROR_TEXT, detail=detail)
    return Planned(audio, Action.TIME, lines=lines)


def claim_lrcs(plans: Sequence[Planned]) -> list[Planned]:
    """Keep the first plan for each .lrc; every later track sharing it is refused.

    01 A.mp3 and 01 A.flac read and write one 01 A.lrc, so only the first in sorted
    order may. File names are compared case-folded: in a folder that ignores case, A.mp3
    and a.flac share a .lrc too, and refusing such a pair where case does matter costs a
    row, never a file. Folders are compared exactly, so two folders whose names differ
    only by case, distinct on a disk that keeps case, never refuse each other's tracks.
    A name the walk found that is no track to time (`UNCLAIMED`) claims nothing.
    """
    claimed: set[tuple[str, str]] = set()
    kept: list[Planned] = []
    for planned in plans:
        if planned.action in UNCLAIMED:
            kept.append(planned)
            continue
        lrc = planned.audio.with_suffix(LRC_SUFFIX)
        key = (str(lrc.parent), lrc.name.casefold())
        if key in claimed:
            detail = f"another track already claims {lrc.name}"
            kept.append(
                Planned(
                    planned.audio, Action.ERROR_TEXT, detail=detail, names_track=False
                )
            )
            continue
        claimed.add(key)
        kept.append(planned)
    return kept


def listed_by_hand(
    planned: Planned,
    listed: Mapping[str, Action],
    heard: Mapping[str, HeardRecord] = MappingProxyType({}),
    unfilled: Collection[str] = (),
) -> Planned:
    """*planned*, or its listed skip when it would time a track the list skips.

    Only a plan that would run a child is turned: a listed track timed since, by hand
    or by another tool, keeps its own skip, and so does an error. *listed*
    maps each path, exactly as the walk names it, to its skip: one listed for timing
    by hand, or one listed as not sung. --overwrite does not override it: removing
    the track's row is how it is timed again.

    A plan that would time a track whose transcript is kept (*heard*, by the same
    paths) carries that transcript, so its text is judged against it and the track is
    never heard twice; only a ``not sung`` row whose record's fingerprint is the
    current text's still skips it. With no kept record (an older list, or no
    --heard-dir) a row skips its track as ever.

    A track in *unfilled*, listed as ``no word times``, is skipped only when its words
    alone are wanted: the row never stops a timing. A ``low confidence`` row asks a
    person to time the lines, so it never stops the words of a ``.lrc`` that someone
    else has timed since.
    """
    path = str(planned.audio)
    if planned.action is Action.FILL and path in unfilled:
        return Planned(planned.audio, Action.SKIP_NO_WORDS)
    skip = listed.get(path)
    if skip is Action.SKIP_BY_HAND and planned.timed and not planned.timed.ours:
        skip = None
    if planned.action not in _TIMING:
        return planned
    record = heard.get(path)
    if skip is not None and (
        skip is not Action.SKIP_NOT_SUNG
        or record is None
        or record.fingerprint == text_fingerprint(planned.lines)
    ):
        return Planned(planned.audio, skip)
    if record is None:
        return planned
    return replace(planned, transcript=record.transcript)
