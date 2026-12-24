"""The lyrics values, and the pure LRC reader and writer.

`SyncedLyrics` and `PlainLyrics` are what every part of the tool passes around;
`parse_lrc` reads them from LRC text and `format_lrc` writes timed lines back.
`lyrics_model` re-exports the names here, so the rest of the tool takes them from there.

A line is read once for each of its stamps, all sharing one text, so the read itself is
cheap, but a file of a few kilobytes can stand for gigabytes once its lines are joined.
`parse_lrc` therefore refuses a text whose lines pass its limit, each counted once a
stamp with its line break, so no caller can join one. A lyrics frame counts its lines
the same way (`lyrics_cap.frame_chars`), so a text read here embeds as a frame within
the cap. The shortest stamp is longer than a line break, so a text with one stamp a
line never counts for more than its own length.

Pure: no I/O, no printing, no third-party import.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TypeAlias

from lyrics_errors import ExpandedTooLargeError

#: The most characters of lyrics text a run accepts, from a provider, a sidecar, or a
#: frame. A song's lyrics run to a few thousand; larger text is refused before any
#: parse, since the cleanup, LRC parse and check grow faster than the text does.
MAX_LYRICS_CHARS = 65_536
#: Ends the refusal of a text over a limit only because its stamps repeat its lines.
EACH_STAMP_COUNTED = (
    "with each line and its line break counted once for each of its stamps"
)

_MS_PER_SECOND = 1000
_MS_PER_MINUTE = 60 * _MS_PER_SECOND
#: The most digits a stamp's minutes may have. Nine is far past the latest time a SYLT
#: frame holds (2**32 - 1 ms is 71582 minutes), so every real stamp reads back; a longer
#: run is no stamp, since thousands of digits pass CPython's int() digit limit and raise.
#: A provider can still give a start past it (YouTube Music's start text allows 15
#: digits of milliseconds); such a line reads back as untimed and is recorded so.
MAX_STAMP_MINUTE_DIGITS = 9
#: One LRC time stamp, optionally preceded by whitespace: minutes, seconds 0-59, and a
#: 1-3 digit fraction after "." or ":".
_STAMP = re.compile(
    rf"\s*\[(\d{{1,{MAX_STAMP_MINUTE_DIGITS}}}):([0-5]?\d)(?:[.:](\d{{1,3}}))?\]"
)
#: One enhanced-LRC inline word stamp, such as ``<00:01.50>``: `_STAMP`'s bounds in
#: angle brackets. The LRC reader removes each from a timed line's text, and the check
#: (`lyrics_check`) builds its stamp-and-tag pattern from this one, so the two never
#: disagree about what a word stamp is.
WORD_STAMP = re.compile(
    rf"<\d{{1,{MAX_STAMP_MINUTE_DIGITS}}}:[0-5]?\d(?:[.:]\d{{1,3}})?>"
)
#: A word stamp at a line's start, among its line stamps: skipped, as whitespace is.
_LEADING_WORD_STAMP = re.compile(r"\s*" + WORD_STAMP.pattern)
#: A run of whitespace, collapsed to one space where a word stamp was removed.
_WHITESPACE_RUN = re.compile(r"\s+")
#: Milliseconds per unit of a fraction, by its digit count: tenths, hundredths, ms.
_FRACTION_SCALE = {0: 0, 1: 100, 2: 10, 3: 1}


class LyricsKind(StrEnum):
    """Whether lyrics carry time stamps."""

    SYNCED = "synced"
    UNSYNCED = "unsynced"


@dataclass(frozen=True)
class SyncedLine:
    """One timed line: its start in milliseconds and its text."""

    ms: int
    text: str

    def __post_init__(self) -> None:
        """Refuse a negative time, which no frame or LRC stamp can hold."""
        if self.ms < 0:
            raise ValueError(f"negative time stamp: {self.ms} ms")


@dataclass(frozen=True)
class SyncedLyrics:
    """Lyrics with at least one timed line."""

    lines: tuple[SyncedLine, ...]

    def __post_init__(self) -> None:
        """Refuse an empty line list: synced lyrics with no line are no lyrics."""
        if not self.lines:
            raise ValueError("synced lyrics need at least one line")

    @property
    def kind(self) -> LyricsKind:
        """Always `LyricsKind.SYNCED`."""
        return LyricsKind.SYNCED

    def plain_text(self) -> str:
        """The lines' text with the time stamps stripped, one line each."""
        return "\n".join(line.text for line in self.lines)


@dataclass(frozen=True)
class PlainLyrics:
    """Lyrics with no time stamps, kept verbatim."""

    text: str

    @property
    def kind(self) -> LyricsKind:
        """Always `LyricsKind.UNSYNCED`."""
        return LyricsKind.UNSYNCED

    def plain_text(self) -> str:
        """The text itself."""
        return self.text


Lyrics: TypeAlias = SyncedLyrics | PlainLyrics


def _stamp_ms(match: re.Match[str]) -> int:
    """The milliseconds one `_STAMP` match denotes."""
    minutes, seconds, fraction = match.group(1), match.group(2), match.group(3) or ""
    scaled = int(fraction or "0") * _FRACTION_SCALE[len(fraction)]
    return int(minutes) * _MS_PER_MINUTE + int(seconds) * _MS_PER_SECOND + scaled


