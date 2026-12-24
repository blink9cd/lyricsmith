"""Whether a timed track gets its ``.ttml``, and how its row says so.

Two ways in. A track timed now has its ``.lrc`` in place already, so `with_words` only
adds to its result: nothing here can cost it the ``.lrc``. A track timed before, with no
``.ttml``, is aligned again for its words alone (`filled`). When this tool timed it, the new
line starts must first agree with the ``.lrc``'s stamps: a stamp corrected by hand, or a
newer model, would leave the two files telling a player different times. When someone else
did, the words were aligned to follow its stamps, and the caller has judged how well they
fit (`NO_FIT`), so neither that check nor the confidence floor applies.

A reason that would hold on the next run too goes in the result's ``no_words``, which the
``--by-hand-list`` keeps so the track is not aligned again for nothing. A person's own
``.ttml``, and a ``.lrc`` changed under the run, are said but not listed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

import sy_located  # noqa: F401 - puts the other tools and libraries on sys.path
from lyrics_files import read_regular, replace_atomically
from lyricsmith_word_times import (
    MAX_TTML_BYTES,
    TTML_SUFFIX,
    WordFile,
    lrc_digest,
    sealed,
    word_file,
)
from sy_lines import Span
from sy_ttml import document
from sy_types import LRC_SUFFIX, Label, Outcome, TimedLrc, TrackResult
from sy_words import MS_PER_SECOND, WORD_CONFIDENCE_FLOOR, word_times

#: How far a line's new start may be from the ``.lrc``'s stamp, in milliseconds.
FILL_TOLERANCE_MS: Final = 100
THEIRS: Final = "its .ttml is not this tool's: left alone"
CHANGED: Final = "its .lrc was changed or removed during the run"
MOVED: Final = "its lines time differently now: re-time it with --overwrite"
#: A .lrc someone else timed, whose words were held back (`sy_held.LOST_MAX`).
NO_FIT: Final = "its line times do not fit the singing"
TOO_LARGE: Final = "its .ttml would be over 1 MiB"
#: What became of a ``.ttml`` that was never put in place.
_NOT_WRITTEN: Final = "was not written"
#: The reasons that may not hold on the next run, so no list row is kept for them.
_UNLISTED: Final = frozenset({THEIRS, CHANGED})


@dataclass(frozen=True)
class Alignment:
    """A track's lines, the child's spans for them, and what was measured of them."""

    lines: tuple[str, ...]
    spans: tuple[Span, ...]
    frame_seconds: float
    confidence: float


class _PlaceError(OSError):
    """A ``.ttml``'s write failed; its text says what is under the name now, and why."""


def _place(ttml: Path, data: bytes) -> None:
    """Write *data* to *ttml*, or raise a `_PlaceError`.

    The folder is synced after the replace, and that can fail with the file in place, so
    what is there is read back rather than guessed.
    """
    try:
        replace_atomically(ttml, data)
    except OSError as error:
        raise _PlaceError(f"{_fate(ttml, data)}: {error}") from error


def _fate(ttml: Path, data: bytes) -> str:
    """What became of *data* once its write to *ttml* failed."""
    try:
        held = read_regular(ttml, len(data) + 1, follow=False)
    except FileNotFoundError:
        return _NOT_WRITTEN
    except OSError:
        return "may be in place, but its write failed"
    return "is in place, though its write failed" if held == data else _NOT_WRITTEN


def _said(error: OSError) -> str:
    """What a row says after ``its .ttml``: an error before the write wrote nothing."""
    return str(error) if isinstance(error, _PlaceError) else f"{_NOT_WRITTEN}: {error}"


