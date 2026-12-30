r"""Read, write, strip, and restore tags for FLAC, OGG, OPUS, and M4A tracks.

Sibling to `lyrics_tags` for the four non-MP3 formats `album` supports:

- **Vorbis comments** (`.flac`, `.ogg`, `.opus`): `LYRICS` carries synced LRC text (or
  plain text when it holds no timestamp), and `UNSYNCEDLYRICS` carries plain text.
  Writing synced lyrics populates both `LYRICS` and `UNSYNCEDLYRICS`; writing plain
  lyrics sets `UNSYNCEDLYRICS` and removes `LYRICS` so no stale timing remains.
- **MP4 atoms** (`.m4a`): ``\xa9lyr`` carries either synced LRC text or plain text.

Neither container carries an ID3 header, so `TrackTags.id3_version` is always ``None``.
Every read and save opens the file through `lyrics_files.open_regular` so a FIFO or
device swapped in raises `NotRegularFileError` at once, seeks back to byte 0 before
saving in place, and reads back the saved lyrics tags to confirm they match.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Final, cast

from mutagen import MutagenError
from mutagen.flac import FLAC
from mutagen.mp4 import MP4, MP4Tags
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from lyrics_cap import MAX_LYRICS_CHARS, MP4_LRC_TAG, VORBIS_LRC_TAG
from lyrics_files import NotRegularFileError, open_regular
from lyrics_frames import UnencodableLyricsError
from lyrics_model import (
    SYLT_MILLISECONDS,
    ExpandedTooLargeError,
    FrameKind,
    FrameRecord,
    Lyrics,
    ReadBackError,
    SyltEntry,
    SyncedLine,
    SyncedLyrics,
    TrackTags,
    format_lrc,
    parse_lrc,
)

#: The Vorbis comment keys read, replaced, and stripped for FLAC, OGG, and OPUS.
_VORBIS_LYRICS: Final = "lyrics"
_VORBIS_UNSYNCED: Final = "unsyncedlyrics"
_VORBIS_KEYS: Final = (_VORBIS_LYRICS, _VORBIS_UNSYNCED)
#: The MP4 atom holding synced or plain lyrics.
_MP4_LYRICS: Final = MP4_LRC_TAG
#: Non-MP3 suffixes routed to this module.
ALT_SUFFIXES: Final = frozenset({".flac", ".m4a", ".ogg", ".opus"})
_VORBIS_LOADERS: Final[Mapping[str, type[FLAC | OggVorbis | OggOpus]]] = {
    ".flac": FLAC,
    ".ogg": OggVorbis,
    ".opus": OggOpus,
}
_UTF8_ENCODING: Final = 3
_SYLT_LYRICS_TYPE: Final = 1
_MP4_SUFFIX: Final = ".m4a"
_NUL: Final = "\x00"

_AudioFile = FLAC | OggVorbis | OggOpus | MP4


def is_alt_track(path: Path) -> bool:
    """Whether *path* names a FLAC, M4A, OGG, or OPUS track by its suffix."""
    return path.suffix.casefold() in ALT_SUFFIXES


def _is_mp4(path: Path) -> bool:
    """Whether *path* is an MP4/M4A track."""
    return path.suffix.casefold() == _MP4_SUFFIX


def _load_from_stream(path: Path, stream: object) -> _AudioFile:
    """Open *stream* with the mutagen class matching *path*'s suffix."""
    suffix = path.suffix.casefold()
    if suffix == _MP4_SUFFIX:
        return MP4(stream)
    return _VORBIS_LOADERS[suffix](stream)


def _load_read(path: Path) -> _AudioFile:
    """Load *path* read-only through `open_regular`."""
    with open_regular(path, "rb") as stream:
        return _load_from_stream(path, stream)


def _first_str(values: Iterable[object] | None) -> str | None:
    """The first non-blank string in *values*, or None when absent or blank."""
    if values is None:
        return None
    for item in values:
        text = str(item)
        if text.strip():
            return text
    return None


def _non_blank_strs(values: Iterable[object] | None) -> tuple[str, ...]:
    """Every non-blank string in *values*, in order."""
    if values is None:
        return ()
    return tuple(str(item) for item in values if str(item).strip())


