"""The expansion copies a line only as often as it is sung beyond the times written.

A line heard before the text's pointer is copied only while it, counted with its twins,
is sung more times than the text writes it; so a line sung once out of the text's
order, or sung as often as written, gains no copy. Every lyric here is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402, F401 - its bootstrap puts src/ and the album tool on the path
import sweep_expand_text as et  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_fixtures as sf  # noqa: E402 - import follows the sys.path bootstrap above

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
#: An invented song: verse one, chorus, verse two, a bridge, the chorus again.
VERSE_ONE, CHORUS, VERSE_TWO, BRIDGE = TWELVE[:4]
BRIDGE_SONG = (VERSE_ONE, CHORUS, VERSE_TWO, BRIDGE, CHORUS)
#: An invented song with a four-line verse, a two-line chorus, written each time.
HOOK_SONG = (*TWELVE[0:4], *TWELVE[8:10], *TWELVE[4:8], *TWELVE[8:10])


def sung(lines: tuple[str, ...], *indexes: int) -> str:
    """A transcript singing *lines* at *indexes*, in that order."""
    return "".join(f"{lines[index]}\n" for index in indexes)


class OutOfOrderTest(sf.IsolatedCase):
    """A line heard out of order, but sung once, gains no copy."""

    def test_two_lines_swapped_copy_nothing(self) -> None:
        transcript = sung(TWELVE, 0, 1, 2, 3, 5, 4, *range(6, 12))
        self.assertEqual(et.expand_text(TWELVE, transcript), et.Expansion(TWELVE, 0))

    def test_one_line_sung_early_copies_nothing(self) -> None:
        lines = TWELVE[:10]
        transcript = sung(lines, 0, 1, 7, 2, 3, 4, 5, 6, 8, 9)
        self.assertEqual(et.expand_text(lines, transcript), et.Expansion(lines, 0))

    def test_a_bridge_sung_early_and_again_copies_only_the_bridge(self) -> None:
        # Sung verse one, chorus, bridge, verse two, bridge, chorus: the bridge is
        # sung twice and written once; verse two is sung once, out of order.
        transcript = sung(BRIDGE_SONG, 0, 1, 3, 2, 3, 4)
        expansion = et.expand_text(BRIDGE_SONG, transcript)
        self.assertEqual(expansion, et.Expansion((*BRIDGE_SONG[:4], BRIDGE, CHORUS), 1))

    def test_a_chorus_sung_first_copies_the_chorus_once_and_no_verse(self) -> None:
        # Sung chorus, verse one, chorus, verse two, chorus: the chorus is sung
        # three times and written twice, so it is copied once; verse one, heard
        # after the first chorus, is sung once.
        chorus = (4, 5)
        transcript = sung(HOOK_SONG, *chorus, 0, 1, 2, 3, *chorus, 6, 7, 8, 9, 10, 11)
        expansion = et.expand_text(HOOK_SONG, transcript)
        self.assertEqual(
            expansion,
            et.Expansion((*HOOK_SONG[:6], *HOOK_SONG[4:6], *HOOK_SONG[6:]), 2),
        )


#: An invented song, verses and chorus of two lines each: V1 C V2 C V3 C.
VERSE_CHORUS = (
    *TWELVE[0:2],
    *TWELVE[2:4],
    *TWELVE[4:6],
    *TWELVE[2:4],
    *TWELVE[6:8],
    *TWELVE[2:4],
)
#: `TWELVE`'s first line a letter apart: a near twin of it.
NEAR_FIRST = "the copper kettle sang at dawn"


class CopyCountTest(sf.IsolatedCase):
    """A line sung no more often than the text writes it is never copied."""

    def assert_unchanged(self, lines: tuple[str, ...], *indexes: int) -> None:
        """Assert the text singing *lines* at *indexes* expands to itself."""
        transcript = sung(lines, *indexes)
        self.assertEqual(et.expand_text(lines, transcript), et.Expansion(lines, 0))

    def test_a_line_written_twice_sung_twice_late_copies_nothing(self) -> None:
        # Text A B A C sung A B C A.
        self.assert_unchanged((*TWELVE[0:2], TWELVE[0], TWELVE[2]), 0, 1, 3, 2)

    def test_a_near_twin_written_twice_sung_twice_late_copies_nothing(self) -> None:
        # Text A B A' C sung A B C A'.
        self.assert_unchanged((*TWELVE[0:2], NEAR_FIRST, TWELVE[2]), 0, 1, 3, 2)

    def test_a_line_written_twice_sung_back_to_back_copies_nothing(self) -> None:
        # Text A X B X sung A X X B.
        self.assert_unchanged((TWELVE[0], TWELVE[3], TWELVE[1], TWELVE[3]), 0, 1, 3, 2)

    def test_a_chorus_sung_twice_in_a_row_as_often_as_written_copies_nothing(
        self,
    ) -> None:
        # Sung V1 C V2 C C V3: three choruses, three written.
        self.assert_unchanged(VERSE_CHORUS, *range(8), 6, 7, 8, 9)

    def test_a_chorus_sung_twice_early_as_often_as_written_copies_nothing(
        self,
    ) -> None:
        # Sung V1 C C V2 V3 C: three choruses, three written.
        self.assert_unchanged(VERSE_CHORUS, 0, 1, 2, 3, 2, 3, 4, 5, 8, 9, 10, 11)


# A chain of near twins, each a letter from the next, the ends two letters apart, so
# the twin test joins neighbors but not the ends.
CHAIN = (
    "the kettle sings at dawn now",
    "the kettle sings at down now",
    "the kettle rings at down now",
)
# A three-word line close enough to a long line to pass the twin test on its letters.
SHORT_TWIN = "nanananananananananananana sings now"
LONG_TWIN = "nanananananananananananana sings at now"


class TwinGroupTest(sf.IsolatedCase):
    """A group of twins is anchored on its first line, and short lines join none."""

    def test_a_line_joins_the_group_whose_first_line_it_is_a_twin_of(self) -> None:
        # The last link is a twin of the middle one only, not of the group's first.
        self.assertEqual(et.twin_keys(CHAIN), (0, 0, 2))

    def test_a_chain_of_near_twins_merges_no_lines_unlike_each_other(self) -> None:
        # Text A Q B R C S sung Q B R C C S A: A sung as often as written, C twice.
        first, second, third = CHAIN
        lines = (first, TWELVE[4], second, TWELVE[5], third, TWELVE[6])
        transcript = sung(lines, 1, 2, 3, 4, 4, 5, 0)
        self.assertEqual(
            et.expand_text(lines, transcript).lines,
            (first, TWELVE[4], second, TWELVE[5], third, third, TWELVE[6]),
        )

    def test_two_lines_unlike_each_other_sung_in_turn_are_no_loop(self) -> None:
        # Text A Q B R C sung A Q B R C A C A C: A and C differ by two letters.
        first, second, third = CHAIN
        lines = (first, TWELVE[4], second, TWELVE[5], third)
        transcript = sung(lines, 0, 1, 2, 3, 4, 0, 4, 0, 4)
        self.assertFalse(et.expand_text(lines, transcript).looped)

    def test_a_short_line_joins_no_long_lines_group(self) -> None:
        lines = (SHORT_TWIN, LONG_TWIN)
        self.assertEqual(et.twin_keys(lines), (0, 1))

    def test_a_short_twin_does_not_count_as_a_writing_of_a_long_line(self) -> None:
        # Text Q S R L sung Q R L Q R L: L is written once and sung twice, so it is
        # copied, the short S riding along inside the copied block.
        lines = (TWELVE[4], SHORT_TWIN, TWELVE[5], LONG_TWIN)
        transcript = sung(lines, 0, 2, 3, 0, 2, 3)
        self.assertEqual(et.expand_text(lines, transcript).lines, (*lines, *lines))