def _write(
    audio: Path, aligned: Alignment, label: Label, lrc: str, *, ours: bool = True
) -> str | None:
    """Write *audio*'s ``.ttml`` for the ``.lrc`` of fingerprint *lrc*; why not, or None.

    The confidence floor is for a ``.lrc`` that is *ours*, timed by this tool.
    Raise an `OSError` when it cannot be written.
    """
    if word_file(audio) is WordFile.THEIRS:
        return THEIRS
    if ours and aligned.confidence < WORD_CONFIDENCE_FLOOR:
        floor = f"{WORD_CONFIDENCE_FLOOR:.2f}"
        return f"median line confidence {aligned.confidence:.2f}, under {floor}"
    sung = word_times(aligned.lines, aligned.spans, aligned.frame_seconds)
    data = sealed(label.tool, lrc, document(audio.stem, sung))
    if len(data) > MAX_TTML_BYTES:
        return TOO_LARGE
    if word_file(audio) is WordFile.THEIRS:  # saved while the document was built
        return THEIRS
    _place(audio.with_suffix(TTML_SUFFIX), data)
    return None


def _without(result: TrackResult, why: str) -> TrackResult:
    """*result* saying it has no word times and *why*, listed when that will last."""
    return replace(
        result,
        detail=(*result.detail, f"no word times: {why}"),
        no_words=None if why in _UNLISTED else why,
    )


def with_words(
    result: TrackResult, aligned: Alignment, label: Label, lrc: str
) -> TrackResult:
    """*result*, of a track whose ``.lrc`` just landed, with its ``.ttml`` written too.

    *lrc* is that ``.lrc``'s fingerprint. A failed write is the row's error, and the
    ``.lrc`` stays.
    """
    try:
        why = _write(result.audio, aligned, label, lrc)
    except OSError as error:
        said = f"its .lrc was written, its .ttml {_said(error)}"
        detail = (*result.detail, said)
        return replace(
            result, outcome=Outcome.ERROR_WRITE, detail=detail, lrc_landed=True
        )
    return result if why is None else _without(result, why)


def _not_as_planned(audio: Path, timed: TimedLrc) -> TrackResult | None:
    """How a fill ends when *audio*'s ``.lrc`` is no longer *timed*; None when it is.

    One changed or removed by hand is said and not listed: its text was never tried.
    One that is there and cannot be read may not have changed, so that is an error.
    """
    lrc = audio.with_suffix(LRC_SUFFIX)
    try:
        if lrc_digest(lrc) == timed.sha256:
            return None
    except OSError as error:
        detail = f"{lrc.name}: {error.strerror or error}"
        return TrackResult(audio, Outcome.ERROR_TEXT, (detail,))
    return _without(TrackResult(audio, Outcome.NO_WORDS), CHANGED)


def unfilled(audio: Path, timed: TimedLrc, why: str) -> TrackResult:
    """The result of a track aligned for its words alone that got none.

    *why* is of the ``.lrc`` as planned (*timed*), so when that no longer holds the row
    says so instead (`_not_as_planned`). A person's ``.ttml`` is theirs either way.
    """
    ended = None if why == THEIRS else _not_as_planned(audio, timed)
    return ended or _without(TrackResult(audio, Outcome.NO_WORDS), why)


def _moved(starts: Sequence[float], stamps: Sequence[int]) -> bool:
    """True when any new start is over the tolerance from its line's stamp."""
    return any(
        abs(round(start * MS_PER_SECOND) - stamp) > FILL_TOLERANCE_MS
        for start, stamp in zip(starts, stamps, strict=True)
    )


def filled(
    audio: Path,
    timed: TimedLrc,
    aligned: Alignment,
    starts: Sequence[float],
    label: Label,
) -> TrackResult:
    """The result of a track timed before, aligned again for its words alone.

    *timed* is its ``.lrc`` as planned, and *starts* each line's new start in seconds,
    which must agree with the stamps of one this tool timed.
    """
    if timed.ours and _moved(starts, timed.stamps_ms):
        return unfilled(audio, timed, MOVED)
    ended = _not_as_planned(audio, timed)
    if ended is not None:
        return ended
    try:
        why = _write(audio, aligned, label, timed.sha256, ours=timed.ours)
    except OSError as error:
        return TrackResult(audio, Outcome.ERROR_WRITE, (f"its .ttml {_said(error)}",))
    if why is None:
        return TrackResult(audio, Outcome.WORDS_ADDED)
    return unfilled(audio, timed, why)
