"""Each word's start and end, from the letter spans the child already replies with.

`tokenize` gives the model every line's letters, a separator before each word but the
first; the child gives back one span a token. Walking the same words again says which
letters each word as written holds. A word starts at its first letter's first frame. It
ends `END_PAD_S` after its last letter's end, since the model marks a letter where it is
recognized and a sung one is held: on 20 songs with hand-timed words, that put the median
end 58 ms off. It never ends past the next word's start, on the next line too, nor under
one frame after its own.

A word with no letters to align (``1999``, ``&``) joins the word before it, or at a
line's start the word after it: one reader drops a word that has no time. A line with no
letters at all, a blank one or a section header, has no words here. Pure.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import sy_located  # noqa: F401 - puts album's modules on sys.path
from lyrics_heard import folded_words, line_words
from sy_lines import Span
from sy_text import tokenize

#: Below this median line confidence a track this tool timed gets no word times; one
#: someone else timed is judged by `sy_held.LOST_MAX` instead. On 20 songs with
#: hand-timed words, two under it had 13% and 24% of their words over a second off.
WORD_CONFIDENCE_FLOOR: Final = 0.30
#: How long after its last letter's end a word ends, in seconds.
END_PAD_S: Final = 0.1
MS_PER_SECOND: Final = 1000


@dataclass(frozen=True)
class Word:
    """A word as written, or several timed as one, and its times in milliseconds."""

    text: str
    start_ms: int
    end_ms: int


#: One sung line's words, in order; never empty.
SungLine = tuple[Word, ...]


@dataclass(frozen=True)
class _Placed:
    """A word as written: the line it is on, and its first and last letters' frames."""

    line: int
    text: str
    start: int
    end: int


def _groups(line: str) -> list[tuple[str, int]]:
    """*line*'s words, each letterless one joined to another; and each one's token count.

    The count is of its letters, and of a separator between the halves of a word that
    folds into two. None for a blank line, a header, or a line with no letters.
    """
    if not line_words(line):
        return []
    groups: list[tuple[str, int]] = []
    waiting: list[str] = []
    for word in line.split():
        keys = folded_words(word)
        if keys:
            count = sum(len(key) for key in keys) + len(keys) - 1
            groups.append((" ".join([*waiting, word]), count))
            waiting = []
        elif groups:
            text, count = groups[-1]
            groups[-1] = (f"{text} {word}", count)
        else:
            waiting.append(word)
    return groups


def _placed(lines: Sequence[str], spans: Sequence[Span]) -> list[_Placed]:
    """Every word of *lines* with its letters' frames, in order.

    Raise `ValueError` when *spans* is not one a token of *lines*.
    """
    if len(spans) != len(tokenize(lines).ids):
        raise ValueError(f"{len(spans)} spans are not these lines' tokens")
    placed: list[_Placed] = []
    at = 0
    for index, line in enumerate(lines):
        for text, count in _groups(line):
            at += bool(placed)  # the separator before every word but the first
            letters = spans[at : at + count]
            placed.append(_Placed(index, text, letters[0].start, letters[-1].end))
            at += count
    return placed


# fuzz-target
def word_times(
    lines: Sequence[str], spans: Sequence[Span], frame_seconds: float
) -> tuple[SungLine, ...]:
    """Each sung line's words with their times; a line with nothing to align is left out.

    *spans* is the child's reply to *lines*: one a token, in order, none overlapping.
    """
    placed = _placed(lines, spans)
    pad = round(END_PAD_S / frame_seconds)
    sung: dict[int, list[Word]] = {}
    for index, word in enumerate(placed):
        end = word.end + pad
        if index + 1 < len(placed):
            end = min(end, placed[index + 1].start)
        end = max(end, word.start + 1)
        timed = Word(word.text, _ms(word.start, frame_seconds), _ms(end, frame_seconds))
        sung.setdefault(word.line, []).append(timed)
    return tuple(tuple(words) for words in sung.values())


def _ms(frame: int, frame_seconds: float) -> int:
    """*frame*'s start in whole milliseconds."""
    return round(frame * frame_seconds * MS_PER_SECOND)
