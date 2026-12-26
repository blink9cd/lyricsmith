"""The Dock manifest's patterns, read by the kit itself, against a real run and undo.

The album runs on its real wiring, only the lyrics providers faked, and the dock kit's
own readers (`dk_manifest`, `dk_stream`) read what it prints, the way the Dock app's
runner does: the run's progress lines, its counts line, its backup line and the record
that line names, and the undo's counts line. A pattern that drifts from what album
prints fails here, not in a person's Dock. Every lyric is invented.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent), str(_HERE.parent / "src")]

import album  # noqa: E402 - import follows the sys.path bootstrap above
import cli_fakes  # noqa: E402 - import follows the sys.path bootstrap above
import dock_kit  # noqa: E402, F401 - on sys.path once album is imported; puts its src/ there
import dk_manifest  # noqa: E402 - on sys.path once dock_kit is imported
import dk_stream  # noqa: E402 - on sys.path once dock_kit is imported
from dk_view_spec import TracksSpec  # noqa: E402 - on sys.path once dock_kit is imported
import fixtures  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_model as lm  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_records as lr  # noqa: E402 - import follows the sys.path bootstrap above
import run_fakes  # noqa: E402 - import follows the sys.path bootstrap above
import tag_builders  # noqa: E402 - import follows the sys.path bootstrap above
from fixtures import TrackSpec  # noqa: E402 - import follows the sys.path bootstrap above
from lyrics_source import Source  # noqa: E402 - import follows the sys.path bootstrap above

#: The Dock manifest beside the dock entry file.
DOCK_MANIFEST = _HERE.parents[1] / "dock" / "lyricsmith.dock.json"
#: Three tracks: one found synced over an older lyric (so its check flags it), one
#: served by its own plain sidecar, and one nobody has words for.
TRACKS = (
    TrackSpec("01 Keeper.mp3", title="The Keeper"),
    TrackSpec("02 Orchard.mp3", title="The Orchard", txt=fixtures.ORCHARD_PLAIN),
    TrackSpec("03 Mill.mp3", title="The Mill"),
)
#: The lyric the first track held before the run, unlike the found one.
OLD_WORDS = tag_builders.uslt("An older verse about the keeper\n")
#: What each finished track's progress line renders to, in order.
PROGRESS = ["track 1 of 3", "track 2 of 3", "track 3 of 3"]
#: What the window shows for a placeholder its object lacks.
UNAVAILABLE = "unavailable"
#: A reason template's placeholder, as the window fills it.
PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
#: The invented message an embed fails with.
FAILED_WRITE = "the disk is full"


class DockLinesCase(cli_fakes.RealWiringCliCase):
    """The album above, run once with `--progress-lines` as the Dock's run action runs it."""

    def setUp(self) -> None:
        """Build the album, plant the old lyric, answer the first track, and run it."""
        super().setUp()
        self.manifest = dk_manifest.load_manifest(DOCK_MANIFEST)
        paths = fixtures.build_album(self.album, TRACKS)
        tag_builders.plant_frames(paths[0], [OLD_WORDS])
        self.providers = run_fakes.table({"The Keeper": fixtures.LIGHTHOUSE_LRC})
        self.found = self.run_album("--progress-lines")
        self.assertEqual(self.found.code, album.EXIT_OK, self.found.stderr)

    def record(self) -> dict[str, object]:
        """The run record the backup line names, read as the window reads it."""
        relative = dk_stream.record_path(self.manifest.record, self.found.stdout)
        # Narrows the type; a test below asserts the path itself.
        assert relative is not None, self.found.stdout
        loaded: dict[str, object] = json.loads(
            (self.album / relative).read_text(encoding="utf-8")
        )
        return loaded


class RunLinesTest(DockLinesCase):
    """The run action's progress, summary and record rules read the real run."""

    def test_each_progress_line_renders_in_order_and_nothing_else_does(self) -> None:
        progress = self.manifest.actions["run"].progress
        assert progress is not None  # narrows: the manifest names one
        rendered = [
            text
            for line in self.found.stdout.splitlines()
            if (text := dk_stream.progress_text(progress, line)) is not None
        ]
        self.assertEqual(rendered, PROGRESS)

    def test_the_counts_line_renders_the_notification(self) -> None:
        summary = dk_manifest.render_summary(self.manifest, self.found.stdout, 0)
        self.assertEqual(summary, "2 got lyrics, 0 removed, 0 kept, 2 need a look")

    def test_the_counts_line_gives_sync_its_unsynced_count(self) -> None:
        values = dk_manifest.summary_values(self.manifest, self.found.stdout)
        self.assertEqual(values["unsynced"], "1")
        field, above = self.manifest.actions["sync"].offer_when or ("", 0)
        self.assertEqual(field, "unsynced")
        self.assertGreater(int(values[field]), above)

    def test_the_backup_line_names_the_run_record(self) -> None:
        relative = dk_stream.record_path(self.manifest.record, self.found.stdout)
        records = (self.album / lr.RUN_FOLDER_NAME).glob("*/manifest.json")
        (written,) = [path.relative_to(self.album).as_posix() for path in records]
        self.assertEqual(relative, written)


