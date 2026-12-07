"""Builders for tracks whose ID3 tag holds a zlib-compressed frame, which mutagen never writes.

`compressed_frame` and `plain_frame` build one frame's bytes at ID3v2.3 or v2.4, and
`build_hand_tagged_mp3` puts them under a hand-built tag before a silent MP3;
`unsized_v24_frame` is a v2.4 one written as an early mutagen did, and
`truncated_tag_mp3` a tag declaring more than the file holds. `bomb_body`
is a frame body of zeros, which deflates about a thousandfold, so a tiny file declares a
frame far past any cap; `uslt_body` an invented lyrics frame's body; `title_frame` the
title every built track carries, so a test can tell the tag still read. `malformed_stream`
is no zlib stream at all.

Not discovered as a suite (no ``test_`` prefix).
"""

from __future__ import annotations

import zlib
from pathlib import Path

import fixtures
import tag_builders as tb

#: The v2.3 frame flag that marks a frame compressed.
_V23_COMPRESS = 0x0080
#: The v2.4 frame flags for one: compression, and the data-length indicator the v2.4
#: specification requires beside it.
_V24_COMPRESS = 0x0008 | 0x0001
#: Bytes in a frame header's flags, and in the inflated size a compressed frame leads with.
_FLAG_BYTES = 2
_SIZE_BYTES = 4
#: The minor versions a hand-built tag may be.
V23, V24 = 3, 4
#: The title every built track carries beside its compressed frame.
TITLE = "Invented Title"
#: The identifier a bomb's PRIV body opens with, so the frame parses once inflated.
_PRIV_ID = b"invented-id\x00"
#: What a truncated tag's header declares, far past the few bytes that follow it.
_TRUNCATED_DECLARED = 5000


def _size(minor: int, value: int) -> bytes:
    """*value* as a frame's size field: synchsafe in v2.4, a plain integer in v2.3."""
    return tb._synchsafe(value) if minor == V24 else value.to_bytes(_SIZE_BYTES, "big")


def _frame(minor: int, frame_id: bytes, flags: int, payload: bytes) -> bytes:
    """One frame: its id, its size in *minor*'s form, its *flags*, then *payload*."""
    return (
        frame_id
        + _size(minor, len(payload))
        + flags.to_bytes(_FLAG_BYTES, "big")
        + payload
    )


def plain_frame(minor: int, frame_id: bytes, body: bytes) -> bytes:
    """An uncompressed frame holding *body*."""
    return _frame(minor, frame_id, 0, body)


def compressed_frame(
    minor: int, frame_id: bytes, body: bytes, *, stream: bytes | None = None
) -> bytes:
    """A compressed frame whose inflated *body* is stored deflated, or as *stream* given.

    Both versions lead the stream with the body's inflated size, four bytes: plain in
    v2.3, synchsafe in v2.4 (its data-length indicator).
    """
    flags = _V24_COMPRESS if minor == V24 else _V23_COMPRESS
    deflated = (
        zlib.compress(body, zlib.Z_BEST_COMPRESSION) if stream is None else stream
    )
    return _frame(minor, frame_id, flags, _size(minor, len(body)) + deflated)


def unsized_v24_frame(frame_id: bytes, body: bytes) -> bytes:
    """A v2.4 compressed frame whose stream starts at once, with no data-length bytes.

    An early mutagen wrote frames so; today's strips four bytes as the data length,
    finds no stream, then inflates the frame again with them put back.
    """
    deflated = zlib.compress(body, zlib.Z_BEST_COMPRESSION)
    return _frame(V24, frame_id, _V24_COMPRESS, deflated)


def title_frame(minor: int) -> bytes:
    """A plain Latin-1 title frame holding `TITLE`."""
    return plain_frame(minor, b"TIT2", bytes([tb.LATIN1]) + TITLE.encode("latin-1"))


def bomb_body(inflated: int) -> bytes:
    """A PRIV frame body of *inflated* bytes, nearly all zeros."""
    return _PRIV_ID + bytes(inflated - len(_PRIV_ID))


def uslt_body(lyrics: str) -> bytes:
    """A Latin-1 English USLT frame body with an empty description, holding *lyrics*."""
    return bytes([tb.LATIN1]) + b"eng" + b"\x00" + lyrics.encode("latin-1")


def malformed_stream() -> bytes:
    """Bytes no zlib stream starts with: zlib rejects its header at once."""
    return b"\xff" * 16


def build_hand_tagged_mp3(path: Path, minor: int, *frames: bytes) -> Path:
    """A silent MP3 under a hand-built ID3v2.*minor* tag holding *frames*, in order."""
    fixtures.build_silent_mp3(path, tb.SECONDS, id3_version=None)
    body = b"".join(frames)
    header = b"ID3" + bytes([minor, 0, 0]) + tb._synchsafe(len(body))
    path.write_bytes(header + body + path.read_bytes())
    return path


def truncated_tag_mp3(path: Path) -> Path:
    """A file whose v2.4 tag declares far more bytes than follow: a malformed tag."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"ID3\x04\x00\x00" + tb._synchsafe(_TRUNCATED_DECLARED) + b"TIT2")
    return path
