"""A capped inflate for mutagen's compressed ID3 frames, installed once for every reader.

mutagen 1.48.1 inflates a zlib-compressed ID3 frame (v2.3, or v2.4 with the compression
flag set) whole, with `zlib.decompress` and no output bound, so a tag of a few kilobytes
can declare one or many frames inflating to hundreds of MiB, and a hostile file in the
library could exhaust memory when its tags are read. `install` puts `BOUNDED_ZLIB` in
place of the `zlib` name mutagen's ID3 frame module inflates with, and wraps mutagen's
`read_frames` in `tag_budget` so one tag's cumulative compressed-frame inflation is
capped as well as each individual frame. `decompress` counts what a frame inflates to, a
chunk at a time and dropped, and refuses one past the remaining budget with
`InflateOverCapError` before holding it; under the cap, `zlib.decompress` itself inflates
the frame for keeps.

The refusal is an `OSError`, which mutagen's loaders turn into their own error for a
file they cannot read (`mutagen.id3.error`, a `MutagenError`), the one a truncated tag
raises: so every reader takes a frame or tag past the cap as it takes a malformed tag, as
a failed read, and nothing is written over a tag that was not read whole. A stream that
is not zlib still raises `zlib.error`, so mutagen's own fallbacks for a malformed frame
run as before: it drops the frame, or, for an early v2.4 frame written without its
data-length bytes, inflates it again with them put back.

`lyrics_files` calls `install` when it is imported: every module that reads a track
through mutagen opens it with `lyrics_files.open_regular`, album's `lyrics_tags`
(which the sweep reads through too) and sync's `sy_engine` among them.

Entry point assumptions: imported only, with `src/` on `sys.path`; importing it changes
nothing until `install` is called.
"""

from __future__ import annotations

import contextlib
import errno
import zlib
from collections.abc import Iterator
from contextvars import ContextVar
from typing import Any, Final

from mutagen.id3 import _frames as id3_frames
from mutagen.id3 import _tags as id3_tags

#: How much inflated output is counted at a time before a frame is inflated for keeps:
#: the most a refused frame ever holds.
INFLATE_CHUNK_BYTES: Final = 64 * 1024
#: The largest picture a frame is expected to hold. Real cover art runs to a few MiB
#: and rarely past 20, leaving comfortable headroom. lyricsmith keeps no picture, but it
#: reads and saves the whole tag, so a picture frame (APIC, compressed like any other)
#: must still read.
MAX_PICTURE_BYTES: Final = 32 * 1024 * 1024
#: A picture frame's MIME type and description travel with its image, so this much is
#: allowed past the picture cap.
PICTURE_FRAME_SLACK: Final = 64 * 1024
#: The most bytes one compressed ID3 frame may inflate to. The largest frame a real tag
#: holds is a picture, so this is the picture cap plus a picture frame's slack. Read at
#: each inflate, so a test can lower it.
MAX_FRAME_INFLATE_BYTES: Final = MAX_PICTURE_BYTES + PICTURE_FRAME_SLACK


class InflateOverCapError(OSError):
    """A compressed ID3 frame inflates past `MAX_FRAME_INFLATE_BYTES`."""


# fuzz-target
def count_inflated(data: bytes, limit: int) -> int:
    """How many bytes the zlib stream *data* inflates to, counted up to a chunk past *limit*.

    The output is counted `INFLATE_CHUNK_BYTES` at a time and dropped. Counting goes on
    while input is left, or while the last step filled its chunk (zlib may still hold
    output once the input is all taken), so a whole stream's count is exactly what
    `zlib.decompress` returns. A stream that is not zlib raises `zlib.error`; one cut
    short counts what it holds, since only `zlib.decompress` checks for the end.
    """
    inflater = zlib.decompressobj()
    step = inflater.decompress(data, INFLATE_CHUNK_BYTES)
    total = len(step)
    while total <= limit and (
        inflater.unconsumed_tail or len(step) == INFLATE_CHUNK_BYTES
    ):
        step = inflater.decompress(inflater.unconsumed_tail, INFLATE_CHUNK_BYTES)
        total += len(step)
    return total


def inflate_bounded(data: bytes, limit: int) -> bytes:
    """The zlib stream *data* inflated; `InflateOverCapError` past *limit* bytes.

    Counted first (`count_inflated`), so a stream past *limit* is refused holding no
    more than a chunk of it, then inflated by `zlib.decompress` itself, so a stream
    that is malformed or not whole raises `zlib.error` as it always has.
    """
    if count_inflated(data, limit) > limit:
        raise InflateOverCapError(errno.EFBIG, "a compressed ID3 frame past the cap")
    return zlib.decompress(data)


#: Remaining compressed-frame inflate budget for the active tag load, or None outside one.
_TAG_REMAINING: ContextVar[list[int] | None] = ContextVar(
    "lyrics_inflate_tag_remaining", default=None
)
#: mutagen's original `read_frames`, captured once so repeated `install` calls never nest.
_REAL_READ_FRAMES: Final[Any] = id3_tags.read_frames


@contextlib.contextmanager
def tag_budget(limit: int | None = None) -> Iterator[None]:
    """Bound cumulative compressed-frame inflation across one tag load.

    Defaults to `MAX_FRAME_INFLATE_BYTES`, read when the budget opens, so lowering that
    constant in a test lowers both per-frame and per-tag caps together.
    """
    cap = MAX_FRAME_INFLATE_BYTES if limit is None else limit
    token = _TAG_REMAINING.set([cap])
    try:
        yield
    finally:
        _TAG_REMAINING.reset(token)


class BoundedZlib:
    """A `zlib` for mutagen's ID3 frame module, whose `decompress` inflates within the cap.

    Every other name is zlib's own, `error` among them, which mutagen catches.
    """

    def decompress(self, data: bytes) -> bytes:
        """*data* inflated within `MAX_FRAME_INFLATE_BYTES` and any active tag budget."""
        budget = _TAG_REMAINING.get()
        limit = (
            MAX_FRAME_INFLATE_BYTES
            if budget is None
            else min(MAX_FRAME_INFLATE_BYTES, budget[0])
        )
        inflated = inflate_bounded(data, limit)
        if budget is not None:
            budget[0] -= len(inflated)
        return inflated

    def __getattr__(self, name: str) -> Any:
        """The attribute *name* of zlib itself, unchanged."""
        return getattr(zlib, name)


#: The shim `install` puts in mutagen's ID3 frame module.
BOUNDED_ZLIB: Final = BoundedZlib()


def _bounded_read_frames(header: Any, data: bytes, known_frames: Any) -> Any:
    """Run mutagen's `read_frames` under a fresh per-tag inflate budget."""
    with tag_budget():
        return _REAL_READ_FRAMES(header, data, known_frames)


def install() -> None:
    """Make mutagen's ID3 reader inflate within per-frame and per-tag caps; again is a no-op."""
    # setattr, because the module attributes are typed as a module/function and shims stand in.
    setattr(id3_frames, "zlib", BOUNDED_ZLIB)
    setattr(id3_tags, "read_frames", _bounded_read_frames)
