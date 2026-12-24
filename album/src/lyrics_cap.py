"""The lyrics size cap, and the refusal of a track's own frame past it.

`MAX_LYRICS_CHARS` bounds every lyrics text a run takes: a provider's answer, a sidecar
and, here, a lyrics frame the track already holds. A frame over it is no lyrics to use:
`refuse_oversized_frames` raises `FrameTooLargeError` naming its kind, as reading a
sidecar over the cap raises, so a run records the track's error and takes nothing from
it, and no sidecar is written from it. The frame is still read and backed up verbatim,
so a strip or an undo handles it as any other. A refetch judges such a frame junk
instead (`lyrics_refetch`), by `oversized_reason`, and ``sweep``'s survey counts the
track by what it holds beside the frame (`within_cap`).

An LRC text's lines are counted as a SYLT's entries are, once for each of their stamps
(`lyrics_lrc.parse_lrc`), so one read from a FLAC, M4A, OGG, or OPUS tag past the cap is
held as the text it is (`is_lrc_tag`), never as its lines, and is over the cap here by
the same count.

Below `lyrics_model`, which calls it from its one frame conversion, so it imports nothing
of the tool's at run time but the error and the LRC reader. Pure: no I/O, no printing.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from lyrics_errors import FrameTooLargeError
from lyrics_lrc import EACH_STAMP_COUNTED, expanded_chars
from lyrics_lrc import MAX_LYRICS_CHARS as MAX_LYRICS_CHARS

if TYPE_CHECKING:
    from lyrics_model import FrameRecord

#: The tags of the formats other than MP3 whose text is read as LRC, as a frame's
#: description names them.
VORBIS_LRC_TAG = "LYRICS"
MP4_LRC_TAG = "\xa9lyr"


def is_lrc_tag(frame: FrameRecord) -> bool:
    """Whether *frame* is a tag other than an ID3 one whose text is read as LRC.

    Only such a tag has no language: an ID3 lyrics frame always stores one.
    """
    return not frame.lang and frame.desc in (VORBIS_LRC_TAG, MP4_LRC_TAG)


def frame_chars(frame: FrameRecord) -> int:
    """The characters *frame*'s lyrics take: a USLT's text, or each SYLT entry's line.

    A SYLT entry counts its text and the line break it becomes, so a frame of many
    empty entries is not counted as nothing. A tag's text read as LRC (`is_lrc_tag`)
    counts as its lines when they are more, each with its line break once a stamp.
    """
    payload = frame.payload
    if isinstance(payload, str):
        repeated = expanded_chars(payload) if is_lrc_tag(frame) else 0
        return max(len(payload), repeated)
    return sum(len(entry.text) + 1 for entry in payload)


def oversized_reason(frames: Iterable[FrameRecord]) -> str | None:
    """Why the first of *frames* over `MAX_LYRICS_CHARS` is refused; None when none is."""
    for frame in frames:
        if frame_chars(frame) > MAX_LYRICS_CHARS:
            reason = (
                f"a {frame.kind} frame is too large: over {MAX_LYRICS_CHARS} characters"
            )
            text = frame.payload
            repeats = isinstance(text, str) and len(text) <= MAX_LYRICS_CHARS
            return f"{reason} {EACH_STAMP_COUNTED}" if repeats else reason
    return None


def within_cap(frames: Iterable[FrameRecord]) -> tuple[FrameRecord, ...]:
    """Those of *frames* at or under `MAX_LYRICS_CHARS`, in their stored order."""
    return tuple(frame for frame in frames if frame_chars(frame) <= MAX_LYRICS_CHARS)


def refuse_oversized_frames(frames: Iterable[FrameRecord]) -> None:
    """Raise `FrameTooLargeError` when any of *frames* is over `MAX_LYRICS_CHARS`."""
    reason = oversized_reason(frames)
    if reason is not None:
        raise FrameTooLargeError(reason)
