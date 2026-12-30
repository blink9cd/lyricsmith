"""The expansion's line matcher: copy each text line a transcript sings again, where heard.

sync places each line of a text once, so a line sung again but written once is timed
only at its first place. `expand_text` reads a track's plain vocal transcript (the
hearing log's) against its text and returns the text with every whole line heard again
copied in, in the order heard, ready to be timed afresh.

**The match** (`sweep_expand_align.heard_sequence`). The transcript is aligned to the
text as a whole: every stretch matching a line of at least `MIN_LINE_WORDS` words at the
threshold is a candidate, and the path through them that hears most, forward where it
can, gives the order of the lines heard. See that module for the costs.

**A loop.** When the lines heard hold one line back to back more than
`MAX_BACK_TO_BACK` times, whisper looped on it: the text is left as it is, no copy made,
and the expansion says so (`Expansion.looped`). The run is counted on the line's words,
not its index: each line heard is read by its twin key (`twin_keys`), the first line
of the group of lines matching that first line at ``1 - FORWARD_TOLERANCE`` or over,
because a loop on a line the text writes more than once, or writes again a letter
apart, is heard spread over its copies. Two different lines sung in turn are no loop.

**The expansion** (`expand_lines`, over the lines `sung_again` keeps). A pointer moves
through the text. A line heard at or past the pointer emits every text line up to it,
so the text's own lines all come out, in order. A line heard before the pointer and
kept is sung again: a copy is emitted. When the line heard before it was copied too and
stands earlier in the text, the lines between the two are copied as well, but only when
the match could hear none of them (each under `MIN_LINE_WORDS` words, blank, or a
header): so a short line inside a repeated block comes along, while a long line not
heard again does not. A blank line or a section header (``[Chorus]``) is never copied.
The rest of the text follows at the end.

**The count** (`sung_again`). Each twin key (the loop's key) the match can hear comes
out exactly as many times as the text writes it or the transcript sings it, whichever
is more: of a key's hearings before the pointer, only its last ``heard - written`` are
kept, so a line sung no more often than written is never copied. Two lines sung
swapped, a bridge sung before the verse the text puts first, or a chorus written three
times and sung three times, two of them back to back, gain no copy, while a bridge sung
twice and written once is copied once. A chorus sung first (a cold open) is copied at
its later singing, right after the text's first chorus.

Pure: nothing here reads a file.
"""

from __future__ import annotations

import argparse
import math
import re
from collections import Counter
from collections.abc import Sequence
from difflib import SequenceMatcher
from typing import Final, NamedTuple

import sweep_located  # noqa: F401 - puts album and the libraries on sys.path
from lyrics_heard import line_words
from sweep_expand_align import (
    MATCH_THRESHOLD,
    MIN_LINE_WORDS,
    AlignmentTooLargeError,
    heard_sequence,
)

#: How far under 1 two lines' ratio may be for a loop to count them as one line: a
#: chorus written again a letter apart is the same line looped.
FORWARD_TOLERANCE: Final = 0.05
#: The most times one line may be heard back to back before the transcript counts as
#: whisper looping on it; such a track is left unchanged.
MAX_BACK_TO_BACK: Final = 3
#: A section header, a whole line in brackets: never copied.
_HEADER: Final = re.compile(r"\[[^\]]*\]")


class Expansion(NamedTuple):
    """The expanded text's lines, how many are copies, and any stop reason flags.

    A looping or too-large transcript copies nothing: its lines are the text's own.
    """

    lines: tuple[str, ...]
    copies: int
    looped: bool = False
    too_large: bool = False


def match_value(text: str) -> float:
    """``--match``'s value: a number above 0 and at most 1.

    Raises `argparse.ArgumentTypeError`, which the parser reports as a usage error.
    """
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(value) or not 0 < value <= 1:
        raise argparse.ArgumentTypeError(
            f"must be a number above 0 and at most 1: {text!r}"
        )
    return value


def _is_header(line: str) -> bool:
    """True for a section header line such as ``[Chorus]``."""
    return _HEADER.fullmatch(line.strip()) is not None


def _copyable(line: str) -> bool:
    """True for a line a copy may carry: neither blank nor a section header."""
    return bool(line.strip()) and not _is_header(line)


def unmatchable(line: str) -> bool:
    """True for a line the match never hears: under `MIN_LINE_WORDS` words, or none."""
    return len(line_words(line)) < MIN_LINE_WORDS


