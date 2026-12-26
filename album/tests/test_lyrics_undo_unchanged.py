"""Undo counts only the tracks it put back; a track it found as the backup left it is unchanged.

A track the run never changed (one it found no lyrics for, or never reached) is
already as its backup found it, so its undo writes nothing and reports `unchanged`. A
track whose lyrics or sidecars go back is `undone`. Either way the track is marked
undone in the record, so the run reads undone once every track is. The counts line
keeps its first three counts where the Dock manifest's pattern reads them and adds the
fourth at its end. Every lyric here is invented.
"""

from __future__ import annotations

import dataclasses
import json
import re
import signal
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent), str(_HERE.parent / "src")]

import album  # noqa: E402 - import follows the sys.path bootstrap above
import cli_fakes  # noqa: E402 - import follows the sys.path bootstrap above
import fixtures  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_manifest  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_records as lr  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_undo_mode  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_summary  # noqa: E402 - import follows the sys.path bootstrap above
import run_builders as rb  # noqa: E402 - import follows the sys.path bootstrap above
import run_fakes  # noqa: E402 - import follows the sys.path bootstrap above
from fixtures import TrackSpec  # noqa: E402 - import follows the sys.path bootstrap above

#: The Dock manifest beside the dock entry file.
DOCK_MANIFEST = _HERE.parents[1] / "dock" / "lyricsmith.dock.json"
#: Invented plain lyrics a sidecar holds before the run.
_TXT = "A harbor bell, a harbor bell\nrings out the tide we know so well\n"
#: Three tracks: one found synced, one served by its own plain sidecar, one not found.
TRACKS = (
    TrackSpec("01 Keeper.mp3", title="The Keeper"),
    TrackSpec("02 Orchard.mp3", title="The Orchard", txt=fixtures.ORCHARD_PLAIN),
    TrackSpec("03 Mill.mp3", title="The Mill"),
)
#: The run's track whose record a stopped run's Ctrl-C lands on: the second of three.
_STOPPED_AT = 1


def _report(report: lr.UndoReport, album_path: Path) -> list[str]:
    """The undo report's lines, as the undo mode prints them."""
    text = lyrics_summary.format_undo(report, album=album_path, prog="album")
    return text.splitlines()


def _row_status(lines: list[str], track: str) -> str:
    """The undo column of *track*'s table row."""
    (row,) = [line for line in lines if f" {track} " in f"{line} "]
    return row.split(track, 1)[1].strip()


