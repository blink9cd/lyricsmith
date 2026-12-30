"""The expansion's alignment: which text line each stretch of a transcript sings, in order.

`heard_sequence` aligns a track's plain vocal transcript (the hearing log's) to its
text, as a whole. Whether a chorus heard again is a repeat or the text's own later copy
depends on whether the lines between are heard later, so no walk deciding each match
from the words heard so far can tell; an alignment over the whole transcript can.

**The candidates.** Both sides are read as the hearing reads words
(`lyrics_heard.line_words`, `lyrics_heard.heard_words`): letters and apostrophes,
upper-cased, a section header or a bracketed ``[Music]`` giving none. Only a line of at
least `MIN_LINE_WORDS` words is matched, so a looped short phrase or a shouted "hey"
is never heard. At each transcript word, each such line is compared with the stretch
starting there of the line's length, one word fewer or one more (a word whisper dropped
or added), joined by spaces, by `difflib.SequenceMatcher` (``autojunk`` off: lyrics
repeat letters by design); each at the threshold or over is a candidate. They are all
found once, before the alignment.

**The path.** A path walks the transcript left to right. At each word it skips the
word (whisper noise, a short line: no cost) or takes a candidate starting there, then
goes on past the candidate's stretch, so matches never overlap. It carries the text
pointer (the furthest matchable line reached) and the last line heard. Its score, in
whole points so that equal paths tie exactly:

- each match gains `WORD_GAIN` for each word heard, times its ratio, so a match always
  beats skipping its words; the words heard are the fewer of the line's and the
  stretch's, so a longer line, or a stretch a word longer, earns no more for the same
  transcript words, and a longer near twin further on cannot outbid a line sung again;
- a line past the pointer moves it forward, at `SKIP_COST` for each matchable line
  strictly between left unheard there;
- a line at or before the pointer is a repeat: `JUMP_COST` to start one, nothing to go
  on with one (the line is the next matchable line after the last heard);
- at the end, `SKIP_COST` for each matchable line after the pointer never reached.

The best-scoring path is the heard sequence; on equal scores the one with more lines
heard forward wins, then the first found (earlier ends, earlier lines). So a chorus
heard again is the text's later copy when the verse between it and the first is never
heard (the repeat would leave that verse unheard twice over), and a repeat when the
verse is heard after it.

**Speed.** A state is the pointer and the last line heard, and only its best path is
kept; each candidate is weighed against every pointer once, so the work grows with the
candidates times the matchable lines, not with the paths.

Pure: nothing here reads a file.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from difflib import SequenceMatcher
from typing import Final, NamedTuple

import sweep_located  # noqa: F401 - puts album and the libraries on sys.path
from lyrics_heard import WORD_LETTERS, heard_words, line_words

#: The fewest words a text line holds to be matched: a shorter phrase looped by whisper,
#: or a shout, would copy lines never sung again.
MIN_LINE_WORDS: Final = 4
#: The similarity at which a stretch of transcript is the line: the closer check of the
#: repeat survey's list, which found the tracks worth expanding, used it.
MATCH_THRESHOLD: Final = 0.75
#: The points a match gains for each word it hears at ratio 1. Large beside the costs,
#: so a much closer match outweighs them; small enough that a letter's difference does
#: not (a six-word line a letter from its twin loses about 0.016 of ratio, 10 points).
WORD_GAIN: Final = 100
#: The points lost for each matchable line a path passes without hearing it, forward or
#: at the end: the cost that makes a chorus heard past a missed verse the text's own copy.
SKIP_COST: Final = 10
#: The points lost to start a repeat: going on with one is free, so a block sung again
#: pays once. More than a skip, so a reading that hears a line forward wins.
JUMP_COST: Final = 20
#: How many words a stretch may differ from its line's length, either way.
_SLACK: Final = 1
#: Every character joined words hold: the letters a word keeps, and the space.
_ALPHABET: Final = (*sorted(WORD_LETTERS), " ")


class _Line(NamedTuple):
    """One matchable text line: its index as *number*, its length in words, its matcher.

    *counts* and *size* are its joined words' letters counted and their length, for the
    cheap bound on a ratio.
    """

    number: int
    length: int
    matcher: SequenceMatcher[str]
    counts: tuple[int, ...]
    size: int


class _Stretch(NamedTuple):
    """A stretch of transcript: its words joined, their letters counted."""

    text: str
    counts: tuple[int, ...]


class _Candidate(NamedTuple):
    """A stretch of transcript matched to a line: where it ends, the line, the gain.

    *ordinal* is the line's place among the matchable lines, which the pointer counts.
    """

    end: int
    ordinal: int
    gain: int


class _Step(NamedTuple):
    """A path's lines heard, latest first: the line's index, then the steps before it."""

    number: int
    before: _Step | None


class _State(NamedTuple):
    """The best path to a state so far: its score, its lines heard forward, its steps."""

    score: int
    forward: int
    steps: _Step | None


#: A state reached once a candidate's stretch ends: the pointer, the last line, its path.
_Reached = tuple[int, int, _State]


def _matchable(lines: Sequence[str]) -> tuple[_Line, ...]:
    """Each line of at least `MIN_LINE_WORDS` words, its joined words as the fixed side."""
    found = []
    for index, line in enumerate(lines):
        words = line_words(line)
        if len(words) >= MIN_LINE_WORDS:
            joined = " ".join(words)
            # The line is the second sequence, whose index the matcher builds once.
            matcher = SequenceMatcher(None, "", joined, autojunk=False)
            found.append(
                _Line(index, len(words), matcher, _counts(joined), len(joined))
            )
    return tuple(found)


def _counts(text: str) -> tuple[int, ...]:
    """How many of each `_ALPHABET` character *text* holds, in its order."""
    return tuple(map(text.count, _ALPHABET))


def _ratio(line: _Line, stretch: _Stretch, threshold: float) -> float:
    """*stretch*'s similarity to *line*, 0 when its cheap upper bounds rule it out.

    The bounds are `SequenceMatcher`'s ``real_quick_ratio`` and ``quick_ratio``, worked
    from counts made once per line and once per stretch rather than on every pair: the
    candidates weigh every stretch against every line, so the pairs are most of the work.
    """
    total = len(stretch.text) + line.size
    if 2.0 * min(len(stretch.text), line.size) / total < threshold:
        return 0.0
    shared = sum(map(min, stretch.counts, line.counts))
    if 2.0 * shared / total < threshold:
        return 0.0
    line.matcher.set_seq1(stretch.text)
    return line.matcher.ratio()


class _Stretches:
    """The stretches of a transcript starting at one word, each made once."""

    def __init__(self, words: Sequence[str], start: int) -> None:
        """The stretches of *words* starting at *start*."""
        self.words = words
        self.start = start
        self.made: dict[int, _Stretch] = {}

    def end(self, length: int) -> int:
        """Where the stretch of *length* words ends; the transcript's end cuts it short."""
        return min(self.start + length, len(self.words))

    def at(self, end: int) -> _Stretch:
        """The stretch ending at *end*."""
        if end not in self.made:
            text = " ".join(self.words[self.start : end])
            self.made[end] = _Stretch(text, _counts(text))
        return self.made[end]


