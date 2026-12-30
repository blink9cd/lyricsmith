"""The shared types of the album tool, and the pure frame conversions.

Every other module here builds against what this one fixes: the errors one module
raises and another acts on (held in `lyrics_errors`, re-exported here), the lyrics
values and the LRC conversions (held in `lyrics_lrc`, re-exported here), one ID3 lyrics
frame held verbatim, a track's tags, and the fetch chain's sources (held in
`lyrics_source`, re-exported here), provider seam, result and sidecar state. Its two
siblings complete the interface:
`lyrics_records` (the Genius key, the check's verdict, the per-track outcome, the run
manifest) and `lyrics_stages` (a `typing.Protocol` per stage function, so the type
checker holds every implementation to one signature).

Pure: no I/O, no printing, no third-party import. The runtime floor is Python 3.12.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, TypeAlias

from lyrics_errors import LyricsError as LyricsError
from lyrics_errors import ConfigError as ConfigError
from lyrics_errors import ExpandedTooLargeError as ExpandedTooLargeError
from lyrics_errors import FrameTooLargeError as FrameTooLargeError
from lyrics_errors import ManifestSchemaError as ManifestSchemaError
from lyrics_errors import NoRunError as NoRunError
from lyrics_errors import ReadBackError as ReadBackError
from lyrics_errors import SidecarDecodeError as SidecarDecodeError
from lyrics_errors import TagVersionError as TagVersionError
from lyrics_errors import TrackNotInRunError as TrackNotInRunError
from lyrics_errors import UnreadableRunError as UnreadableRunError
from lyrics_lrc import MAX_STAMP_MINUTE_DIGITS as MAX_STAMP_MINUTE_DIGITS
from lyrics_lrc import WORD_STAMP as WORD_STAMP
from lyrics_lrc import Lyrics as Lyrics
from lyrics_lrc import LyricsKind as LyricsKind
from lyrics_lrc import PlainLyrics as PlainLyrics
from lyrics_lrc import SyncedLine as SyncedLine
from lyrics_lrc import SyncedLyrics as SyncedLyrics
from lyrics_lrc import format_lrc as format_lrc
from lyrics_lrc import parse_lrc as parse_lrc
from lyrics_lrc import remove_word_stamps as remove_word_stamps
from lyrics_source import SOURCE_LABELS as SOURCE_LABELS
from lyrics_source import Source as Source

from lyrics_cap import refuse_oversized_frames

if TYPE_CHECKING:  # a cycle at run time: lyrics_refusal builds on this module
    from lyrics_refusal import RefusalFacts

# --- Tags and frames -------------------------------------------------------------


class FrameKind(StrEnum):
    """The two ID3 lyrics frames."""

    SYLT = "SYLT"
    USLT = "USLT"


@dataclass(frozen=True)
class SyltEntry:
    """One `SYLT` entry as stored: its text and its time, in the frame's own units."""

    text: str
    time: int

    def __post_init__(self) -> None:
        """Refuse a negative time: ID3 stores a SYLT time stamp unsigned."""
        if self.time < 0:
            raise ValueError(f"a SYLT time cannot be negative: {self.time}")


@dataclass(frozen=True)
class FrameRecord:
    """One `SYLT` or `USLT` frame, verbatim, as read from a file or restored to one.

    *format* (1 = MPEG frames, 2 = milliseconds) and *type* (1 = lyrics) belong to
    `SYLT` only and are None on a `USLT`. *payload* is the `USLT` text, or the `SYLT`
    entries in stored order.
    """

    kind: FrameKind
    lang: str
    desc: str
    encoding: int
    format: int | None
    type: int | None
    payload: str | tuple[SyltEntry, ...]

    def __post_init__(self) -> None:
        """Refuse a frame whose fields contradict its kind."""
        if self.kind is FrameKind.USLT:
            consistent = isinstance(self.payload, str) and self.format is None
            consistent = consistent and self.type is None
        else:
            consistent = isinstance(self.payload, tuple)
            consistent = consistent and None not in (self.format, self.type)
        if not consistent:
            raise ValueError(f"inconsistent {self.kind} frame: {self!r}")


