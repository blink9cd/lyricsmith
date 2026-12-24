"""The alignment near known line times: its windows, its best path, and what it costs."""

from __future__ import annotations

import itertools
import math
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as hs

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
import sy_held as sh  # noqa: E402 - import follows the sys.path bootstrap above
from sy_lines import Span  # noqa: E402 - import follows the sys.path bootstrap above
from sy_text import BLANK, NO_LINE, SEPARATOR  # noqa: E402 - follows the bootstrap above

settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")
#: The invented model's labels: the blank, the separator, and three letters.
LABEL_COUNT = 5
#: A frame's probability for the label it holds; the others share the rest.
CLEAR = 0.9
#: Half a second a frame, so the one-second slack is two frames.
FRAME_S = 0.5
FRAMES = 60
LOUD, QUIET = 1.0, 0.001
#: Three lines of two letters, each sung on its own frame, a separator between lines.
IDS = (2, 3, SEPARATOR, 4, 2, SEPARATOR, 3, 4)
LINE_OF = (0, 0, NO_LINE, 1, 1, NO_LINE, 2, 2)
SUNG = (10, 12, 14, 30, 32, 34, 50, 52)
#: Each line's known start in milliseconds, all two seconds ahead of the voice.
STARTS_MS = (3000, 13000, 23000)
#: Two lines, the first with a word after its first letter.
TWO_LINES = (0, 0, NO_LINE, 1, 1)
Rows = list[list[float]]


class CountedStarts(list[float]):
    """Line starts that count each one read by its place, or copied in a slice."""

    read = 0

    def __getitem__(self, at: Any) -> Any:
        """The start or starts at *at*, counted."""
        found = super().__getitem__(at)
        self.read += len(found) if isinstance(at, slice) else 1
        return found


def rows(placed: dict[int, int], frames: int = FRAMES) -> Rows:
    """Log-probabilities clear on *placed*'s label at its frame, on the blank elsewhere."""
    other = math.log((1 - CLEAR) / (LABEL_COUNT - 1))
    return [
        [
            math.log(CLEAR) if label == placed.get(frame, BLANK) else other
            for label in range(LABEL_COUNT)
        ]
        for frame in range(frames)
    ]


def singing() -> Rows:
    """The emissions of `IDS` sung at `SUNG`."""
    return rows(dict(zip(SUNG, IDS, strict=True)))


def spans_at(frames: Sequence[int], scores: Sequence[float]) -> tuple[Span, ...]:
    """A one-frame span at each of *frames*."""
    return tuple(
        Span(at, at + 1, score) for at, score in zip(frames, scores, strict=True)
    )


def runs(path: Sequence[int]) -> list[tuple[int, int, int]]:
    """Each run of one letter in *path*: its label, its first frame, and its last."""
    found: list[tuple[int, int, int]] = []
    frame = 0
    for label, group in itertools.groupby(path):
        length = len(list(group))
        if label != BLANK:
            found.append((label, frame, frame + length - 1))
        frame += length
    return found


def brute_force(
    emissions: Rows, ids: Sequence[int], allowed: Sequence[sh.Window]
) -> float | None:
    """The best score of any labeling that spells *ids* inside its windows, or None."""
    best: float | None = None
    for path in itertools.product(range(LABEL_COUNT), repeat=len(emissions)):
        spelled = runs(path)
        if [label for label, _, _ in spelled] != list(ids):
            continue
        if all(
            low <= first and last <= high
            for (_, first, last), (low, high) in zip(spelled, allowed, strict=True)
        ):
            score = sum(row[label] for row, label in zip(emissions, path, strict=True))
            best = score if best is None else max(best, score)
    return best


def path_score(emissions: Rows, ids: Sequence[int], spans: Sequence[Span]) -> float:
    """The score of the path *spans* describe: each letter on its span, else the blank."""
    labels = [BLANK] * len(emissions)
    for token, span in zip(ids, spans, strict=True):
        labels[span.start : span.end] = [token] * (span.end - span.start)
    return sum(row[label] for row, label in zip(emissions, labels, strict=True))


