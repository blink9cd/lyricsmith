"""Pure-Python builders for minimal FLAC, OGG, OPUS, and M4A test fixtures.

No external encoder or committed binary is needed: each function builds the smallest
container mutagen 1.48.1 loads, reads duration from, and saves tags into in place.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import cast

from mutagen.flac import FLAC
from mutagen.mp4 import MP4, MP4Tags
from mutagen.ogg import OggPage
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

#: Default sample rate used by the minimal FLAC, OGG Vorbis, and M4A builders.
_RATE = 44100
#: Opus granule positions always count at 48 kHz per RFC 7845.
_OPUS_RATE = 48000


def _flac_bytes(seconds: float) -> bytes:
    """Minimal FLAC stream holding one STREAMINFO block of *seconds* duration."""
    samples = int(seconds * _RATE)
    packed = (_RATE << 44) | (15 << 36) | samples
    info = (
        struct.pack(">HH", 4096, 4096)
        + bytes(6)
        + struct.pack(">Q", packed)
        + bytes(16)
    )
    return b"fLaC" + bytes((0x80, 0, 0, 34)) + info


def _ogg_page(
    packet: bytes,
    sequence: int,
    *,
    first: bool = False,
    last: bool = False,
    granule: int = 0,
) -> bytes:
    """Serialize one Ogg page carrying *packet*."""
    page = OggPage()
    page.serial = 1
    page.sequence = sequence
    page.first = first
    page.last = last
    page.position = granule
    page.packets = [packet]
    return bytes(page.write())


def _ogg_bytes(seconds: float) -> bytes:
    """Minimal Ogg Vorbis stream of *seconds* duration."""
    ident = b"\x01vorbis" + struct.pack("<IBIiiiBB", 0, 1, _RATE, 0, 0, 0, 0x88, 1)
    comment = b"\x03vorbis" + struct.pack("<II", 0, 0) + b"\x01"
    setup = b"\x05vorbis\x00"
    return (
        _ogg_page(ident, 0, first=True)
        + _ogg_page(comment, 1)
        + _ogg_page(setup, 2, last=True, granule=int(seconds * _RATE))
    )


def _opus_bytes(seconds: float) -> bytes:
    """Minimal Ogg Opus stream of *seconds* duration."""
    head = b"OpusHead" + struct.pack("<BBHIhB", 1, 1, 0, _OPUS_RATE, 0, 0)
    tags = b"OpusTags" + struct.pack("<II", 0, 0)
    return (
        _ogg_page(head, 0, first=True)
        + _ogg_page(tags, 1)
        + _ogg_page(b"\xf8\xff\xfe", 2, last=True, granule=int(seconds * _OPUS_RATE))
    )


def _box(kind: bytes, body: bytes) -> bytes:
    """One ISO BMFF box: 32-bit length, 4-byte *kind*, *body*."""
    return struct.pack(">I", 8 + len(body)) + kind + body


def _m4a_bytes(seconds: float) -> bytes:
    """Minimal M4A container of *seconds* duration with an empty sound sample table."""
    ticks = int(seconds * _RATE)
    ftyp = _box(b"ftyp", b"M4A " + struct.pack(">I", 0) + b"M4A isom")
    mvhd = _box(b"mvhd", struct.pack(">IIIII", 0, 0, 0, _RATE, ticks) + bytes(80))
    mdhd = _box(b"mdhd", struct.pack(">IIIIII", 0, 0, 0, _RATE, ticks, 0))
    hdlr = _box(b"hdlr", bytes(8) + b"soun" + bytes(13))
    stsd = _box(b"stsd", struct.pack(">II", 0, 0))
    stbl = _box(b"stbl", stsd)
    moov = _box(
        b"moov",
        mvhd + _box(b"trak", _box(b"mdia", mdhd + hdlr + _box(b"minf", stbl))),
    )
    return ftyp + moov


_BUILDERS = {
    ".flac": _flac_bytes,
    ".ogg": _ogg_bytes,
    ".opus": _opus_bytes,
    ".m4a": _m4a_bytes,
}
_VORBIS_CLASSES: dict[str, type[FLAC | OggVorbis | OggOpus]] = {
    ".flac": FLAC,
    ".ogg": OggVorbis,
    ".opus": OggOpus,
}


def build_alt_track(
    path: Path,
    *,
    seconds: float = 10.0,
    artist: str | None = "Invented Artist",
    title: str | None = "Invented Title",
    album: str | None = None,
    genres: tuple[str, ...] = (),
    tracknumber: str | None = None,
    trkn: tuple[int, int] | None = None,
    lyrics: str | None = None,
    unsynced: str | None = None,
) -> Path:
    """Write a minimal FLAC, OGG, OPUS, or M4A file at *path* with optional tags."""
    suffix = path.suffix.lower()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_BUILDERS[suffix](seconds))
    has_tags = any((artist, title, album, genres, tracknumber, trkn, lyrics, unsynced))
    if not has_tags:
        return path
    if suffix == ".m4a":
        with open(path, "r+b") as stream:
            mp4 = MP4(stream)
            if mp4.tags is None:
                mp4.add_tags()
            tags = cast(MP4Tags, mp4.tags)
            for key, val in (
                ("\xa9ART", artist),
                ("\xa9nam", title),
                ("\xa9alb", album),
            ):
                if val is not None:
                    tags[key] = [val]
            if genres:
                tags["\xa9gen"] = list(genres)
            if trkn is not None:
                tags["trkn"] = [trkn]
            if lyrics is not None:
                tags["\xa9lyr"] = [lyrics]
            elif unsynced is not None:
                tags["\xa9lyr"] = [unsynced]
            stream.seek(0)
            mp4.save(stream)
        return path
    cls = _VORBIS_CLASSES[suffix]
    with open(path, "r+b") as stream:
        audio = cls(stream)
        if audio.tags is None:
            audio.add_tags()
        assert audio.tags is not None
        for key, val in (
            ("artist", artist),
            ("title", title),
            ("album", album),
            ("tracknumber", tracknumber),
            ("LYRICS", lyrics),
            ("UNSYNCEDLYRICS", unsynced),
        ):
            if val is not None:
                audio.tags[key] = [val]
        if genres:
            audio.tags["genre"] = list(genres)
        stream.seek(0)
        audio.save(stream)
    return path