class RecordFieldsTest(DockLinesCase):
    """The tracks rules find every field they name in the record the run wrote."""

    def test_the_schema_is_the_one_the_window_reads(self) -> None:
        tracks = self.manifest.tracks
        assert tracks is not None  # narrows: the manifest names one
        self.assertEqual(self.record()[tracks.schema_field], tracks.schema_value)

    def test_each_track_has_a_name_an_outcome_and_its_details(self) -> None:
        tracks = self.manifest.tracks
        assert tracks is not None  # narrows: the manifest names one
        listed = self.record()[tracks.list_field]
        assert isinstance(listed, list)  # narrows the parsed JSON
        names = [dotted(track, tracks.name_field) for track in listed]
        self.assertEqual(names, [track.relpath for track in TRACKS])
        outcomes = [dotted(track, tracks.outcome_field) for track in listed]
        self.assertEqual(outcomes, ["written", "written", "not found"])
        for outcome in outcomes:
            self.assertIn(outcome, tracks.outcomes)
        # The record keeps a source's stored value, not the label a summary prints.
        self.assertEqual(dotted(listed[0], "after.source"), Source.LRCLIB.value)
        self.assertEqual(dotted(listed[0], "after.kind"), "synced")
        for _title, path in tracks.detail_fields:
            parent, _, leaf = path.rpartition(".")
            after = dotted(listed[0], parent)
            assert isinstance(after, dict)  # narrows the parsed JSON
            self.assertIn(leaf, after)

    def test_the_flagged_track_is_marked_for_a_look(self) -> None:
        tracks = self.manifest.tracks
        assert tracks is not None  # narrows: the manifest names one
        listed = self.record()[tracks.list_field]
        assert isinstance(listed, list)  # narrows the parsed JSON
        (flags_path,) = tracks.look_if_nonempty
        flagged = [bool(dotted(track, flags_path)) for track in listed]
        self.assertEqual(flagged, [True, False, False])


class WindowRowsTest(DockLinesCase):
    """Each row the window builds from the real record: its outcome, tone, and reasons."""

    def rows(self) -> list[tuple[str, str, list[str]]]:
        """Every track's row, read from this run's record."""
        return window_rows(self.manifest, self.record())

    def test_the_backup_line_comes_first_and_names_the_record(self) -> None:
        first = self.found.stdout.splitlines()[0]
        relative = dk_stream.record_path(self.manifest.record, first)
        self.assertEqual(
            relative, dk_stream.record_path(self.manifest.record, self.found.stdout)
        )

    def test_a_flagged_track_gives_its_flag_and_a_missing_one_its_note(self) -> None:
        flagged, sidecar, missing = self.rows()
        self.assertEqual(flagged[:2], ("written", "look"))
        self.assertEqual(len(flagged[2]), 1)
        self.assertRegex(flagged[2][0], r"^flagged: [^{}]+ \([^{}]*\)$")
        self.assertNotIn(UNAVAILABLE, flagged[2][0])
        self.assertEqual(sidecar, ("written", "done", []))
        self.assertEqual(
            missing, ("not found", "look", ["no lyrics source had this track"])
        )


class FailedTrackTest(cli_fakes.RealWiringCliCase):
    """A track whose embed fails reads `error`, with the stage and message as its reason."""

    def setUp(self) -> None:
        """Build the album and run it with every embed failing."""
        super().setUp()
        self.manifest = dk_manifest.load_manifest(DOCK_MANIFEST)
        fixtures.build_album(self.album, TRACKS)
        self.providers = run_fakes.table({"The Keeper": fixtures.LIGHTHOUSE_LRC})

        def write_lyrics(*args: object, **kwargs: object) -> bool:
            raise OSError(FAILED_WRITE)

        self.overrides["write_lyrics"] = write_lyrics
        self.found = self.run_album("--progress-lines")

    def test_the_failed_track_names_its_stage_and_message(self) -> None:
        relative = dk_stream.record_path(self.manifest.record, self.found.stdout)
        assert relative is not None, self.found.stdout  # narrows the type
        record = json.loads((self.album / relative).read_text(encoding="utf-8"))
        failed = window_rows(self.manifest, record)[0]
        self.assertEqual(
            failed, ("error", "look", [f"failed at embed: {FAILED_WRITE}"])
        )


