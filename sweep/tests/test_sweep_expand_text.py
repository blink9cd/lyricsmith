"""The expansion's line matcher: which text lines a transcript sings again, and the copies.

`sweep_expand_text` walks a transcript's words, matches the text's lines of at least
four words fuzzily, and builds the text with each line heard again copied in where it
was heard. Its invariants hold for any text and transcript: the original lines stay in
order, every output line is an original line, and nothing raises. Every lyric here is
invented.
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from collections import Counter
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402, F401 - its bootstrap puts src/ and the album tool on the path
import sweep_expand_text as et  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_fixtures as sf  # noqa: E402 - import follows the sys.path bootstrap above

# Its own profile name, as the other property suites here have. deadline=None: a
# per-example deadline measures machine load, not correctness.
settings.register_profile(
    "sweep_expand_text_properties",
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("sweep_expand_text_properties")

#: An invented song: a header, two verse lines, a short line, a chorus of two lines.
SONG = (
    "[Verse 1]",
    "the copper kettle sings at dawn",
    "while sparrows argue on the wire",
    "oh oh",
    "",
    "[Chorus]",
    "carry me home across the river",
    "carry me down to the silver sea",
)


#: The most seconds a typical invented song may take to align, on a loaded machine:
#: over ten times what it takes on an idle one, so only a real slowdown fails.
ALIGN_SECONDS = 5.0

#: Invented lines for the loop tests: a verse, the line whisper loops on, one after.
LOOP_VERSE = "the copper kettle sings at dawn"
LOOPED = "carry me home across the river"
LOOP_AFTER = "while sparrows argue on the wire"


#: Invented verse, chorus, verse, chorus, the chorus written each time.
CHORUS_SONG = (
    "the copper kettle sings at dawn",
    "carry me home across the river",
    "carry me down to the silver sea",
    "a lantern swings above the door",
    "and every moth knows where it goes",
    "carry me home across the river",
    "carry me down to the silver sea",
    "the paper boats are drifting slow",
    "beneath the bridge of broken stone",
)


#: Twelve different invented lines, each long enough to be matched.
TWELVE = (
    "the copper kettle sings at dawn",
    "while sparrows argue on the wire",
    "a lantern swings above the door",
    "and every moth knows where it goes",
    "the paper boats are drifting slow",
    "beneath the bridge of broken stone",
    "my shadow waits beside the gate",
    "the orchard hums with sleepy bees",
    "we counted stars until the rain",
    "a fiddle plays in someone's yard",
    "the tide forgets the names we wrote",
    "so hold the candle steady now",
)


def sung_lines(lines: tuple[str, ...], *indexes: int) -> str:
    """A transcript singing *lines* at *indexes*, in that order."""
    return "".join(f"{lines[index]}\n" for index in indexes)


def sung(*indexes: int) -> str:
    """A transcript singing `SONG`'s lines at *indexes*, in that order."""
    return "".join(f"{SONG[index]}\n" for index in indexes)


