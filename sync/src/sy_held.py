"""One alignment of a whole text that follows the line times its ``.lrc`` already has.

CTC alignment places the text on the whole track at once, so a line it cannot follow can
stick across a pause while the singing goes on. A ``.lrc`` timed by someone else says
where each line starts, so here each letter may sit only on the frames its line's own
time allows (`windows`), and the best path inside those windows is found (`held_path`).

A ``.lrc``'s stamps share a constant lead over the voice, so `hold` takes the median lead
out first. A wrong ``.lrc``, of another edit or another song, forces letters onto frames
that do not sound like them: `clarity_lost` measures that on the lines the free alignment
starts over the slack from their known time, the lead taken out, and the caller holds the
words back over its bar. Pure.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sy_breaks import DB_PER_DECADE, LEVEL_FLOOR
from sy_lines import Span, line_scores
from sy_text import BLANK, NO_LINE

#: How far a line's first letter may be from its known start, either way, in seconds, and
#: how far its last letters may run past the next line's.
START_SLACK_S: Final = 1.0
#: The separated vocals are silent under this level, in decibels.
SILENCE_DB: Final = -50.0
#: The shortest silence a line is not carried across, in seconds.
SILENCE_MIN_S: Final = 3.0
#: The most clarity the known line times may cost before the words are held back. On 20
#: songs with hand-timed words and 5 more, no good set of line times cost over it, and
#: 207 of 213 sets that put over 5% more of the words a second off did. 0.02 and 0.04
#: gave much the same.
LOST_MAX: Final = 0.03
#: The most places `hold` tries, one for each frame each letter's window allows. When
#: every stamp is the same, a window can be the whole track, and an hour of that would run
#: past the child's time bound. The 25 songs the bar was measured on needed 1.05 million
#: at most; this many took 12 to 17 s and 100 MiB, on 170 s of frames and on an hour's.
MAX_PLACES: Final = 50_000_000
_MS_PER_SECOND: Final = 1000
#: The score of a state no path is in.
_UNREACHED: Final = -math.inf

#: A frame range one letter may sit on, both ends included.
Window = tuple[int, int]
#: One frame's lowest state kept, and how many states back each from it up came from.
_Step = tuple[int, bytes]


@dataclass(frozen=True)
class Held:
    """The spans that follow the known line times, and the clarity they cost."""

    spans: tuple[Span, ...]
    lost: float


def _first_tokens(line_of: Sequence[int]) -> dict[int, int]:
    """Each line that has a letter, and its first letter's place among the tokens."""
    firsts: dict[int, int] = {}
    for index, line in enumerate(line_of):
        if line != NO_LINE:
            firsts.setdefault(line, index)
    return firsts


def _leads(
    line_of: Sequence[int],
    free: Sequence[Span],
    starts_ms: Sequence[int],
    frame_seconds: float,
) -> dict[int, float]:
    """How long after its known time each line starts in the *free* alignment."""
    return {
        line: free[index].start * frame_seconds - starts_ms[line] / _MS_PER_SECOND
        for line, index in _first_tokens(line_of).items()
    }


def _silences(vocal: Sequence[float], frame_seconds: float) -> list[float]:
    """When each silence of `SILENCE_MIN_S` or more begins, in seconds."""
    begins: list[float] = []
    start: int | None = None
    for index, level in enumerate([*vocal, math.inf]):
        quiet = DB_PER_DECADE * math.log10(level + LEVEL_FLOOR) < SILENCE_DB
        if quiet and start is None:
            start = index
        elif not quiet and start is not None:
            if (index - start) * frame_seconds >= SILENCE_MIN_S:
                begins.append(start * frame_seconds)
            start = None
    return begins


def _line_ends(starts: Sequence[float], seconds: float) -> list[float]:
    """The first later start after each line's own, or *seconds*, the track's end.

    Found in one pass from the last line back. *later* holds the starts still in reach,
    the nearest last; one no later than the line at hand can end no line before it.
    """
    later: list[float] = []
    ends: list[float] = []
    for start in reversed(starts):
        while later and later[-1] <= start:
            later.pop()
        ends.append(later[-1] if later else seconds)
        later.append(start)
    ends.reverse()
    return ends


def windows(
    line_of: Sequence[int],
    starts: Sequence[float],
    silences: Sequence[float],
    seconds: float,
    frame_seconds: float,
) -> list[Window]:
    """The frames each token may sit on, given when each line *starts*, in seconds.

    A line's first letter sits within the slack of its start. The rest sit before the
    next later start, plus the slack, and before the first silence that begins after the
    line's own start window. *starts* has every line, a blank one or a header included:
    its time ends the line before it. A separator goes by the line before it.
    """
    firsts = _first_tokens(line_of)
    ends = _line_ends(starts, seconds)
    opening: dict[int, Window] = {}
    rest: dict[int, Window] = {}
    for line in firsts:
        start = starts[line]
        opened = start + START_SLACK_S
        end = ends[line] + START_SLACK_S
        latest = next((q for q in silences if opened < q < end), end)
        earliest = math.ceil((start - START_SLACK_S) / frame_seconds)
        opening[line] = earliest, math.floor(opened / frame_seconds)
        rest[line] = earliest, math.floor(latest / frame_seconds)
    found: list[Window] = []
    line = next(iter(firsts))
    for index, named in enumerate(line_of):
        line = line if named == NO_LINE else named
        found.append(opening[line] if firsts[line] == index else rest[line])
    return found