@dataclass(frozen=True)
class TrackTags:
    """What a track's tags say: the query fields, the duration, and every lyrics frame.

    *id3_version* is ``(2, minor)`` from the loaded tag, or None for a file with no
    ID3v2 header, which therefore holds no lyrics frame. *duration_s* is None when
    the audio length cannot be read. *album* is None when absent or blank, like the
    artist and title.
    """

    artist: str | None
    title: str | None
    duration_s: float | None
    id3_version: tuple[int, int] | None
    frames: tuple[FrameRecord, ...]
    album: str | None = None
    #: Every genre of the TCON frame, ID3v1 references named; empty without one.
    genres: tuple[str, ...] = ()


#: The SYLT time-stamp format in milliseconds; format 1 counts MPEG frames instead.
SYLT_MILLISECONDS = 2


def frame_rank(frame: FrameRecord, lang: str) -> tuple[bool, bool]:
    """Sort key putting *lang* first, then an empty description: what this tool writes."""
    return (frame.lang != lang, frame.desc != "")


def _best_frame(frames: Sequence[FrameRecord], lang: str) -> FrameRecord | None:
    """The best-ranked of *frames*, the first stored winning a tie, or None if empty."""
    return min(frames, key=lambda frame: frame_rank(frame, lang), default=None)


def _entries(frame: FrameRecord) -> tuple[SyltEntry, ...]:
    """A SYLT frame's entries; a USLT has none."""
    return frame.payload if isinstance(frame.payload, tuple) else ()


def lyrics_from_frames(frames: Sequence[FrameRecord], lang: str) -> Lyrics | None:
    """The lyrics a track's SYLT / USLT *frames* hold, or None when they hold none.

    The one conversion both sides of the check go through: frames read back from a
    file, and frames restored from a run's backup. The rules, in order:

    - A SYLT in milliseconds with at least one entry wins over any USLT, as synced
      lyrics. Its entries keep their STORED order and their text verbatim: nothing is
      sorted, because the check's out-of-order row looks for exactly the disorder a
      time sort would hide.
    - Otherwise a USLT whose text is not blank, verbatim, as plain lyrics.
    - Otherwise any SYLT whose timestamp format is not milliseconds, as plain lyrics:
      its entries' text, one per line. Its times are never read as milliseconds;
      converting them would need the audio's frame rate, and a guess would feed the
      timing rows nonsense.
    - Among several frames at the same step, the one in *lang* with an empty
      description wins (what this tool writes), language before description, and the
      first stored breaks a tie. The SYLT content type is not consulted: taggers
      disagree on it, and the words are lyrics whichever type they were filed under.

    Any of *frames* over the lyrics cap raises `FrameTooLargeError` (`lyrics_cap`).
    """
    refuse_oversized_frames(frames)
    sylt = [f for f in frames if f.kind is FrameKind.SYLT and _entries(f)]
    timed = _best_frame([f for f in sylt if f.format == SYLT_MILLISECONDS], lang)
    if timed is not None:
        entries = _entries(timed)
        return SyncedLyrics(tuple(SyncedLine(e.time, e.text) for e in entries))
    uslt = [f for f in frames if isinstance(f.payload, str) and f.payload.strip()]
    plain = _best_frame(uslt, lang)
    if plain is not None:
        return PlainLyrics(str(plain.payload))
    untimed = _best_frame(sylt, lang)
    if untimed is None:
        return None
    return PlainLyrics("\n".join(entry.text for entry in _entries(untimed)))


# --- The fetch chain -------------------------------------------------------------


class QueryMarker(StrEnum):
    """A way the search query departed from the track's own artist and title tags."""

    FILENAME = "filename"
    STRIPPED = "stripped"