def remove_word_stamps(text: str) -> str:
    """*text* without its `WORD_STAMP` runs; a text holding none comes back as it is.

    Each stamp becomes a space, so one glued between two words never joins them, then
    every whitespace run collapses to one space and the ends are stripped.
    """
    if not WORD_STAMP.search(text):
        return text
    return _WHITESPACE_RUN.sub(" ", WORD_STAMP.sub(" ", text)).strip()


def _parse_lrc_line(line: str) -> tuple[list[int], str]:
    """One LRC text line's leading stamps, in milliseconds, and its text; "" with none.

    Line and word stamps may interleave at the start; only the line stamps time it, so
    no text opens with a line stamp a word stamp hid.
    """
    stamps: list[int] = []
    position = 0
    while match := _STAMP.match(line, position) or _LEADING_WORD_STAMP.match(
        line, position
    ):
        if match.re is _STAMP:
            stamps.append(_stamp_ms(match))
        position = match.end()
    if not stamps:
        return stamps, ""
    return stamps, remove_word_stamps(line[position:]).strip()


def _timed_lines(text: str) -> Iterator[tuple[list[int], str]]:
    """Each line of *text* that has a stamp: its stamps and its text, in file order."""
    for raw in text.splitlines():
        stamps, words = _parse_lrc_line(raw)
        if stamps:
            yield stamps, words


def holds_timed_line(text: str) -> bool:
    """True when `parse_lrc` would find a timed line in *text*, whatever its size."""
    return any(True for _ in _timed_lines(text))


def _joined_chars(stamps: list[int], words: str) -> int:
    """The characters a line of *words* comes to: it and a line break, once a stamp."""
    return len(stamps) * (len(words) + 1)


def expanded_chars(text: str) -> int:
    """The characters *text*'s timed lines come to, as `parse_lrc` counts them."""
    return sum(_joined_chars(stamps, words) for stamps, words in _timed_lines(text))


# fuzz-target
def parse_lrc(text: str, *, limit: int = MAX_LYRICS_CHARS) -> Lyrics:
    """Read LRC *text* as synced lyrics, or as plain lyrics when no line is timed.

    Each line's leading stamps (``[mm:ss]``, ``[mm:ss.x]``, ``[mm:ss.xx]``,
    ``[mm:ss.xxx]``, or ``:`` before the fraction) give one timed line each, so a
    repeated chorus written once with several stamps expands in place. Lines with no
    stamp (``[ar:...]`` tags, blank lines, seconds past 59, minutes past
    `MAX_STAMP_MINUTE_DIGITS` digits) are skipped; an ``[offset:]``
    tag is too, so it never shifts the timing. The result is in time order, ties in file
    order. A text with no timed line comes back verbatim as `PlainLyrics`.

    Enhanced LRC's inline word stamps (`WORD_STAMP`: ``<mm:ss>`` and the same fraction
    forms) may sit among a line's leading stamps, and are removed from a timed line's
    text (`remove_word_stamps`), keeping the line's own timing: each
    becomes a space and the line's whitespace collapses to single spaces, so
    ``[00:01.00]<00:01.00>One <00:01.50>two`` reads as ``One two`` at 1000 ms. A
    malformed one (seconds past 59, a 4-digit fraction) is text. A line holding none
    keeps its text as written, stripped at both ends.

    Raise `ExpandedTooLargeError` once the timed lines pass *limit* characters, each
    counted with its line break once for each of its stamps. A caller names another
    limit only for a text it must keep whatever its size, and says there what bounds
    it instead.
    """
    lines: list[SyncedLine] = []
    chars = 0
    for stamps, words in _timed_lines(text):
        chars += _joined_chars(stamps, words)
        if chars > limit:
            raise ExpandedTooLargeError(
                f"too large: over {limit} characters {EACH_STAMP_COUNTED}"
            )
        lines.extend(SyncedLine(ms, words) for ms in stamps)
    if not lines:
        return PlainLyrics(text)
    return SyncedLyrics(tuple(sorted(lines, key=lambda line: line.ms)))


def _format_stamp(ms: int) -> str:
    """One millisecond LRC stamp, ``[mm:ss.mmm]``; minutes widen past 99."""
    minutes, rest = divmod(ms, _MS_PER_MINUTE)
    seconds, millis = divmod(rest, _MS_PER_SECOND)
    return f"[{minutes:02d}:{seconds:02d}.{millis:03d}]"


def format_lrc(lines: Sequence[SyncedLine]) -> str:
    """LRC text for *lines*: one millisecond-stamped line each, newline-terminated.

    `parse_lrc` reads the result back unchanged when the lines are in time order and
    each text is a single line with no surrounding whitespace that does not open with
    ``[`` and holds no `WORD_STAMP` (which the read removes), and each time's minutes
    fit in `MAX_STAMP_MINUTE_DIGITS` digits.
    A line outside that shape (a frame entry holding a newline, say) does not
    survive the trip, which is why a caller that must be lossless compares the two.
    """
    return "".join(f"{_format_stamp(line.ms)}{line.text}\n" for line in lines)