def _places(allowed: Sequence[Window], frames: int) -> int:
    """How many places *allowed* gives the letters on a track of *frames* frames."""
    return sum(
        max(0, min(last, frames - 1) - max(first, 0) + 1) for first, last in allowed
    )


# fuzz-target
def held_path(
    emissions: Sequence[Sequence[float]],
    ids: Sequence[int],
    allowed: Sequence[Window],
) -> tuple[Span, ...] | None:
    """The best CTC path with each token inside its window; None when none fits.

    States alternate a blank and a token, a blank at each end. Only the states a path can
    still be in are kept: a token inside its window, and the blank before a token until
    that window closes. Each frame keeps one byte a state, how far back its best path
    came from, so a long track with one line fits in memory.
    """
    top = 2 * len(ids)
    skips = [index > 0 and ids[index - 1] != at for index, at in enumerate(ids)]
    low, scores = 0, [0.0]
    steps: list[_Step] = []
    for frame, row in enumerate(emissions):
        reached: list[float] = []
        back = bytearray()
        # Each state with the scores two states back, one back, and its own.
        padded = [_UNREACHED, _UNREACHED, *scores, _UNREACHED, _UNREACHED]
        ways = zip(range(low, top + 1), padded, padded[1:], padded[2:])
        for state, two, one, best in ways:
            token, step = state // 2, 0
            if one > best:
                best, step = one, 1
            if state % 2:
                if two > best and skips[token]:
                    best, step = two, 2
                first, last = allowed[token]
                best = best + row[ids[token]] if first <= frame <= last else _UNREACHED
            elif state == top or frame < allowed[token][1]:
                best += row[BLANK]
            else:
                best = _UNREACHED
            reached.append(best)
            back.append(step)
        kept = [at for at, score in enumerate(reached) if score != _UNREACHED]
        if not kept:
            return None
        scores = reached[kept[0] : kept[-1] + 1]
        low += kept[0]
        steps.append((low, bytes(back[kept[0] : kept[-1] + 1])))
    ends = [(score, low + at) for at, score in enumerate(scores) if low + at >= top - 1]
    best_end = max(ends, default=(_UNREACHED, top))
    if best_end[0] == _UNREACHED:
        return None
    return _spans(emissions, ids, steps, best_end[1])


def _spans(
    emissions: Sequence[Sequence[float]],
    ids: Sequence[int],
    steps: Sequence[_Step],
    state: int,
) -> tuple[Span, ...]:
    """Each token's span on the path that ends in *state*, read back through *steps*."""
    frames: list[list[int]] = [[] for _ in ids]
    for frame in range(len(steps) - 1, -1, -1):
        if state % 2:
            frames[state // 2].append(frame)
        low, back = steps[frame]
        state -= back[state - low]
    return tuple(
        Span(
            on[-1],
            on[0] + 1,
            statistics.fmean(math.exp(emissions[frame][token]) for frame in on),
        )
        for token, on in zip(ids, frames, strict=True)
    )


def clarity_lost(
    line_of: Sequence[int],
    free: Sequence[Span],
    held: Sequence[Span],
    leads: dict[int, float],
) -> float:
    """What following the known times cost, against the *free* alignment's own clarity.

    Summed over the lines *free* starts over the slack from their known time, the median
    of *leads* taken out, each line's mean letter score in *free* less its score in
    *held*; then divided by the line count and by the median line score. Below 0 when
    the known times suit those lines better.
    """
    before, after = line_scores(line_of, free), line_scores(line_of, held)
    lead = statistics.median(leads.values())
    apart = [line for line in leads if abs(leads[line] - lead) > START_SLACK_S]
    cost = sum(before[line] - after[line] for line in apart)
    return cost / len(leads) / statistics.median(before.values())


def hold(
    emissions: Sequence[Sequence[float]],
    ids: Sequence[int],
    line_of: Sequence[int],
    starts_ms: Sequence[int],
    vocal: Sequence[float],
    free: Sequence[Span],
    frame_seconds: float,
) -> Held | None:
    """*free*'s text aligned again near its known line times; None when it cannot be.

    *starts_ms* is every line's known start, and *vocal* each frame's vocal level. A
    *free* alignment whose median line score is 0 has no clarity to judge a loss by.
    Starts that leave the letters over `MAX_PLACES` places say too little to follow.
    """
    if statistics.median(line_scores(line_of, free).values()) == 0:
        return None
    leads = _leads(line_of, free, starts_ms, frame_seconds)
    lead = statistics.median(leads.values())
    starts = [start / _MS_PER_SECOND + lead for start in starts_ms]
    silences = _silences(vocal, frame_seconds)
    seconds = len(emissions) * frame_seconds
    allowed = windows(line_of, starts, silences, seconds, frame_seconds)
    if _places(allowed, len(emissions)) > MAX_PLACES:
        return None
    spans = held_path(emissions, ids, allowed)
    if spans is None:
        return None
    return Held(spans, clarity_lost(line_of, free, spans, leads))