class StoppedTrackTest(cli_fakes.RealWiringCliCase):
    """A track a Ctrl-C stopped reads `stopped`, quietly, with no reason line."""

    def setUp(self) -> None:
        """Build the album and run it, stopped while the third track is fetched."""
        super().setUp()
        self.manifest = dk_manifest.load_manifest(DOCK_MANIFEST)
        fixtures.build_album(self.album, TRACKS)
        self.providers = {key: stop_at("The Mill") for key in run_fakes.table()}
        self.found = self.run_album("--progress-lines")

    def test_the_stopped_track_reads_stopped_and_quiet(self) -> None:
        self.assertEqual(self.found.code, album.EXIT_INTERRUPTED, self.found.stderr)
        relative = dk_stream.record_path(self.manifest.record, self.found.stdout)
        assert relative is not None, self.found.stdout  # narrows the type
        record = json.loads((self.album / relative).read_text(encoding="utf-8"))
        (stopped,) = [
            row for row in window_rows(self.manifest, record) if row[0] == "stopped"
        ]
        self.assertEqual(stopped, ("stopped", "quiet", []))


class UndoLinesTest(DockLinesCase):
    """The undo action's summary rule reads the real undo's counts line."""

    def test_the_undo_counts_line_renders(self) -> None:
        undo = self.run_album("--mode", "undo")
        self.assertEqual(undo.code, album.EXIT_OK, undo.stderr)
        summary = dk_manifest.render_summary(
            self.manifest, undo.stdout, 0, action="undo"
        )
        self.assertEqual(summary, "2 tracks restored, 0 errors")

    def test_an_undo_run_again_reads_none_restored(self) -> None:
        self.run_album("--mode", "undo")
        again = self.run_album("--mode", "undo")
        summary = dk_manifest.render_summary(
            self.manifest, again.stdout, again.code, action="undo"
        )
        values = dk_manifest.summary_values(self.manifest, again.stdout, action="undo")
        self.assertEqual(values.get("undone"), "0", again.stdout)
        self.assertTrue(summary.startswith("0 tracks restored, 0 errors"), summary)

    def test_a_track_the_run_left_alone_is_not_counted_as_restored(self) -> None:
        undo = self.run_album("--mode", "undo")
        (counts,) = [
            line for line in undo.stdout.splitlines() if line.startswith("undone ")
        ]
        self.assertEqual(counts, "undone 2 · already undone 0 · errors 0 · unchanged 1")
        summary = dk_manifest.render_summary(self.manifest, counts, 0, action="undo")
        self.assertEqual(summary, "2 tracks restored, 0 errors")


def window_rows(
    manifest: dk_manifest.Manifest, record: dict[str, object]
) -> list[tuple[str, str, list[str]]]:
    """Each reached track's (outcome, tone, reason lines), as the Dock window reads them.

    A mirror of the app's row rules (`TrackRecord.row` and `TrackReasons.lines` in the
    kit's DockCore), so the manifest's override, reasons, and notes are proven against a
    record album really wrote: the first override whose path holds its string wins; else
    a flagged track or a `look` outcome is a look, and only a look gets reason lines.
    """
    tracks = manifest.tracks
    assert tracks is not None  # narrows: the manifest names one
    listed = record[tracks.list_field]
    assert isinstance(listed, list)  # narrows the parsed JSON
    reached = [track for track in listed if dotted(track, tracks.unreached_field)]
    return [window_row(tracks, track) for track in reached]


def window_row(tracks: TracksSpec, track: object) -> tuple[str, str, list[str]]:
    """One reached track's (outcome, tone, reason lines)."""
    for override in tracks.overrides:
        if dotted(track, override.path) == override.equals:
            return override.outcome, override.tone, []
    outcome = str(dotted(track, tracks.outcome_field))
    flagged = any(dotted(track, path) for path in tracks.look_if_nonempty)
    tone = "look" if flagged else tracks.outcomes[outcome]
    if tone != "look":
        return outcome, tone, []
    lines = [
        PLACEHOLDER.sub(lambda name: shown(source, name.group(1)), reason.text)
        for reason in tracks.reasons
        for source in reason_objects(dotted(track, reason.path))
    ]
    note = tracks.notes.get(outcome)
    return outcome, tone, lines + ([note] if note else [])


def reason_objects(value: object) -> list[object]:
    """What a reason path reaches, as one entry per line: an object, or a list's entries."""
    if isinstance(value, dict):
        return [value]
    return list(value) if isinstance(value, list) else []


def shown(source: object, name: str) -> str:
    """Placeholder *name* filled from *source*: a string as itself, else unavailable.

    The app also shows a number or a flag as text; every field this manifest's reasons
    name is a string in album's record, so only that half is mirrored.
    """
    value = dotted(source, name)
    return value if isinstance(value, str) else UNAVAILABLE


def stop_at(title: str) -> run_fakes.TitleProvider:
    """A provider that finds nothing, and raises a Ctrl-C's interrupt when asked for *title*."""

    class Interrupting(run_fakes.TitleProvider):
        def __call__(self, query: lm.TrackQuery) -> str | None:
            if query.title == title:
                raise KeyboardInterrupt
            return super().__call__(query)

    return Interrupting({})


def dotted(document: object, path: str) -> object:
    """The value at the dotted *path* inside *document*, None where a part is missing."""
    value = document
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


if __name__ == "__main__":  # pragma: no cover - run directly; the gate uses test_album
    unittest.main()