class HeardSequenceTest(sf.IsolatedCase):
    """Which line each stretch of the transcript sings, in the order heard."""

    def test_a_transcript_of_the_text_hears_each_long_line_once(self) -> None:
        heard = et.heard_sequence(SONG, sung(1, 2, 3, 6, 7))
        # The two-word line and the header are never matched.
        self.assertEqual(heard, (1, 2, 6, 7))

    def test_a_chorus_sung_twice_is_heard_twice(self) -> None:
        heard = et.heard_sequence(SONG, sung(1, 2, 6, 7, 6, 7))
        self.assertEqual(heard, (1, 2, 6, 7, 6, 7))

    def test_a_close_mishearing_still_matches(self) -> None:
        misheard = "carry me home across the rivers\n"
        self.assertEqual(et.heard_sequence(SONG, misheard), (6,))

    def test_a_far_mishearing_matches_nothing(self) -> None:
        self.assertEqual(et.heard_sequence(SONG, "marry the foam of a liver\n"), ())

    def test_the_threshold_decides_a_near_match(self) -> None:
        misheard = "carry me home across a liver\n"
        self.assertEqual(et.heard_sequence(SONG, misheard, threshold=0.99), ())
        self.assertEqual(et.heard_sequence(SONG, misheard, threshold=0.75), (6,))

    def test_words_between_lines_are_walked_past(self) -> None:
        transcript = "la la la\n" + sung(6) + "hey\n" + sung(7)
        self.assertEqual(et.heard_sequence(SONG, transcript), (6, 7))

    def test_a_line_written_twice_is_heard_forward_where_the_text_expects_it(
        self,
    ) -> None:
        lines = ("one two three four", "five six seven eight", "one two three four")
        transcript = "one two three four\nfive six seven eight\none two three four\n"
        self.assertEqual(et.heard_sequence(lines, transcript), (0, 1, 2))

    def test_a_line_written_twice_sung_twice_is_heard_at_both_places(
        self,
    ) -> None:
        # Text (L, M, L) sung L L, M never heard: either reading leaves M unheard,
        # so the forward one, which needs no repeat, wins, and nothing is copied.
        lines = ("one two three four", "five six seven eight", "one two three four")
        transcript = "one two three four\n" * 2
        self.assertEqual(et.heard_sequence(lines, transcript), (0, 2))
        self.assertEqual(et.expand_text(lines, transcript), et.Expansion(lines, 0))

    def test_a_line_written_twice_heard_a_third_time_copies_the_first(self) -> None:
        lines = ("one two three four", "five six seven eight", "one two three four")
        transcript = "one two three four\nfive six seven eight\n" + (
            "one two three four\n" * 2
        )
        self.assertEqual(et.heard_sequence(lines, transcript), (0, 1, 2, 0))

    def test_a_chorus_written_twice_with_a_small_difference_is_heard_forward(
        self,
    ) -> None:
        # The second chorus differs by a letter; whisper sings it as the first is
        # written. Within the tolerance, the line after the last heard wins.
        lines = (
            "the copper kettle sings at dawn",
            "carry me home across the river",
            "while sparrows argue on the wire",
            "carry me home across the rivers",
        )
        transcript = "".join(f"{line}\n" for line in lines[:3]) + f"{lines[1]}\n"
        self.assertEqual(et.heard_sequence(lines, transcript), (0, 1, 2, 3))
        self.assertEqual(et.expand_text(lines, transcript).copies, 0)
        self.assertEqual(et.FORWARD_TOLERANCE, 0.05)

    def test_a_line_sung_once_more_is_copied_not_taken_for_a_later_near_twin(
        self,
    ) -> None:
        # Text (v, C, V2, C'), C' a letter from C, sung v, C, C, V2, C': the second C
        # is not the line the text expects next (V2), so the tolerance does not send
        # it ahead to C'; it is C sung again, and copied once.
        lines = (
            "the copper kettle sings at dawn",
            "carry me home across the river",
            "while sparrows argue on the wire",
            "carry me home across the rivers",
        )
        transcript = "".join(f"{lines[at]}\n" for at in (0, 1, 1, 2, 3))
        self.assertEqual(et.heard_sequence(lines, transcript), (0, 1, 1, 2, 3))
        expansion = et.expand_text(lines, transcript)
        self.assertEqual(expansion, et.Expansion((*lines[:2], lines[1], *lines[2:]), 1))

    def test_a_line_sung_once_more_is_copied_not_taken_for_a_later_twin(
        self,
    ) -> None:
        # The same with the chorus written word for word twice: an equal ratio
        # further on is no reason to skip the verse between.
        lines = (
            "the copper kettle sings at dawn",
            "carry me home across the river",
            "while sparrows argue on the wire",
            "carry me home across the river",
        )
        transcript = "".join(f"{lines[at]}\n" for at in (0, 1, 1, 2, 3))
        expansion = et.expand_text(lines, transcript)
        self.assertEqual(expansion, et.Expansion((*lines[:2], lines[1], *lines[2:]), 1))

    def test_a_backward_line_far_closer_than_the_forward_one_is_heard(
        self,
    ) -> None:
        # The last line differs from the first by two words, one more, and the
        # transcript sings the first: the forward match gains only for the words
        # heard, at a far lower ratio, so the first line is heard again.
        lines = (
            "carry me home across the river",
            "while sparrows argue on the wire",
            "carry me home across the silver sea",
        )
        transcript = f"{lines[0]}\n{lines[1]}\n{lines[0]}\n"
        self.assertEqual(et.heard_sequence(lines, transcript, 0.6), (0, 1, 0))

    def test_a_chorus_heard_again_past_a_missed_verse_is_the_texts_own_copy(
        self,
    ) -> None:
        # Text (v, C1, C2, V2a, V2b, C1, C2) sung without the second verse, which
        # whisper missed: the chorus heard again is the text's own later copy, since
        # the verse between is never heard later either.
        lines = CHORUS_SONG[:7]
        transcript = sung_lines(lines, 0, 1, 2, 1, 2)
        self.assertEqual(et.heard_sequence(lines, transcript), (0, 1, 2, 5, 6))
        self.assertEqual(et.expand_text(lines, transcript), et.Expansion(lines, 0))

    def test_a_chorus_sung_once_more_at_the_end_is_copied_there(self) -> None:
        lines = CHORUS_SONG[:7]
        transcript = sung_lines(lines, 0, 1, 2, 3, 4, 5, 6, 5, 6)
        expansion = et.expand_text(lines, transcript)
        self.assertEqual(expansion, et.Expansion((*lines, lines[5], lines[6]), 2))

    def test_a_chorus_sung_once_more_mid_song_is_copied_there(self) -> None:
        # Verse, chorus, verse, chorus, the chorus written each time and sung twice
        # after the first verse: the copies go after the first chorus.
        lines = CHORUS_SONG
        transcript = sung_lines(lines, 0, 1, 2, 1, 2, 3, 4, 5, 6, 7, 8)
        expansion = et.expand_text(lines, transcript)
        self.assertEqual(
            expansion,
            et.Expansion((*lines[:3], lines[1], lines[2], *lines[3:]), 2),
        )

    def test_long_lines_heard_again_out_of_turn_copy_only_those(self) -> None:
        lines = TWELVE
        transcript = sung_lines(lines, *range(12), 2, 10)
        expansion = et.expand_text(lines, transcript)
        self.assertEqual(expansion, et.Expansion((*lines, lines[2], lines[10]), 2))

    def test_a_match_on_the_last_word_ends_the_walk(self) -> None:
        lines = ("one two three four",)
        self.assertEqual(et.heard_sequence(lines, "four\n", threshold=0.2), (0,))

    def test_an_empty_transcript_hears_nothing(self) -> None:
        self.assertEqual(et.heard_sequence(SONG, ""), ())