def _scores(draw: hs.DrawFn, frames: int) -> Rows:
    """*frames* frames of any scores."""
    score = hs.floats(-10.0, 0.0)
    row = hs.lists(score, min_size=LABEL_COUNT, max_size=LABEL_COUNT)
    return draw(hs.lists(row, min_size=frames, max_size=frames))


@hs.composite
def _fitting(draw: hs.DrawFn) -> tuple[Rows, list[int], list[sh.Window]]:
    """A few frames of scores, and tokens with windows close around one labeling's runs.

    So a path nearly always fits, and the best one often needs a window's last frame.
    """
    label = hs.integers(0, 3)
    path = draw(hs.lists(label, min_size=1, max_size=5).filter(any))
    slack = hs.integers(0, 1)
    spelled = runs(path)
    allowed = [(low - draw(slack), high + draw(slack)) for _, low, high in spelled]
    return _scores(draw, len(path)), [token for token, _, _ in spelled], allowed


@hs.composite
def _problem(draw: hs.DrawFn) -> tuple[Rows, list[int], list[sh.Window]]:
    """A few frames of scores, a few tokens, and any window for each."""
    emissions = _scores(draw, draw(hs.integers(0, 5)))
    ids = draw(hs.lists(hs.integers(1, 3), min_size=1, max_size=3))
    edges = hs.tuples(hs.integers(-1, 3), hs.integers(1, 6))
    allowed = draw(hs.lists(edges, min_size=len(ids), max_size=len(ids)))
    return emissions, ids, allowed


class HeldPathTest(sy_cases.IsolatedCase):
    @settings(max_examples=200)
    @given(_fitting() | _problem())
    def test_fuzz_held_path(
        self, problem: tuple[Rows, list[int], list[sh.Window]]
    ) -> None:
        # Against every labeling there is: the same best score, or none for both.
        emissions, ids, allowed = problem
        best = brute_force(emissions, ids, allowed)
        spans = sh.held_path(emissions, ids, allowed)
        if spans is None or best is None:
            self.assertEqual((spans, best), (None, None))
            return
        self.assertAlmostEqual(path_score(emissions, ids, spans), best)
        for span, (low, high) in zip(spans, allowed, strict=True):
            self.assertLessEqual(low, span.start)
            self.assertLessEqual(span.end - 1, high)

    def test_a_letter_clear_outside_its_window_is_placed_inside_it(self) -> None:
        emissions = rows({1: 2, 6: 2}, 8)
        spans = sh.held_path(emissions, (2,), ((4, 7),))
        assert spans is not None
        self.assertEqual([(span.start, span.end) for span in spans], [(6, 7)])
        self.assertAlmostEqual(spans[0].score, CLEAR)

    def test_a_spans_score_is_the_mean_probability_over_its_frames(self) -> None:
        emissions = rows({2: 2, 3: 2}, 6)
        emissions[3][2] = math.log(0.7)
        spans = sh.held_path(emissions, (2,), ((0, 5),))
        assert spans is not None
        self.assertEqual((spans[0].start, spans[0].end), (2, 4))
        self.assertAlmostEqual(spans[0].score, (CLEAR + 0.7) / 2)

    def test_an_empty_window_has_no_path(self) -> None:
        self.assertIsNone(sh.held_path(rows({}, 8), (2, 3), ((0, 7), (5, 4))))

    def test_a_window_past_the_last_frame_has_no_path(self) -> None:
        self.assertIsNone(sh.held_path(rows({}, 8), (2, 3), ((0, 7), (8, 12))))

    def test_more_letters_than_frames_have_no_path(self) -> None:
        whole = ((0, 9),) * 3
        self.assertIsNone(sh.held_path(rows({}, 2), (2, 3, 4), whole))
        self.assertIsNotNone(sh.held_path(rows({}, 3), (2, 3, 4), whole))

    def test_a_repeated_letter_needs_a_blank_between(self) -> None:
        self.assertIsNone(sh.held_path(rows({}, 8), (2, 2), ((3, 4), (3, 4))))
        spans = sh.held_path(rows({}, 8), (2, 2), ((3, 5), (3, 5)))
        assert spans is not None
        self.assertEqual([span.start for span in spans], [3, 5])


