"""``sweep --mode expand``: a looping transcript left alone, and each end counted by reason.

A track whisper looped on is left unchanged, so a transcript
holding one line back to back past the limit ends its track ``unchanged`` with its own
reason. The summary counts the tracks passed over and left unchanged by each reason,
after the counts line. Both children are faked (`expand_fixtures.FakeChildren`); every
name and word here is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402, F401 - import follows the sys.path bootstrap above
import expand_fixtures as ef  # noqa: E402 - import follows the sys.path bootstrap above
import hear_fixtures as hf  # noqa: E402 - import follows the sys.path bootstrap above
import repeat_fixtures as rf  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_expand as se  # noqa: E402 - import follows the sys.path bootstrap above


class LoopTest(ef.ExpandCase):
    """A transcript looping on one line leaves its track unchanged, and runs nothing."""

    def test_a_looping_transcript_is_unchanged_with_its_own_reason(self) -> None:
        track = self.song("01 Kettle.mp3", ef.SUNG_LOOPING)
        self.listing(track)
        result = self.expand()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(self.children.calls, [])
        self.assertEqual(self.staged(".txt"), [])
        self.assertIn(f"unchanged {track}: transcript loops", result.stdout)
        self.assertEqual(se.LOOPS, "transcript loops")


class ReasonTallyTest(ef.ExpandCase):
    """The summary counts the tracks passed over and left unchanged, by reason."""

    def test_each_reason_is_counted_after_the_counts_line(self) -> None:
        once = self.song("01 Once.mp3", ef.SUNG_ONCE)
        looping = self.song("02 Looping.mp3", ef.SUNG_LOOPING)
        looping_too = self.song("03 Looping.mp3", ef.SUNG_LOOPING)
        unheard = rf.machine_track(self.album, "04 Unheard.mp3", ef.VERSE)
        changed = rf.machine_track(self.album, "05 Changed.mp3", ef.VERSE)
        hf.log(self.log, rf.heard(changed, hf.song("zo"), ef.SUNG_TWICE))
        self.listing(once, looping, looping_too, unheard, changed)
        result = self.expand()
        self.assertEqual(result.code, 0, result.stderr)
        lines = result.stdout.splitlines()
        counts = next(n for n, line in enumerate(lines) if line.startswith("expand: "))
        self.assertEqual(
            lines[counts + 1 :],
            [
                "expand: unchanged, no line heard again: 1",
                "expand: unchanged, transcript loops: 2",
                "expand: passed over, no hearing by the model: 1",
                "expand: passed over, text changed since heard: 1",
            ],
        )

    def test_no_reason_line_when_every_track_was_expanded(self) -> None:
        track = self.song("01 Kettle.mp3", ef.SUNG_TWICE)
        self.listing(track)
        result = self.expand()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertTrue(result.stdout.splitlines()[-1].startswith("expand: 1 expanded"))

    def test_mkdtemp_oserror_records_failed_track_instead_of_crashing(self) -> None:
        from unittest import mock

        track = self.song("01 Kettle.mp3", ef.SUNG_TWICE)
        self.listing(track)
        with mock.patch.object(
            se.tempfile, "mkdtemp", side_effect=OSError("no space left")
        ):
            result = self.expand()
        self.assertEqual(result.code, 1)
        self.assertIn("it could not be staged", result.stdout)