def _line_candidates(
    stretches: _Stretches, ordinal: int, line: _Line, threshold: float
) -> list[_Candidate]:
    """The stretches at one word that *line* matches at *threshold* or over.

    The line's own length is tried first, so it wins a tie; a stretch the transcript's
    end cuts short is tried once.
    """
    found: list[_Candidate] = []
    tried: set[int] = set()
    for length in (line.length, line.length - _SLACK, line.length + _SLACK):
        end = stretches.end(length)
        if end in tried:
            continue
        tried.add(end)
        ratio = _ratio(line, stretches.at(end), threshold)
        if ratio >= threshold:
            # The words heard: the fewer of the line's and the stretch's, so a
            # longer line, or a stretch a word longer, earns no more for them.
            heard = min(line.length, end - stretches.start)
            found.append(_Candidate(end, ordinal, round(WORD_GAIN * heard * ratio)))
    return found


def _candidates(
    words: Sequence[str], lines: Sequence[_Line], threshold: float
) -> list[list[_Candidate]]:
    """Every candidate, listed by the word it starts at, in the order of the lines."""
    found = []
    for start in range(len(words)):
        stretches = _Stretches(words, start)
        found.append(
            [
                candidate
                for ordinal, line in enumerate(lines)
                for candidate in _line_candidates(stretches, ordinal, line, threshold)
            ]
        )
    return found


def _better(state: _State, than: _State | None) -> bool:
    """True when *state* outscores *than*, or ties it with more lines heard forward."""
    return than is None or (state.score, state.forward) > (than.score, than.forward)


def _going_on_wins(going: _State, held: _State) -> bool:
    """True when going on with a repeat (*going*) is no worse than starting one.

    Starting one from *held* pays `JUMP_COST`, so the two come to equal points when
    *going* scores that much less; then more lines heard forward wins, as in `_better`.
    """
    return (going.score + JUMP_COST, going.forward) >= (held.score, held.forward)