class WindowsTest(sy_cases.IsolatedCase):
    def windows(
        self,
        starts: Sequence[float],
        silences: Sequence[float] = (),
        line_of: Sequence[int] = TWO_LINES,
    ) -> list[sh.Window]:
        """The windows on a 20-second track of half-second frames."""
        return sh.windows(line_of, starts, silences, 20.0, FRAME_S)

    def test_each_letter_goes_by_its_line_and_a_separator_by_the_one_before(
        self,
    ) -> None:
        # First letters: a second either way of 5 s and 10 s. The rest run to a second
        # past the next line's start, and the last line's to a second past the end.
        self.assertEqual(
            self.windows((5.0, 10.0)), [(8, 12), (8, 22), (8, 22), (18, 22), (18, 42)]
        )

    def test_a_frame_partly_outside_the_slack_is_outside(self) -> None:
        first, *_ = self.windows((5.1, 10.0))
        self.assertEqual(first, (9, 12))

    def test_two_lines_sharing_a_stamp_both_run_to_the_next_later_one(self) -> None:
        line_of = (0, 0, NO_LINE, 1, 1, NO_LINE, 2)
        found = self.windows((5.0, 5.0, 10.0), line_of=line_of)
        self.assertEqual((found[1], found[4]), ((8, 22), (8, 22)))

    def test_an_empty_stamped_line_ends_the_line_before_it(self) -> None:
        found = self.windows((5.0, 8.0, 12.0), line_of=(0, 0, NO_LINE, 2, 2))
        self.assertEqual(found[1:4], [(8, 18), (8, 18), (22, 26)])

    def test_a_silence_in_a_lines_range_ends_it_but_not_its_first_letter(self) -> None:
        found = self.windows((5.0, 10.0), silences=(7.0, 9.0))
        self.assertEqual(found[:3], [(8, 12), (8, 14), (8, 14)])

    def test_a_silence_before_or_after_a_lines_range_leaves_it_alone(self) -> None:
        # 6 s ends the first letter's window, and 11 s the line's own.
        found = self.windows((5.0, 10.0), silences=(2.0, 6.0, 11.0))
        self.assertEqual(found[1], (8, 22))

    @given(hs.lists(hs.integers(0, 12), min_size=1, max_size=12))
    def test_each_line_runs_to_the_first_later_start(self, times: list[int]) -> None:
        # Against the plain search, in any order and with ties.
        starts = [float(time) for time in times]
        lines = range(len(starts))
        found = self.windows(starts, line_of=[line for line in lines for _ in "ab"])
        for line in lines:
            later = (known for known in starts[line + 1 :] if known > starts[line])
            end = next(later, 20.0) + sh.START_SLACK_S
            self.assertEqual(found[2 * line + 1][1], int(end / FRAME_S))

    def test_many_lines_sharing_a_stamp_are_not_searched_again_for_each(self) -> None:
        starts = CountedStarts([5.0] * 500)
        self.windows(starts, line_of=range(500))
        self.assertLessEqual(starts.read, 5 * len(starts))


