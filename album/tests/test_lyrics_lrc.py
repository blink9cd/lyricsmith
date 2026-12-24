"""parse_lrc's limit: a text its stamps repeat past the lyrics cap is refused.

A line is read once for each of its stamps, all sharing one text, so a small file can
stand for gigabytes. The limit counts each line once a stamp, before anything joins the
lines. Every lyric here is invented, and no text here stands for more than a few hundred
thousand characters.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent / "src")]

import album_profile  # noqa: E402, F401 - loads the shared Hypothesis profile
import fixtures  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_cap  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_lrc  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_machine_label  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_model as lm  # noqa: E402 - import follows the sys.path bootstrap above

_CAP = lyrics_cap.MAX_LYRICS_CHARS
#: A line and a stamp count that make exactly the cap, a line break counted each time.
_STAMPS = 64
_LINE = "a" * (_CAP // _STAMPS - 1)
#: LRC text whose lines each carry a few stamps before a short text.
_REPEATED = st.lists(
    st.tuples(st.integers(min_value=0, max_value=6), st.text("ab ", max_size=6)),
    max_size=6,
)


class CapTest(fixtures.IsolatedCase):
    """The limit counts each line, and its line break, once for each of its stamps."""

    def test_at_the_cap_and_one_below_every_line_is_read(self) -> None:
        for line in (_LINE, _LINE[1:]):
            with self.subTest(chars=(len(line) + 1) * _STAMPS):
                lyrics = fixtures.synced_lrc(fixtures.repeated_lrc(line, _STAMPS))
                self.assertEqual([each.text for each in lyrics.lines], [line] * _STAMPS)

    def test_one_character_below_and_one_over(self) -> None:
        full = fixtures.repeated_lrc(_LINE, _STAMPS - 1)
        below = full + f"[59:00.00]{_LINE[1:]}\n"
        self.assertEqual(len(fixtures.synced_lrc(below).lines), _STAMPS)
        at_cap = fixtures.repeated_lrc(_LINE, _STAMPS)
        with self.assertRaises(lm.ExpandedTooLargeError) as caught:
            lm.parse_lrc(at_cap + "[59:00.00]\n")
        self.assertIsInstance(caught.exception, lm.LyricsError)
        self.assertEqual(
            str(caught.exception),
            f"too large: over {_CAP} characters with each line and its line break "
            "counted once for each of its stamps",
        )

    def test_a_file_of_stamps_alone_is_never_refused(self) -> None:
        # The shortest stamp takes five characters, and each counts one here.
        stamps = _CAP // len("[0:0]")
        lyrics = fixtures.synced_lrc("[0:0]" * stamps)
        self.assertEqual(len(lyrics.lines), stamps)

    @given(st.lists(st.tuples(st.booleans(), st.text(max_size=8)), max_size=8))
    def test_a_stamp_a_line_never_counts_past_the_text(
        self, lines: list[tuple[bool, str]]
    ) -> None:
        # So a file within the cap is never refused by it but for repeated stamps.
        text = "\n".join(
            "[0:0]" * stamped + words.replace("[", "") for stamped, words in lines
        )
        lm.parse_lrc(text, limit=len(text))

    def test_a_chorus_with_several_stamps_reads_as_before(self) -> None:
        text = "[00:10.00][00:30.00]la la la\n[00:20.00]lo lo\n"
        self.assertEqual(
            lm.parse_lrc(text),
            fixtures.synced_lines(
                (10000, "la la la"), (20000, "lo lo"), (30000, "la la la")
            ),
        )

    def test_untimed_text_has_no_limit_here(self) -> None:
        text = "a" * (_CAP + 1)
        self.assertEqual(lm.parse_lrc(text), lm.PlainLyrics(text))

    def test_a_caller_may_name_another_limit(self) -> None:
        text = fixtures.repeated_lrc()
        read = lm.parse_lrc(text, limit=800 * len("la " * 100))
        assert isinstance(read, lm.SyncedLyrics)
        self.assertEqual(len(read.lines), 800)
        with self.assertRaisesRegex(lm.ExpandedTooLargeError, "over 9 characters"):
            lm.parse_lrc("[00:01][00:02]la la\n", limit=9)

    @given(_REPEATED, st.integers(min_value=0, max_value=40))
    def test_a_text_is_refused_exactly_when_its_lines_pass_the_limit(
        self, lines: list[tuple[int, str]], limit: int
    ) -> None:
        text = "\n".join("[00:01.00]" * count + words for count, words in lines)
        total = sum(count * (len(words.strip()) + 1) for count, words in lines)
        self.assertEqual(lyrics_lrc.expanded_chars(text), total)
        try:
            read = lm.parse_lrc(text, limit=limit)
        except lm.ExpandedTooLargeError:
            self.assertGreater(total, limit)
            return
        self.assertLessEqual(total, limit)
        self.assertEqual(read, lm.parse_lrc(text))


class HoldsTimedLineTest(fixtures.IsolatedCase):
    """Whether a text is timed, asked without reading its lines out."""

    def test_it_is_true_for_any_line_opening_with_a_stamp(self) -> None:
        for text, timed in (
            ("la la\n[00:01.00]lo lo\n", True),
            ("<00:01.00>[00:02.00]la", True),
            (fixtures.repeated_lrc(), True),
            ("[ar:Nobody]\nla la\n", False),
            ("", False),
        ):
            with self.subTest(text=text[:20]):
                self.assertIs(lyrics_lrc.holds_timed_line(text), timed)

    def test_a_label_is_read_past_no_limit(self) -> None:
        text = fixtures.repeated_lrc(header="[by:machine timed]\n")
        self.assertIs(lyrics_machine_label.machine_label(text), lm.Source.MACHINE_TIMED)


if __name__ == "__main__":
    unittest.main()
