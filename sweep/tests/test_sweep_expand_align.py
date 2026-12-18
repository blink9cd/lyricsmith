"""The expansion's alignment: a match's gain, and the repeat's tie-break.

`sweep_expand_align` scores each reading of a transcript against a text. A match gains
for the words it hears, so a longer line, or a stretch a word longer, must earn nothing
more for the same words heard: else a longer near twin further on steals a line sung
again. Every lyric here is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402, F401 - its bootstrap puts src/ and the album tool on the path
import sweep_expand_align as ea  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_expand_text as et  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_fixtures as sf  # noqa: E402 - import follows the sys.path bootstrap above

#: Invented lines: a chorus line, a verse line, and one more verse line.
CHORUS = "carry me home across the river"
VERSE = "while sparrows argue on the wire"
CLOSING = "a lantern swings above the door"
#: The chorus line with one word more: a longer near twin.
LONGER = f"{CHORUS} tonight"
#: The chorus line a letter apart: a near twin of the same length.
TWIN = f"{CHORUS}s"


def sung(lines: tuple[str, ...], *indexes: int) -> str:
    """A transcript singing *lines* at *indexes*, in that order."""
    return "".join(f"{lines[index]}\n" for index in indexes)


class GainTest(sf.IsolatedCase):
    """A longer line earns nothing more than the words heard."""

    def test_a_longer_near_twin_does_not_steal_a_line_sung_again(self) -> None:
        # Text (A, B, C), C being A with one word more, sung A B A: the third
        # line sung is A again, not C, and B is never copied.
        lines = (CHORUS, VERSE, LONGER)
        transcript = sung(lines, 0, 1, 0)
        self.assertEqual(ea.heard_sequence(lines, transcript), (0, 1, 0))
        expansion = et.expand_text(lines, transcript)
        self.assertEqual(expansion, et.Expansion((CHORUS, VERSE, CHORUS, LONGER), 1))

    def test_a_longer_near_twin_sung_later_is_heard_at_its_own_place(self) -> None:
        # Text (A, B, C, D) sung A B A C D: A is copied once, C heard where written.
        lines = (CHORUS, VERSE, LONGER, CLOSING)
        transcript = sung(lines, 0, 1, 0, 2, 3)
        self.assertEqual(ea.heard_sequence(lines, transcript), (0, 1, 0, 2, 3))
        expansion = et.expand_text(lines, transcript)
        self.assertEqual(expansion, et.Expansion((*lines[:2], CHORUS, *lines[2:]), 1))

    def test_an_equal_length_near_twin_sung_later_leaves_the_copy_to_the_first(
        self,
    ) -> None:
        # The same with C a letter from A: A is copied, not C.
        lines = (CHORUS, VERSE, TWIN, CLOSING)
        transcript = sung(lines, 0, 1, 0, 2, 3)
        self.assertEqual(ea.heard_sequence(lines, transcript), (0, 1, 0, 2, 3))
        expansion = et.expand_text(lines, transcript)
        self.assertEqual(expansion, et.Expansion((*lines[:2], CHORUS, *lines[2:]), 1))


class RepeatTieTest(sf.IsolatedCase):
    """Going on with a repeat or starting one: equal points go to more heard forward."""

    def test_equal_points_go_to_the_path_hearing_more_forward(self) -> None:
        table = ea._Table(2)
        # At pointer 1: the best path heard two lines forward; the path going on
        # with a repeat (its last line the one before the candidate's) heard one,
        # and scores exactly a jump less, so both readings come to equal points.
        held = ea._State(100, 2, ea._Step(7, None))
        going = ea._State(100 - ea.JUMP_COST, 1, ea._Step(8, None))
        table.at[2] = held
        table.rows[2][1] = going
        candidate = ea._Candidate(end=4, ordinal=1, gain=50)
        reached = dict(
            (pointer, state) for pointer, _, state in table.repeats(candidate, 9)
        )
        self.assertEqual(reached[1], ea._State(130, 2, ea._Step(9, held.steps)))

    def test_more_points_going_on_win_whatever_was_heard_forward(self) -> None:
        table = ea._Table(2)
        held = ea._State(100, 2, ea._Step(7, None))
        going = ea._State(100 - ea.JUMP_COST + 1, 1, ea._Step(8, None))
        table.at[2] = held
        table.rows[2][1] = going
        candidate = ea._Candidate(end=4, ordinal=1, gain=50)
        reached = dict(
            (pointer, state) for pointer, _, state in table.repeats(candidate, 9)
        )
        self.assertEqual(reached[1], ea._State(131, 1, ea._Step(9, going.steps)))