def twin_keys(lines: Sequence[str]) -> tuple[int, ...]:
    """Each line of *lines*, keyed by the first line of its group of twins.

    Equal words are twins at once; otherwise a ratio of ``1 - FORWARD_TOLERANCE`` or
    over makes them so. A group is anchored on its first line: a later line joins the
    first group whose first line it is a twin of, and starts a group of its own
    otherwise. Anchoring keeps a group's lines within one twin step of its first line,
    since the twin test is not transitive and following chains of twins would merge
    lines unlike each other (each a letter from the next), copying a line sung no more
    often than written or taking two different lines sung in turn for a loop. A line
    the match cannot hear (`unmatchable`) joins no group, since it never counts as a
    writing of a line that is heard. The lines sharing a key count how often the text
    writes that line.
    """
    joined = [" ".join(line_words(line)) for line in lines]
    firsts: list[int] = []
    keys: list[int] = []
    for index, line in enumerate(lines):
        anchor = index
        if not unmatchable(line):
            anchor = next(
                (first for first in firsts if _twins(joined[first], joined[index])),
                index,
            )
            if anchor == index:
                firsts.append(index)
        keys.append(anchor)
    return tuple(keys)


def _twins(one: str, other: str) -> bool:
    """True when two lines' joined words are equal or a letter or so apart."""
    if one == other:
        return True
    # The two quick ratios bound the full one from above, so a pair far apart is
    # refused without the full comparison; the answer is the same either way.
    matcher = SequenceMatcher(None, one, other, autojunk=False)
    least = 1 - FORWARD_TOLERANCE
    if matcher.real_quick_ratio() < least or matcher.quick_ratio() < least:
        return False
    return matcher.ratio() >= least


def loops(keys: Sequence[int], heard: Sequence[int]) -> bool:
    """True when *heard* holds one line back to back more than `MAX_BACK_TO_BACK` times.

    Each index heard is read by its twin key in *keys* (`twin_keys`), so a loop on a
    line written more than once, heard spread over its copies, is one run.
    """
    run = 0
    previous: int | None = None
    for index in heard:
        same = keys[index]
        run = run + 1 if same == previous else 1
        previous = same
        if run > MAX_BACK_TO_BACK:
            return True
    return False


def sung_again(keys: Sequence[int], heard: Sequence[int]) -> tuple[int, ...]:
    """*heard* with each line's backward hearings capped by how often the text writes it.

    A hearing at or past the pointer (past the furthest line heard yet) is kept. Of
    the hearings before it, a twin key (*keys*, as `loops` reads them) heard ``h``
    times and written ``w`` times keeps only its last ``max(0, h - w)``: a line sung
    no more often than written is never copied, and a line sung once out of the
    text's order is its first singing. The earliest are dropped, so a chorus sung
    first is copied where it is sung later.
    """
    backward = _backward_hearings(heard)
    spare = Counter(keys[index] for index in heard)
    spare.subtract(Counter(keys))
    dropped: set[int] = set()
    for at in reversed(backward):
        key = keys[heard[at]]
        if spare[key] > 0:
            spare[key] -= 1
        else:
            dropped.add(at)
    return tuple(index for at, index in enumerate(heard) if at not in dropped)


def _backward_hearings(heard: Sequence[int]) -> list[int]:
    """The positions in *heard* of each line heard at or before the furthest yet."""
    backward: list[int] = []
    furthest = -1
    for at, index in enumerate(heard):
        if index <= furthest:
            backward.append(at)
        furthest = max(furthest, index)
    return backward


def _block(lines: Sequence[str], last_copy: int | None, index: int) -> list[str]:
    """The copies a line *index* heard again brings, after a copy of *last_copy*.

    The lines strictly between come along only when the match could hear none of
    them, so a short line inside a repeated block is carried but a long line not
    heard again is not; blank lines and headers are never copied.
    """
    first = index
    if last_copy is not None and last_copy < index:
        between = lines[last_copy + 1 : index]
        if all(unmatchable(line) for line in between):
            first = last_copy + 1
    return [lines[at] for at in range(first, index + 1) if _copyable(lines[at])]


def expand_lines(lines: Sequence[str], heard: Sequence[int]) -> Expansion:
    """*lines* with each line *heard* again copied in where heard; see the module doc."""
    out: list[str] = []
    copies = 0
    pointer = 0
    last_copy: int | None = None
    for index in heard:
        if index >= pointer:
            out.extend(lines[pointer : index + 1])
            pointer, last_copy = index + 1, None
            continue
        block = _block(lines, last_copy, index)
        out.extend(block)
        copies += len(block)
        last_copy = index
    out.extend(lines[pointer:])
    return Expansion(tuple(out), copies)


# fuzz-target
def expand_text(
    lines: Sequence[str], transcript: str, threshold: float = MATCH_THRESHOLD
) -> Expansion:
    """*lines* expanded by what *transcript* sings again at *threshold*; no copies, unchanged.

    The original lines come out in order, every line out is one of them, and the
    copies are the lines added. A transcript that `loops` copies nothing, and says so;
    a line sung no more often than the text writes it is not copied (`sung_again`).
    """
    try:
        heard = heard_sequence(lines, transcript, threshold)
    except AlignmentTooLargeError:
        return Expansion(tuple(lines), 0, too_large=True)
    keys = twin_keys(lines)
    if loops(keys, heard):
        return Expansion(tuple(lines), 0, looped=True)
    return expand_lines(lines, sung_again(keys, heard))