def _parse_tag(text: str) -> Lyrics | None:
    """*text* as `parse_lrc` reads it; None when its stamps repeat its lines too often.

    The limit is the text's own length when that is over the cap: long text with a
    stamp a line is read as its lines, whose frame is then over the cap by itself.
    """
    try:
        return parse_lrc(text, limit=max(MAX_LYRICS_CHARS, len(text)))
    except ExpandedTooLargeError:
        return None


def lines_frame(lyrics: SyncedLyrics, desc: str) -> FrameRecord:
    """The `FrameRecord` of the tag *desc* read as the lines of *lyrics*."""
    return FrameRecord(
        FrameKind.SYLT,
        "",
        desc,
        _UTF8_ENCODING,
        SYLT_MILLISECONDS,
        _SYLT_LYRICS_TYPE,
        tuple(SyltEntry(line.text, line.ms) for line in lyrics.lines),
    )


def _text_to_frame(text: str, desc: str, *, parse_timed: bool) -> FrameRecord:
    """Convert one raw tag string *text* into a `FrameRecord` tagged with *desc*.

    Text whose stamps repeat its lines past the lyrics cap is held as it is, untimed,
    so a backup, a strip, and an undo keep it word for word without joining its lines.
    `lyrics_cap` still finds the frame over the cap, so nothing takes lyrics from it.
    """
    if parse_timed:
        parsed = _parse_tag(text)
        if isinstance(parsed, SyncedLyrics):
            return lines_frame(parsed, desc)
    return FrameRecord(FrameKind.USLT, "", desc, _UTF8_ENCODING, None, None, text)


def _read_raw(audio: _AudioFile, *, is_mp4: bool) -> dict[str, list[str]]:
    """The raw lyrics tag values currently stored in *audio*, omitting empty keys."""
    if audio.tags is None:
        return {}
    keys = (_MP4_LYRICS,) if is_mp4 else _VORBIS_KEYS
    raw: dict[str, list[str]] = {}
    for key in keys:
        found = audio.tags.get(key)
        if found:
            raw[key] = [str(item) for item in found]
    return raw


def _read_frames(audio: _AudioFile, *, is_mp4: bool) -> tuple[FrameRecord, ...]:
    """Every lyrics entry in *audio* as a `FrameRecord` in stable order."""
    raw = _read_raw(audio, is_mp4=is_mp4)
    if is_mp4:
        return tuple(
            _text_to_frame(text, _MP4_LYRICS, parse_timed=True)
            for text in raw.get(_MP4_LYRICS, ())
        )
    frames: list[FrameRecord] = []
    for text in raw.get(_VORBIS_LYRICS, ()):
        frames.append(_text_to_frame(text, VORBIS_LRC_TAG, parse_timed=True))
    for text in raw.get(_VORBIS_UNSYNCED, ()):
        frames.append(_text_to_frame(text, "UNSYNCEDLYRICS", parse_timed=False))
    return tuple(frames)


def read_tags(path: Path) -> TrackTags:
    """Read *path*'s query tags, genres, duration, and lyrics frames."""
    audio = _load_read(path)
    is_mp4 = _is_mp4(path)
    tags = audio.tags
    if is_mp4:
        mp4_tags = cast(MP4Tags | None, tags)
        artist = _first_str(mp4_tags.get("\xa9ART") if mp4_tags else None)
        title = _first_str(mp4_tags.get("\xa9nam") if mp4_tags else None)
        album = _first_str(mp4_tags.get("\xa9alb") if mp4_tags else None)
        genres = _non_blank_strs(mp4_tags.get("\xa9gen") if mp4_tags else None)
    else:
        artist = _first_str(tags.get("artist") if tags is not None else None)
        title = _first_str(tags.get("title") if tags is not None else None)
        album = _first_str(tags.get("album") if tags is not None else None)
        genres = _non_blank_strs(tags.get("genre") if tags is not None else None)
    info = audio.info
    duration_s = float(info.length) if info is not None else None
    return TrackTags(
        artist=artist,
        title=title,
        album=album,
        genres=genres,
        duration_s=duration_s,
        id3_version=None,
        frames=_read_frames(audio, is_mp4=is_mp4),
    )


def read_track_number(path: Path) -> str | None:
    """*path*'s track number as ``N`` or ``N/M``, or None when absent or blank."""
    audio = _load_read(path)
    if audio.tags is None:
        return None
    if _is_mp4(path):
        values = cast(MP4Tags, audio.tags).get("trkn")
        if not values:
            return None
        number, total = values[0]
        if not number:
            return None
        return f"{number}/{total}" if total else str(number)
    return _first_str(audio.tags.get("tracknumber"))