class ExpandLinesTest(sf.IsolatedCase):
    """The expanded text built from the heard order."""

    def test_nothing_heard_again_leaves_the_text_whole(self) -> None:
        expansion = et.expand_lines(SONG, (1, 2, 6, 7))
        self.assertEqual(expansion, et.Expansion(SONG, 0))

    def test_a_repeated_chorus_is_copied_after_where_it_was_heard(self) -> None:
        expansion = et.expand_lines(SONG, (1, 2, 6, 7, 6, 7))
        self.assertEqual(expansion.copies, 2)
        self.assertEqual(expansion.lines, (*SONG, SONG[6], SONG[7]))

    def test_short_lines_inside_a_copied_block_come_along(self) -> None:
        # Lines 1 and 2 heard again, then line 6: the short line between 2 and 6 is
        # copied too, the blank line and the header aside, and only copies count.
        expansion = et.expand_lines(SONG, (1, 2, 6, 7, 1, 2, 6))
        self.assertEqual(
            expansion.lines,
            (*SONG, SONG[1], SONG[2], SONG[3], SONG[6]),
        )
        self.assertEqual(expansion.copies, 4)

    def test_long_lines_between_two_copies_are_not_filled_in(self) -> None:
        # Twelve long lines sung once, then lines 2 and 10 heard again: the eight
        # between could have been matched and were not, so they were not sung again.
        lines = tuple(f"invented line number {n} of the song" for n in range(12))
        expansion = et.expand_lines(lines, (*range(12), 2, 10))
        self.assertEqual(expansion, et.Expansion((*lines, lines[2], lines[10]), 2))

    def test_a_blank_line_is_never_copied(self) -> None:
        lines = ("one two three four", "", "five six seven eight")
        expansion = et.expand_lines(lines, (0, 2, 0, 2))
        self.assertEqual(expansion, et.Expansion((*lines, lines[0], lines[2]), 2))

    def test_a_copy_heard_before_the_text_ends_is_placed_there(self) -> None:
        expansion = et.expand_lines(SONG, (1, 1, 2))
        self.assertEqual(expansion.lines, (*SONG[:2], SONG[1], *SONG[2:]))
        self.assertEqual(expansion.copies, 1)

    def test_a_forward_jump_emits_the_lines_skipped(self) -> None:
        expansion = et.expand_lines(SONG, (7,))
        self.assertEqual(expansion, et.Expansion(SONG, 0))

    def test_a_backward_pair_copies_only_the_second(self) -> None:
        # Line 6 copied, then line 1: earlier in the text, so no block between.
        expansion = et.expand_lines(SONG, (1, 2, 6, 7, 6, 1))
        self.assertEqual(expansion.lines, (*SONG, SONG[6], SONG[1]))

    def test_a_forward_line_ends_a_copied_block(self) -> None:
        lines = (*SONG, "a brand new closing line here")
        expansion = et.expand_lines(lines, (1, 2, 1, 8, 2))
        self.assertEqual(expansion.lines, (*lines[:3], lines[1], *lines[3:], lines[2]))

    def test_a_header_is_never_copied(self) -> None:
        expansion = et.expand_lines(SONG, (6, 7, 1, 6))
        copied = expansion.lines[len(SONG) :]
        self.assertNotIn("[Chorus]", copied)


