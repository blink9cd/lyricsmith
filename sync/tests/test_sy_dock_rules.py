"""The manifest's sync actions: their own record and tracks rules, against sync's record.

Sync timing keeps its own per-track record (`src/sy_record.py`), so the Dock manifest's
sync action names its own `record` and `tracks` rules, while `run` and `undo` keep the
top-level ones that read album's run. The words action, sync with `--word-times`, holds a
copy of those rules, held equal here. Nothing here runs sync: the dock kit's own
`dk_manifest` reads the rules against the line and the entries sync's own code builds;
`test_sy_dock_lines.py` reads them against a real (faked) run.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
import dock_kit  # noqa: E402, F401 - on sys.path through the bootstrap; puts its src/ there
import dk_manifest  # noqa: E402 - on sys.path once dock_kit is imported
import dk_stream  # noqa: E402 - on sys.path once dock_kit is imported
import sy_record  # noqa: E402 - import follows the sys.path bootstrap above
import sync  # noqa: E402 - import follows the sys.path bootstrap above
from sy_types import FAILED, Outcome, TrackResult  # noqa: E402 - follows the bootstrap

#: The Dock manifest beside the dock entry file.
DOCK_MANIFEST = (
    Path(sync.__file__).resolve().parents[1] / "dock" / "lyricsmith.dock.json"
)

#: A record line as sync prints it, for an invented run id.
_RECORD_LINE = "record: .lyricsmith/sync/20261209T120000Z/"
#: The outcomes that are neither timed nor a failure but still need a look.
_LOOK_UNFAILED = frozenset({Outcome.LOW_CONFIDENCE, Outcome.NOT_SUNG})
#: The outcomes that wrote a .lrc or a .ttml.
_DONE = frozenset({Outcome.TIMED, Outcome.RETIMED, Outcome.WORDS_ADDED})


class SyncRulesTest(sy_cases.IsolatedCase):
    """Sync's own record and tracks rules, and the top-level ones for the others."""

    def setUp(self) -> None:
        """The Dock manifest."""
        super().setUp()
        self.manifest = dk_manifest.load_manifest(DOCK_MANIFEST)

    def test_sync_names_its_own_record_and_tracks(self) -> None:
        sync = self.manifest.actions["sync"]
        self.assertIsNotNone(sync.record)
        self.assertIsNotNone(sync.tracks)
        self.assertIs(self.manifest.record_for("sync"), sync.record)

    def test_run_and_undo_read_the_album_run(self) -> None:
        for name in ("run", "undo"):
            with self.subTest(action=name):
                action = self.manifest.actions[name]
                self.assertIsNone(action.record)
                self.assertIsNone(action.tracks)
                self.assertIs(self.manifest.record_for(name), self.manifest.record)

    def test_the_record_line_names_the_record_file(self) -> None:
        rule = self.manifest.record_for("sync")
        found = dk_stream.record_path(rule, f"setup line\n{_RECORD_LINE}\ntimed 1\n")
        self.assertEqual(
            found, f".lyricsmith/sync/20261209T120000Z/{sy_record.RECORD_FILE}"
        )

    def test_the_record_line_is_the_one_sync_prints(self) -> None:
        folder = Path(".lyricsmith") / "sync" / "20261209T120000Z"
        self.assertEqual(sy_record.record_line(folder), _RECORD_LINE)

    def test_the_album_rule_never_takes_the_sync_line(self) -> None:
        self.assertIsNone(dk_stream.record_path(self.manifest.record, _RECORD_LINE))


class WordsRulesTest(sy_cases.IsolatedCase):
    """Word times reads its run as Sync timing does: a manifest cannot share the block."""

    def test_words_and_sync_share_every_rule_that_reads_a_run(self) -> None:
        actions = dk_manifest.load_manifest(DOCK_MANIFEST).actions
        for rule in ("record", "tracks", "progress", "stop", "timeout_seconds"):
            with self.subTest(rule=rule):
                copied = getattr(actions["words"], rule)
                self.assertIsNotNone(copied)
                self.assertEqual(copied, getattr(actions["sync"], rule))


class SyncTonesTest(sy_cases.IsolatedCase):
    """Every outcome sync records has a tone: done when timed, look when it needs one."""

    def setUp(self) -> None:
        """The sync action's own tracks rule."""
        super().setUp()
        tracks = dk_manifest.load_manifest(DOCK_MANIFEST).actions["sync"].tracks
        assert tracks is not None  # narrows: sync names its own
        self.tracks = tracks

    def test_every_outcome_has_a_tone(self) -> None:
        self.assertEqual(set(self.tracks.outcomes), {each.value for each in Outcome})

    def test_each_tone_follows_the_outcome(self) -> None:
        for outcome in Outcome:
            if outcome in _DONE:
                expected = "done"
            elif outcome in FAILED or outcome in _LOOK_UNFAILED:
                expected = "look"
            else:
                expected = "quiet"
            with self.subTest(outcome=outcome.value):
                self.assertEqual(self.tracks.outcomes[outcome.value], expected)

    def test_the_fields_are_the_record_entrys(self) -> None:
        root = Path("/Music/Some Album")
        result = TrackResult(root / "01 A.mp3", Outcome.ERROR_ALIGN, ("it failed",))
        entry = sy_record.entry(result.audio, root, result)
        self.assertEqual(
            {self.tracks.name_field, self.tracks.outcome_field}, {"path", "outcome"}
        )
        self.assertEqual(self.tracks.unreached_field, "outcome")
        (reason,) = self.tracks.reasons
        self.assertEqual(reason.path, "reason")
        reasons = entry["reason"]
        assert isinstance(reasons, list)  # narrows: a reached entry's reasons
        (line,) = reasons
        assert isinstance(line, dict)  # narrows: each reason is an object
        placeholders = set(re.findall(r"\{([a-z_]+)\}", reason.text))
        self.assertEqual(placeholders, set(line))

    def test_the_schema_is_the_records(self) -> None:
        self.assertEqual(
            (self.tracks.schema_field, self.tracks.schema_value),
            ("schema", sy_record.SCHEMA),
        )