def check_writable(path: Path) -> None:
    """Raise if *path* cannot be parsed or opened for writing; change nothing."""
    _load_read(path)
    with open_regular(path, "r+b"):
        pass


def _check_text(text: str) -> None:
    """Refuse a NUL or lone surrogate before any file is opened."""
    if _NUL in text:
        raise UnencodableLyricsError(
            "the lyrics hold a NUL character, which would cut the tag short"
        )
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise UnencodableLyricsError(
            "the lyrics hold characters that cannot be encoded as UTF-8"
        ) from error


def _desired_for_lyrics(lyrics: Lyrics, *, is_mp4: bool) -> dict[str, list[str]]:
    """The raw lyrics tag map `write_lyrics` should store for *lyrics*."""
    plain = lyrics.plain_text()
    _check_text(plain)
    if isinstance(lyrics, SyncedLyrics):
        lrc = format_lrc(lyrics.lines)
        _check_text(lrc)
        if is_mp4:
            return {_MP4_LYRICS: [lrc]}
        return {_VORBIS_LYRICS: [lrc], _VORBIS_UNSYNCED: [plain]}
    if is_mp4:
        return {_MP4_LYRICS: [plain]}
    return {_VORBIS_UNSYNCED: [plain]}


def _desired_for_frames(
    frames: Sequence[FrameRecord], *, is_mp4: bool
) -> dict[str, list[str]]:
    """The raw lyrics tag map `restore_frames` should store for *frames*."""
    desired: dict[str, list[str]] = {}
    for frame in frames:
        if isinstance(frame.payload, str):
            text = frame.payload
        else:
            text = format_lrc([SyncedLine(e.time, e.text) for e in frame.payload])
        if is_mp4:
            key = _MP4_LYRICS
        elif frame.desc:
            key = frame.desc.lower()
            if key not in _VORBIS_KEYS:
                raise ValueError(f"unsupported Vorbis lyrics key: {frame.desc!r}")
        else:
            key = _VORBIS_LYRICS if frame.kind is FrameKind.SYLT else _VORBIS_UNSYNCED
        desired.setdefault(key, []).append(text)
    return desired


def _save_raw(path: Path, desired: Mapping[str, list[str]]) -> None:
    """Replace *path*'s lyrics keys with *desired* in place through `open_regular`."""
    is_mp4 = _is_mp4(path)
    try:
        stream = open_regular(path, "r+b")
    except OSError as error:
        if isinstance(error, NotRegularFileError):
            raise
        raise MutagenError(error) from error
    with stream:
        audio = _load_from_stream(path, stream)
        if audio.tags is None:
            audio.add_tags()
        tags = audio.tags
        assert tags is not None
        for key in (_MP4_LYRICS,) if is_mp4 else _VORBIS_KEYS:
            if key in tags:
                del tags[key]
        for key, values in desired.items():
            tags[key] = list(values)
        stream.seek(0)
        audio.save(stream)


def _save_and_confirm(path: Path, desired: Mapping[str, list[str]]) -> None:
    """Save *desired* into *path* and confirm by reading back its lyrics tags."""
    _save_raw(path, desired)
    if _read_raw(_load_read(path), is_mp4=_is_mp4(path)) != dict(desired):
        raise ReadBackError(f"the lyrics tags read back from {path.name} differ")


def write_lyrics(path: Path, lyrics: Lyrics, _lang: str) -> bool:
    """Embed *lyrics* into *path* in place, skipping when unchanged; confirm read-back."""
    is_mp4 = _is_mp4(path)
    desired = _desired_for_lyrics(lyrics, is_mp4=is_mp4)
    if _read_raw(_load_read(path), is_mp4=is_mp4) == desired:
        return False
    _save_and_confirm(path, desired)
    return True


def strip_lyrics(path: Path) -> bool:
    """Remove every lyrics tag from *path*; return True when any was removed."""
    is_mp4 = _is_mp4(path)
    if not _read_raw(_load_read(path), is_mp4=is_mp4):
        return False
    _save_and_confirm(path, {})
    return True


def restore_frames(path: Path, frames: Sequence[FrameRecord]) -> None:
    """Replace *path*'s lyrics tags with *frames* and confirm by reading back."""
    desired = _desired_for_frames(frames, is_mp4=_is_mp4(path))
    _save_and_confirm(path, desired)