class ExpandTextTest(sf.IsolatedCase):
    """The whole expansion from a text and its transcript."""

    def test_a_song_sung_with_its_chorus_twice_gains_the_chorus(self) -> None:
        expansion = et.expand_text(SONG, sung(1, 2, 6, 7, 6, 7))
        self.assertEqual(expansion, et.Expansion((*SONG, SONG[6], SONG[7]), 2))

    def test_a_looped_short_phrase_copies_nothing(self) -> None:
        expansion = et.expand_text(SONG, sung(1, 2) + "oh oh\n" * 20 + sung(6, 7))
        self.assertEqual(expansion.copies, 0)

    def test_a_line_heard_four_times_back_to_back_is_a_loop(self) -> None:
        expansion = et.expand_text(SONG, sung(1, 2, 6, 6, 6, 6, 7))
        self.assertEqual(expansion, et.Expansion(SONG, 0, looped=True))
        self.assertEqual(et.MAX_BACK_TO_BACK, 3)

    def test_a_line_heard_two_or_three_times_in_a_row_is_expanded(self) -> None:
        for times in (2, 3):
            with self.subTest(times=times):
                expansion = et.expand_text(SONG, sung(1, 2, *[6] * times, 7))
                self.assertFalse(expansion.looped)
                self.assertEqual(expansion.copies, times - 1)

    def test_a_loop_on_a_line_the_text_writes_more_than_once_is_a_loop(
        self,
    ) -> None:
        # Each repeat goes to the next written copy, so the indexes heard alternate;
        # the run is counted on the line's words, not its index.
        for copies in (2, 4):
            with self.subTest(copies=copies):
                lines = (LOOP_VERSE, *[LOOPED] * copies, LOOP_AFTER)
                transcript = f"{LOOP_VERSE}\n" + f"{LOOPED}\n" * 12 + f"{LOOP_AFTER}\n"
                expansion = et.expand_text(lines, transcript)
                self.assertEqual(expansion, et.Expansion(lines, 0, looped=True))

    def test_a_loop_on_a_line_with_a_near_twin_is_a_loop(self) -> None:
        # Text (v, C, C', A), C' a letter from C: a loop on C is heard on both,
        # and near twins count as one line.
        near = f"{LOOPED}s"
        lines = (LOOP_VERSE, LOOPED, near, LOOP_AFTER)
        transcript = f"{LOOP_VERSE}\n" + f"{LOOPED}\n" * 12 + f"{LOOP_AFTER}\n"
        expansion = et.expand_text(lines, transcript)
        self.assertEqual(expansion, et.Expansion(lines, 0, looped=True))

    def test_a_line_written_twice_running_and_sung_twice_is_no_loop(self) -> None:
        lines = (LOOP_VERSE, LOOPED, LOOPED, LOOP_AFTER)
        transcript = "".join(f"{line}\n" for line in lines)
        self.assertEqual(et.expand_text(lines, transcript), et.Expansion(lines, 0))

    def test_two_lines_sung_in_turn_many_times_are_no_loop(self) -> None:
        # A two-line chorus sung over and over is real singing, and is expanded.
        lines = (LOOP_VERSE, LOOPED, LOOP_AFTER)
        transcript = f"{LOOP_VERSE}\n" + f"{LOOPED}\n{LOOP_AFTER}\n" * 6
        expansion = et.expand_text(lines, transcript)
        self.assertFalse(expansion.looped)
        self.assertEqual(expansion.copies, 10)

    def test_the_default_threshold_is_the_ruled_one(self) -> None:
        self.assertEqual(et.MATCH_THRESHOLD, 0.75)
        self.assertEqual(et.MIN_LINE_WORDS, 4)


