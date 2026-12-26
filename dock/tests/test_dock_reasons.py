"""Tests for the manifest's override, reasons, and note fields against album records."""

from __future__ import annotations

import dataclasses
import functools
import operator
import re
import sys
import unittest
from pathlib import Path

_DOCK_DIR = Path(__file__).resolve().parents[1]
_PROJECT = _DOCK_DIR.parent
if str(_DOCK_DIR) not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR))
if str(_PROJECT / "album" / "src") not in sys.path:
    sys.path.insert(0, str(_PROJECT / "album" / "src"))

import dock  # noqa: E402 - sibling module puts dock_kit on sys.path
import dk_manifest  # noqa: E402 - on sys.path once dock is imported
import lyrics_outcomes  # noqa: E402 - album's src/
from lyrics_records import CheckReason, OutcomeStatus, StageError  # noqa: E402


class TrackReasonsTest(unittest.TestCase):
    """The override, reasons, and note name fields and values album really records."""

    def setUp(self) -> None:
        tracks = dk_manifest.load_manifest(dock.MANIFEST).tracks
        assert tracks is not None
        self.tracks = tracks

    def test_the_override_names_the_recorded_error_field(self) -> None:
        (override,) = self.tracks.overrides
        fields = {field.name for field in dataclasses.fields(StageError)}
        self.assertIn("exc_type", fields)
        stopped = lyrics_outcomes.TrackState().failed(KeyboardInterrupt())
        track = {"after": dataclasses.asdict(stopped)}
        recorded = functools.reduce(operator.getitem, override.path.split("."), track)
        self.assertEqual(recorded, override.equals)
        self.assertEqual((override.outcome, override.tone), ("stopped", "quiet"))

    def test_reason_fields_exist_in_the_record(self) -> None:
        names = {
            "after.check.flags": {
                field.name for field in dataclasses.fields(CheckReason)
            },
            "after.error": {field.name for field in dataclasses.fields(StageError)},
        }
        self.assertEqual([reason.path for reason in self.tracks.reasons], list(names))
        for reason in self.tracks.reasons:
            with self.subTest(path=reason.path):
                placeholders = set(re.findall(r"\{([a-z_]+)\}", reason.text))
                self.assertTrue(placeholders)
                self.assertLessEqual(placeholders, names[reason.path])

    def test_the_note_names_a_real_outcome(self) -> None:
        self.assertEqual(list(self.tracks.notes), [OutcomeStatus.NOT_FOUND.value])

    def test_each_note_is_for_an_outcome_that_needs_a_look(self) -> None:
        for outcome in self.tracks.notes:
            self.assertEqual(self.tracks.outcomes[outcome], "look")


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
