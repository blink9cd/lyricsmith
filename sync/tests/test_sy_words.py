"""Word times from letter spans: which letters are whose, the ends, and any input."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
from hypothesis import HealthCheck, given, settings  # noqa: E402 - follows the bootstrap above
from hypothesis import strategies as hs  # noqa: E402 - follows the bootstrap above
from lyrics_heard import line_words  # noqa: E402 - follows the bootstrap above
import sy_words as sw  # noqa: E402 - import follows the sys.path bootstrap above
from sy_lines import Span  # noqa: E402 - import follows the sys.path bootstrap above
from sy_text import tokenize  # noqa: E402 - import follows the sys.path bootstrap above

settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

FRAME_S = 0.02
#: Pieces that make headers, joined words, folded halves and plain text likely.
PIECE = hs.one_of(
    hs.sampled_from(["la", "don´t", "1999", "&", "[x2]", "[Chorus]", "café", "'", ""]),
    hs.text(max_size=6),
)
LINES = hs.lists(hs.lists(PIECE, max_size=5).map(" ".join), max_size=5)


def spans_for(lines: list[str], *, width: int = 1, gap: int = 0) -> list[Span]:
    """One span a token of *lines*, each *width* frames, *gap* frames between them."""
    count = len(tokenize(lines).ids)
    step = width + gap
    return [Span(i * step, i * step + width, 0.9) for i in range(count)]


def texts(lines: list[str]) -> list[list[str]]:
    """The words `word_times` gives *lines*, by line."""
    timed = sw.word_times(lines, spans_for(lines), FRAME_S)
    return [[word.text for word in line] for line in timed]


class WhoseLettersTest(sy_cases.IsolatedCase):
    def test_a_word_runs_from_its_first_letter_to_its_padded_last(self) -> None:
        # H I | Y O U : tokens 0 1, a separator 2, tokens 3 4 5, 10 frames apart.
        spans = spans_for(["hi you"], gap=9)
        self.assertEqual(
            sw.word_times(["hi you"], spans, FRAME_S),
            ((sw.Word("hi", 0, 320), sw.Word("you", 600, 1120)),),
        )

    def test_an_end_stops_at_the_next_words_start_on_the_next_line_too(self) -> None:
        first, second = sw.word_times(["hi", "you"], spans_for(["hi", "you"]), FRAME_S)
        self.assertEqual(first, (sw.Word("hi", 0, 60),))
        self.assertEqual(second[0].start_ms, 60)

    def test_a_word_keeps_one_frame_when_the_next_starts_on_its_own(self) -> None:
        spans = [Span(3, 4, 0.9), Span(3, 3, 0.9), Span(3, 4, 0.9)]
        self.assertEqual(
            sw.word_times(["a b"], spans, FRAME_S),
            ((sw.Word("a", 60, 80), sw.Word("b", 60, 180)),),
        )

    def test_a_word_with_no_letters_joins_the_one_before(self) -> None:
        self.assertEqual(texts(["back in 1999 & on"]), [["back", "in 1999 &", "on"]])

    def test_at_a_lines_start_it_joins_the_one_after(self) -> None:
        self.assertEqual(texts(["la", "& 99 red"]), [["la"], ["& 99 red"]])

    def test_a_word_folding_into_two_keeps_both_halves(self) -> None:
        self.assertEqual(line_words("don´t"), ["DON", "T"])
        spans = spans_for(["don´t go"])
        ((word, after),) = sw.word_times(["don´t go"], spans, FRAME_S)
        # D O N | T is five tokens, then the separator before "go".
        self.assertEqual((word, after.start_ms), (sw.Word("don´t", 0, 120), 120))

    def test_a_bracketed_word_inside_a_line_is_a_word(self) -> None:
        self.assertEqual(texts(["la la [x2]"]), [["la", "la", "[x2]"]])

    def test_a_line_with_nothing_to_align_is_left_out(self) -> None:
        self.assertEqual(texts(["[Chorus]", "la", "", "1999", "lo"]), [["la"], ["lo"]])
        self.assertEqual(texts(["[Chorus]"]), [])

    def test_spans_of_another_text_are_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "1 spans"):
            sw.word_times(["la"], [Span(0, 1, 0.9)], FRAME_S)


class AnyInputTest(sy_cases.IsolatedCase):
    @given(LINES, hs.integers(1, 4), hs.integers(0, 9), hs.floats(0.01, 0.05))
    def test_fuzz_word_times(
        self, lines: list[str], width: int, gap: int, seconds: float
    ) -> None:
        timed = sw.word_times(lines, spans_for(lines, width=width, gap=gap), seconds)
        sung = [line.split() for line in lines if line_words(line)]
        self.assertEqual([" ".join(w.text for w in t).split() for t in timed], sung)
        words = [word for line in timed for word in line]
        for word in words:
            self.assertLess(word.start_ms, word.end_ms)
        for word, after in zip(words, words[1:]):
            self.assertLessEqual(word.end_ms, after.start_ms)