class AlignmentSpeedTest(sf.IsolatedCase):
    """The alignment stays quick on a long text and transcript."""

    def test_a_typical_song_aligns_in_well_under_its_bound(self) -> None:
        # 60 invented lines of nonsense words, sung once and then two thirds again:
        # about 500 words of transcript, a typical song's size.
        rng = random.Random(126)
        letters = "abcdefghijklmnopqrstuvwxyz"
        vocabulary = [
            "".join(rng.choice(letters) for _ in range(rng.randint(3, 7)))
            for _ in range(400)
        ]
        lines = tuple(
            " ".join(rng.choice(vocabulary) for _ in range(rng.randint(4, 6)))
            for _ in range(60)
        )
        order = (*range(60), *range(20, 60))
        transcript = sung_lines(lines, *order)
        self.assertGreaterEqual(len(transcript.split()), 450)
        began = time.perf_counter()
        expansion = et.expand_text(lines, transcript)
        self.assertLess(time.perf_counter() - began, ALIGN_SECONDS)
        self.assertEqual(expansion.copies, 40)


class SampleTest(sf.IsolatedCase):
    """The hand-run sample's lyric and transcript give its expected text."""

    def test_the_sample_expands_to_its_expected_text(self) -> None:
        folder = _HERE.parent / "samples" / "expand"
        lines = (folder / "lyric.txt").read_text(encoding="utf-8").splitlines()
        transcript = (folder / "transcript.txt").read_text(encoding="utf-8")
        expansion = et.expand_text(lines, transcript)
        expected = (folder / "expanded.txt").read_text(encoding="utf-8")
        self.assertEqual("".join(f"{line}\n" for line in expansion.lines), expected)
        self.assertEqual(expansion.copies, 2)
        readme = (folder / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"copies: 2\n{expected}```", readme)


class MatchValueTest(sf.IsolatedCase):
    """``--match``'s value: a number above 0 and at most 1."""

    def test_a_number_in_range_is_taken(self) -> None:
        self.assertEqual(et.match_value("0.8"), 0.8)
        self.assertEqual(et.match_value("1"), 1.0)

    def test_anything_else_is_refused(self) -> None:
        for text in ("0", "-0.5", "1.01", "nan", "inf", "close"):
            with self.subTest(text=text), self.assertRaises(argparse.ArgumentTypeError):
                et.match_value(text)


#: Lines drawn from a few invented words, so lines repeat and transcripts match often.
_WORD = st.sampled_from(("red", "kite", "over", "the", "wall", "[Chorus]", ""))
_LINE = st.lists(_WORD, max_size=7).map(" ".join)


class ExpandPropertyTest(sf.IsolatedCase):
    """The expansion's invariants, for any text and transcript."""

    @given(
        st.lists(_LINE | st.text(max_size=20), max_size=12),
        st.lists(_LINE, max_size=20).map("\n".join) | st.text(max_size=80),
        st.floats(min_value=0.01, max_value=1.0),
    )
    def test_fuzz_expand_text(
        self, lines: list[str], transcript: str, threshold: float
    ) -> None:
        expansion = et.expand_text(lines, transcript, threshold)
        # The original lines, in order, are a subsequence of the output.
        rest = iter(expansion.lines)
        self.assertTrue(all(line in rest for line in lines))
        # Every output line is an original line, and the copies are the extra ones.
        self.assertTrue(set(expansion.lines) <= set(lines))
        self.assertEqual(expansion.copies, len(expansion.lines) - len(lines))

    @given(
        st.lists(_LINE | st.text(max_size=20), min_size=1, max_size=12),
        st.lists(st.integers(min_value=0, max_value=11), max_size=20),
        st.lists(_LINE, max_size=20).map("\n".join) | st.text(max_size=80),
        st.floats(min_value=0.01, max_value=1.0),
    )
    def test_each_line_comes_out_written_or_heard_times(
        self, lines: list[str], order: list[int], noise: str, threshold: float
    ) -> None:
        # The transcript sings the text's own lines in a drawn order, so lines are
        # heard again and out of order often, with free text after them.
        sung = [lines[index % len(lines)] for index in order]
        transcript = "\n".join((*sung, noise))
        # Each twin key k is in the output max(written[k], heard[k]) times, so a line
        # sung no more often than written is never copied. Only keys whose every
        # line can be heard count: a short line rides along inside a copied block.
        expansion = et.expand_text(lines, transcript, threshold)
        keys = et.twin_keys(lines)
        sequence = et.heard_sequence(lines, transcript, threshold)
        heard = Counter(keys[index] for index in sequence)
        written = Counter(keys)
        out = Counter(keys[lines.index(line)] for line in expansion.lines)
        for key, count in written.items():
            short = (
                et.unmatchable(line) for at, line in enumerate(lines) if keys[at] == key
            )
            if any(short):
                continue
            expected = count if expansion.looped else max(count, heard[key])
            self.assertEqual(out[key], expected)