class UnchangedTrackTest(rb.UndoCase):
    """A track already as its backup found it is unchanged; one put back is undone."""

    def test_a_track_the_run_never_changed_counts_as_unchanged(self) -> None:
        # A not-found track: backed up, then left exactly as it was.
        mp3 = self.track("01.mp3", txt=_TXT)
        before = rb.snapshot(mp3)
        self.back_up(mp3)
        report = self.undo()
        self.assertEqual([str(t.status) for t in report.tracks], ["unchanged"])
        self.assertFalse(report.tracks[0].saved)
        self.assertEqual(rb.snapshot(mp3), before)
        lines = _report(report, self.album)
        self.assertEqual(_row_status(lines, "01.mp3"), "unchanged")
        self.assertEqual(
            lines[-1], "undone 0 · already undone 0 · errors 0 · unchanged 1"
        )

    def test_a_track_whose_lyrics_go_back_counts_as_undone(self) -> None:
        mp3 = self.track("01.mp3")
        rb.simulate_run(self.album, self.back_up(mp3))
        report = self.undo()
        self.assertEqual([str(t.status) for t in report.tracks], ["undone"])
        self.assertEqual(rb.lyrics_frames(mp3), {})
        lines = _report(report, self.album)
        self.assertEqual(_row_status(lines, "01.mp3"), "undone")
        self.assertEqual(
            lines[-1], "undone 1 · already undone 0 · errors 0 · unchanged 0"
        )

    def test_a_track_whose_only_change_is_a_sidecar_counts_as_undone(self) -> None:
        cases = {
            "rewritten": lambda mp3: mp3.with_suffix(".txt").write_bytes(b"edited\n"),
            "added": lambda mp3: mp3.with_suffix(".lrc").write_bytes(b"[00:01.00]x\n"),
            "removed": lambda mp3: mp3.with_suffix(".txt").unlink(),
            "linked": lambda mp3: _relink(mp3.with_suffix(".txt")),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.album = self.tmp / name
                self.album.mkdir()
                mp3 = self.track("01.mp3", txt=_TXT)
                before = rb.snapshot(mp3)
                self.back_up(mp3)
                change(mp3)
                report = self.undo()
                self.assertEqual([str(t.status) for t in report.tracks], ["undone"])
                self.assertFalse(report.tracks[0].saved)
                self.assertEqual(rb.snapshot(mp3), before)

    def test_a_link_left_as_the_backup_found_it_counts_as_unchanged(self) -> None:
        slot = self.linked_track()
        report = self.undo()
        self.assertEqual([str(t.status) for t in report.tracks], ["unchanged"])
        self.assertEqual(
            Path(str(slot.readlink()).removeprefix("\\\\?\\")), self.tmp / "shared.txt"
        )

    def test_a_link_put_back_counts_as_undone(self) -> None:
        slot = self.linked_track()
        slot.unlink()
        slot.symlink_to(self.tmp / "elsewhere.txt")
        report = self.undo()
        self.assertEqual([str(t.status) for t in report.tracks], ["undone"])
        self.assertEqual(
            Path(str(slot.readlink()).removeprefix("\\\\?\\")), self.tmp / "shared.txt"
        )

    def test_an_unchanged_track_is_still_marked_undone_in_the_record(self) -> None:
        manifest = self.back_up(self.track("01.mp3"), self.track("02.mp3"))
        self.run_first_track_only(manifest)
        report = self.undo()
        self.assertEqual(
            [str(t.status) for t in report.tracks], ["undone", "unchanged"]
        )
        record = self.manifest(manifest.run_id)
        self.assertEqual([t.undone for t in record.tracks], [True, True])
        self.assertIs(record.state, lr.RunState.UNDONE)
        again = self.undo()
        self.assert_statuses(again, *[lr.UndoStatus.ALREADY_UNDONE] * 2)

    def test_an_unchanged_track_is_not_named_as_restored(self) -> None:
        manifest = self.back_up(self.track("01.mp3"), self.track("02.mp3"))
        self.run_first_track_only(manifest)
        # Only a track undo wrote to can have overwritten a newer run's change.
        self.assertEqual(
            lyrics_undo_mode.restored_paths(self.undo().tracks), ("01.mp3",)
        )

    def linked_track(self) -> Path:
        """A backed-up track whose ``.txt`` slot is a link to a file outside the album."""
        shared = self.tmp / "shared.txt"
        shared.write_text(_TXT, encoding="utf-8", newline="")
        mp3 = self.track("01.mp3")
        slot = mp3.with_suffix(".txt")
        slot.symlink_to(shared)
        self.back_up(mp3)
        return slot

    def run_first_track_only(self, manifest: lr.Manifest) -> None:
        """Run *manifest*'s first track; record the second as one the run found nothing for."""
        first, second = manifest.tracks
        ran = rb.simulate_run(
            self.album, dataclasses.replace(manifest, tracks=(first,))
        )
        nothing = lr.TrackOutcome(lr.OutcomeStatus.NOT_FOUND)
        tracks = (ran.tracks[0], dataclasses.replace(second, after=nothing))
        finished = dataclasses.replace(ran, tracks=tracks)
        lyrics_manifest.write_manifest(
            lr.run_folder(self.album, manifest.run_id), finished
        )


def _relink(slot: Path) -> None:
    """Replace the file at *slot* with a link to a file beside it."""
    target = slot.with_name("other.txt")
    target.write_text("another\n", encoding="utf-8", newline="")
    slot.unlink()
    slot.symlink_to(target.name)


class StoppedRunUndoTest(cli_fakes.RealWiringCliCase):
    """A run stopped on its second track, then undone through the entry point."""

    def setUp(self) -> None:
        """Build the album and answer its first track."""
        super().setUp()
        fixtures.build_album(self.album, TRACKS)
        self.providers = run_fakes.table({"The Keeper": fixtures.LIGHTHOUSE_LRC})

    def test_a_stopped_runs_undo_counts_only_the_reached_tracks(self) -> None:
        stopped: list[bool] = []

        def write_manifest(run_dir: Path, manifest: lr.Manifest) -> None:
            # A Ctrl-C lands as track 2's outcome is recorded: the record finishes,
            # then the run stops before track 3.
            reached = manifest.tracks[_STOPPED_AT].after is not None
            if reached and not stopped:
                stopped.append(True)
                signal.raise_signal(signal.SIGINT)
            lyrics_manifest.write_manifest(run_dir, manifest)

        self.overrides["write_manifest"] = write_manifest
        ran = self.run_album()
        self.assertEqual(ran.code, album.EXIT_INTERRUPTED, ran.stderr)
        del self.overrides["write_manifest"]
        undo = self.run_album("--mode", "undo")
        self.assertEqual(undo.code, album.EXIT_OK, undo.stderr)
        lines = undo.stdout.splitlines()
        self.assertEqual(_row_status(lines, "01 Keeper.mp3"), "undone")
        self.assertEqual(_row_status(lines, "02 Orchard.mp3"), "undone")
        self.assertEqual(_row_status(lines, "03 Mill.mp3"), "unchanged")
        self.assertIn("undone 2 · already undone 0 · errors 0 · unchanged 1", lines)

    def test_the_counts_line_keeps_the_dock_pattern(self) -> None:
        found = self.run_album()
        self.assertEqual(found.code, album.EXIT_OK, found.stderr)
        undo = self.run_album("--mode", "undo")
        self.assertEqual(undo.code, album.EXIT_OK, undo.stderr)
        dock = json.loads(DOCK_MANIFEST.read_text(encoding="utf-8"))
        pattern = re.compile(dock["actions"]["undo"]["summary"]["pattern"])
        (counts,) = [line for line in undo.stdout.splitlines() if pattern.match(line)]
        matched = pattern.match(counts)
        assert matched is not None  # narrows: the line was chosen by this match
        self.assertEqual(matched["undone"], "2")
        self.assertEqual(matched["already"], "0")
        self.assertEqual(matched["errors"], "0")
        self.assertTrue(counts.endswith(" · unchanged 1"), counts)


if __name__ == "__main__":  # pragma: no cover - run directly; the gate uses test_album
    unittest.main()