class PlacesTest(sy_cases.IsolatedCase):
    """The bound on the work a track's windows ask for."""

    def test_each_window_counts_its_frames_on_the_track(self) -> None:
        # Cut at both ends, whole, empty, and past the last frame.
        allowed = ((-3, 4), (2, 90), (3, 5), (5, 4), (70, 80), (-9, -2))
        self.assertEqual(sh._places(allowed, 10), 5 + 8 + 3)

    def test_an_hours_text_on_one_stamp_is_not_tried(self) -> None:
        letters, frames = 400, 180_000
        free = spans_at(range(letters), (CLEAR,) * letters)
        never = mock.Mock(side_effect=AssertionError("aligned"))
        with mock.patch.object(sh, "held_path", never):
            held = sh.hold(
                [[-1.0] * LABEL_COUNT] * frames,
                (2, 3) * (letters // 2),
                [at // 10 for at in range(letters)],
                (0,) * (letters // 10),
                (LOUD,) * frames,
                free,
                0.02,
            )
        self.assertIsNone(held)

    def test_a_track_at_the_bound_is_tried(self) -> None:
        free = spans_at(SUNG, (CLEAR,) * len(IDS))
        starts = [start / 1000 + 2.0 for start in STARTS_MS]
        allowed = sh.windows(LINE_OF, starts, (), FRAMES * FRAME_S, FRAME_S)
        needed = sh._places(allowed, FRAMES)
        for most, tried in ((needed, True), (needed - 1, False)):
            with (
                self.subTest(tried=tried),
                mock.patch.object(sh, "MAX_PLACES", most),
            ):
                held = sh.hold(
                    singing(), IDS, LINE_OF, STARTS_MS, (LOUD,) * FRAMES, free, FRAME_S
                )
                self.assertIs(held is not None, tried)


class SilencesTest(sy_cases.IsolatedCase):
    def silences(self, *stretches: tuple[float, int]) -> list[float]:
        """The silences of a vocal at each level for its count of half-second frames."""
        vocal = [level for level, frames in stretches for _ in range(frames)]
        return sh._silences(vocal, FRAME_S)

    def test_exactly_three_seconds_is_a_silence_and_less_is_not(self) -> None:
        self.assertEqual(self.silences((LOUD, 2), (QUIET, 6), (LOUD, 1)), [1.0])
        self.assertEqual(self.silences((LOUD, 2), (QUIET, 5), (LOUD, 1)), [])

    def test_a_silence_may_run_to_the_tracks_end(self) -> None:
        self.assertEqual(self.silences((LOUD, 4), (QUIET, 6)), [2.0])

    def test_each_silence_is_found(self) -> None:
        found = self.silences((QUIET, 6), (LOUD, 1), (QUIET, 7), (LOUD, 1))
        self.assertEqual(found, [0.0, 3.5])

    def test_silence_is_under_fifty_decibels(self) -> None:
        self.assertEqual(self.silences((0.0031, 6)), [0.0])
        self.assertEqual(self.silences((0.0032, 6)), [])


class ClarityLostTest(sy_cases.IsolatedCase):
    def lost(self, held_score: float, leads: dict[int, float]) -> float:
        """The clarity lost when line 1 goes from 0.5 to *held_score*, the rest at 0.5."""
        return self.lost_between((0.5, 0.5, 0.5), (0.5, held_score, 0.5), leads)

    def lost_between(
        self,
        before: tuple[float, float, float],
        after: tuple[float, float, float],
        leads: dict[int, float],
    ) -> float:
        """The clarity lost by three one-letter lines scoring *before*, then *after*."""
        lines = (0, 1, 2)
        free, held = spans_at(lines, before), spans_at(lines, after)
        return sh.clarity_lost(lines, free, held, leads)

    def test_one_wrong_time_does_not_put_the_other_lines_apart(self) -> None:
        # The median lead is 2 s; the mean, 3.7 s, would count lines 0 and 2 as well.
        lost = self.lost_between((0.5,) * 3, (0.2,) * 3, {0: 2.0, 1: 7.0, 2: 2.0})
        self.assertAlmostEqual(lost, 0.2)

    def test_the_cost_is_against_the_median_line_score(self) -> None:
        # The median line score is 0.8; the mean is 0.6.
        scores = (0.8, 0.8, 0.2)
        lost = self.lost_between(scores, (0.8, 0.2, 0.2), {0: 2.0, 1: 7.0, 2: 2.0})
        self.assertAlmostEqual(lost, 0.25)

    def test_no_line_apart_costs_nothing(self) -> None:
        # Line 1 is the slack itself from the median lead, so it still agrees.
        self.assertEqual(self.lost(0.2, {0: 2.0, 1: 3.0, 2: 2.0}), 0.0)

    def test_wrong_times_cost_clarity(self) -> None:
        self.assertAlmostEqual(self.lost(0.2, {0: 2.0, 1: 7.0, 2: 2.0}), 0.2)

    def test_times_better_than_a_stuck_alignment_cost_less_than_nothing(self) -> None:
        self.assertAlmostEqual(self.lost(0.8, {0: 2.0, 1: -7.0, 2: 2.0}), -0.2)


class HoldTest(sy_cases.IsolatedCase):
    def hold(
        self,
        free: Sequence[Span],
        starts_ms: Sequence[int] = STARTS_MS,
        emissions: Rows | None = None,
        vocal: Sequence[float] = (LOUD,) * FRAMES,
    ) -> sh.Held | None:
        """`hold` on the three invented lines."""
        found = singing() if emissions is None else emissions
        return sh.hold(found, IDS, LINE_OF, starts_ms, vocal, free, FRAME_S)

    def test_a_constant_lead_is_taken_out(self) -> None:
        held = self.hold(spans_at(SUNG, (CLEAR,) * len(IDS)))
        assert held is not None
        self.assertEqual(tuple(span.start for span in held.spans), SUNG)
        self.assertEqual(held.lost, 0.0)

    def test_a_wrong_line_time_costs_more_than_the_bar(self) -> None:
        free = spans_at(SUNG, (CLEAR,) * len(IDS))
        held = self.hold(free, (3000, 18000, 23000))
        assert held is not None
        self.assertGreaterEqual(held.spans[3].start, 38)
        self.assertGreater(held.lost, sh.LOST_MAX)

    def test_a_line_the_free_alignment_stuck_is_put_right(self) -> None:
        stuck = (10, 12, 14, 16, 18, 34, 50, 52)
        scores = (CLEAR, CLEAR, CLEAR, 0.1, 0.1, CLEAR, CLEAR, CLEAR)
        held = self.hold(spans_at(stuck, scores))
        assert held is not None
        self.assertEqual(tuple(span.start for span in held.spans), SUNG)
        self.assertLess(held.lost, 0.0)

    def test_a_line_is_not_carried_across_a_silence(self) -> None:
        # Line 0's second letter is clear only past a silence from frame 16 to 27.
        moved = (10, 28, 29, *SUNG[3:])
        emissions = rows(dict(zip(moved, IDS, strict=True)))
        free = spans_at(moved, (CLEAR,) * len(IDS))
        carried = self.hold(free, emissions=emissions)
        vocal = [QUIET if 16 <= frame < 28 else LOUD for frame in range(FRAMES)]
        held = self.hold(free, emissions=emissions, vocal=vocal)
        assert carried is not None and held is not None
        self.assertEqual(carried.spans[1].start, 28)
        self.assertLessEqual(held.spans[1].end, 17)

    def test_line_times_no_path_fits_are_none(self) -> None:
        free = spans_at(SUNG, (CLEAR,) * len(IDS))
        self.assertIsNone(self.hold(free, (3000, 13000, 90000)))

    def test_a_free_alignment_of_no_clarity_cannot_be_judged(self) -> None:
        # Two of the three lines at 0 put the median line score at 0.
        scores = (CLEAR, CLEAR, CLEAR, 0.0, 0.0, CLEAR, 0.0, 0.0)
        self.assertIsNone(self.hold(spans_at(SUNG, scores)))