class _Table:
    """The best path to each state (pointer, last line) among the stretches ended so far.

    Both are matchable-line places, ``-1`` for none yet; each is stored one higher.
    """

    def __init__(self, size: int) -> None:
        """A table for *size* matchable lines, holding only the empty path."""
        self.size = size
        self.rows: list[list[_State | None]] = [
            [None] * (size + 1) for _ in range(size + 1)
        ]
        #: The best path at each pointer, whatever its last line.
        self.at: list[_State | None] = [None] * (size + 1)
        self.merge([(-1, -1, _State(0, 0, None))])

    def merge(self, reached: Iterable[_Reached]) -> None:
        """Keep each state reached where it beats the path already held."""
        for pointer, last, state in reached:
            if _better(state, self.rows[pointer + 1][last + 1]):
                self.rows[pointer + 1][last + 1] = state
            if _better(state, self.at[pointer + 1]):
                self.at[pointer + 1] = state

    def forward(self, candidate: _Candidate, number: int) -> _Reached:
        """The best path hearing *candidate* past the pointer, which it moves there."""
        target = candidate.ordinal
        best: _State | None = None
        for pointer in range(-1, target):
            held = self.at[pointer + 1]
            if held is None:
                continue
            score = held.score - SKIP_COST * (target - pointer - 1) + candidate.gain
            state = _State(score, held.forward + 1, _Step(number, held.steps))
            if _better(state, best):
                best = state
        # The empty path, at pointer -1, is always held, so a best exists.
        assert best is not None
        return (target, target, best)

    def repeats(self, candidate: _Candidate, number: int) -> list[_Reached]:
        """The best path hearing *candidate* again, at each pointer at or past it."""
        target = candidate.ordinal
        found: list[_Reached] = []
        for pointer in range(target, self.size):
            held = self.at[pointer + 1]
            if held is None:
                continue
            # Going on with a repeat: the line heard last is the one before it.
            going = self.rows[pointer + 1][target]
            if going is not None and _going_on_wins(going, held):
                held, cost = going, 0
            else:
                cost = JUMP_COST
            state = _State(
                held.score - cost + candidate.gain,
                held.forward,
                _Step(number, held.steps),
            )
            found.append((pointer, target, state))
        return found

    def finish(self) -> _State:
        """The best whole path: each path pays for the lines after its pointer."""
        best: _State | None = None
        for pointer in range(-1, self.size):
            for held in self.rows[pointer + 1]:
                if held is None:
                    continue
                left = self.size - 1 - pointer
                state = held._replace(score=held.score - SKIP_COST * left)
                if _better(state, best):
                    best = state
        # The empty path is always held, so a best exists.
        assert best is not None
        return best


def _numbers(steps: _Step | None) -> tuple[int, ...]:
    """The line indexes of *steps*, earliest first."""
    found: list[int] = []
    while steps is not None:
        found.append(steps.number)
        steps = steps.before
    return tuple(reversed(found))


#: The most matchable lines `heard_sequence` allocates its quadratic DP table for.
MAX_MATCHABLE_LINES: Final = 1_000
#: The most transcript words `heard_sequence` aligns before refusing as too large.
MAX_TRANSCRIPT_WORDS: Final = 20_000


class AlignmentTooLargeError(ValueError):
    """Raised when a track's text or transcript exceeds the DP alignment bounds."""


def heard_sequence(
    lines: Sequence[str], transcript: str, threshold: float = MATCH_THRESHOLD
) -> tuple[int, ...]:
    """The index of each text line *transcript* sings, in the order heard.

    Raises `AlignmentTooLargeError` when *lines* or *transcript* exceed
    `MAX_MATCHABLE_LINES` or `MAX_TRANSCRIPT_WORDS`.
    """
    words = heard_words(transcript)
    if len(words) > MAX_TRANSCRIPT_WORDS:
        raise AlignmentTooLargeError(
            f"transcript has {len(words)} words (limit {MAX_TRANSCRIPT_WORDS})"
        )
    matchable = _matchable(lines)
    if len(matchable) > MAX_MATCHABLE_LINES:
        raise AlignmentTooLargeError(
            f"text has {len(matchable)} matchable lines (limit {MAX_MATCHABLE_LINES})"
        )
    table = _Table(len(matchable))
    pending: defaultdict[int, list[_Reached]] = defaultdict(list)
    for start, candidates in enumerate(_candidates(words, matchable, threshold)):
        # Every path whose last stretch ended here may go on from this word.
        table.merge(pending.pop(start, ()))
        for candidate in candidates:
            number = matchable[candidate.ordinal].number
            pending[candidate.end].append(table.forward(candidate, number))
            pending[candidate.end].extend(table.repeats(candidate, number))
    table.merge(pending.pop(len(words), ()))
    return _numbers(table.finish().steps)