@dataclass(frozen=True)
class TrackQuery:
    """The artist and title a track is searched by, with its album and length.

    *from_filename* is set when a tag was missing and the file stem stood in;
    *stripped* when the title lost its trailing bracketed groups for the retry.
    *album* and *duration_s* are None when unknown: LRCLIB's exact lookup needs both,
    and the matcher compares a search hit's length with *duration_s*.
    """

    artist: str
    title: str
    from_filename: bool = False
    stripped: bool = False
    album: str | None = None
    duration_s: float | None = None

    @property
    def markers(self) -> tuple[QueryMarker, ...]:
        """The summary's ``query:`` markers for this query, in a fixed order."""
        flags = (
            (self.from_filename, QueryMarker.FILENAME),
            (self.stripped, QueryMarker.STRIPPED),
        )
        return tuple(marker for is_set, marker in flags if is_set)


@dataclass(frozen=True)
class ProviderKey:
    """One step of the chain: a provider asked for one kind of lyrics."""

    source: Source
    kind: LyricsKind


#: A provider call: the query in, the provider's raw text out, or None for "nothing".
#: Raising is a provider error; the chain moves on to the next step either way.
Provider: TypeAlias = Callable[[TrackQuery], str | None]
#: The providers a fetch may use. A step whose key is absent is skipped, which is how
#: a run without a Genius key, or an offline run, leaves providers out.
ProviderTable: TypeAlias = Mapping[ProviderKey, Provider]


class AttemptOutcome(StrEnum):
    """How one provider call ended."""

    ANSWERED = "answered"
    EMPTY = "empty"
    ERROR = "error"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class ProviderAttempt:
    """One provider call: which step, on which query, how it ended; a failure's facts."""

    key: ProviderKey
    query_stripped: bool
    outcome: AttemptOutcome
    detail: str
    facts: RefusalFacts | None = None


#: The attempt outcomes that are a provider's failure, not its answer: a track's
#: outcome records them as refusals, and compare and the tally count them as failed.
REFUSED_OUTCOMES = frozenset({AttemptOutcome.ERROR, AttemptOutcome.TIMEOUT})


@dataclass(frozen=True)
class FetchResult:
    """What the chain found for one track, with every attempt it made.

    *query* is the query the summary reports: the stripped retry's when that retry
    found lyrics, else the track's own, even when a retry ran. Each attempt records
    which pass it belonged to.
    """

    lyrics: Lyrics | None
    source: Source | None
    query: TrackQuery
    attempts: tuple[ProviderAttempt, ...]

    def __post_init__(self) -> None:
        """Refuse lyrics without a source, or a source without lyrics."""
        if (self.lyrics is None) != (self.source is None):
            raise ValueError("lyrics and their source come together or not at all")

    @property
    def found(self) -> bool:
        """True when the chain accepted an answer."""
        return self.lyrics is not None

    @property
    def every_provider_failed(self) -> bool:
        """True when nothing was found and every attempt raised or timed out.

        That is the track's fetch error. "Every provider answered, none had lyrics"
        is not found, which is not an error.
        """
        if self.found or not self.attempts:
            return False
        return all(attempt.outcome in REFUSED_OUTCOMES for attempt in self.attempts)


@dataclass(frozen=True)
class SidecarRename:
    """A sidecar renamed beside its MP3, by file name."""

    old: str
    new: str


@dataclass(frozen=True)
class SidecarState:
    """A track's sidecars after normalization, and what normalizing changed.

    *lyrics* is the sidecar's content: synced from a timed ``.lrc``, unsynced from a
    ``.txt``, or None when neither exists. Computed without applying (a dry run), it
    describes the same outcome: what would be renamed and removed, and the lyrics the
    surviving sidecar would serve.
    """

    lyrics: Lyrics | None
    renamed: tuple[SidecarRename, ...] = ()
    removed: tuple[str, ...] = ()
    #: Each renamed file's new name and the SHA-256 (hex) of the bytes read from it.
    hashes: tuple[tuple[str, str], ...] = ()
    #: Each sidecar name holding a link that leads out of the album, so never read:
    #: the reports name it, or it would look like a link that leads nowhere.
    links_ignored: tuple[str, ...] = ()
    #: The source the ``.lrc``'s header labels it with (`machine_label`), else None.
    label: Source | None = None


@dataclass(frozen=True)
class SidecarWrite:
    """The sidecar written beside a track, its bytes' SHA-256 (hex), and any removed."""

    written: str
    sha256: str
    removed: tuple[str, ...] = ()
