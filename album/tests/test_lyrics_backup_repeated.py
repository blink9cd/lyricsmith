"""A backup's frame export is read back past the lyrics cap, but never without a bound.

An export the backup wrote holds one stamp a line, so it is always read back, however
far over the cap: undo restores it. One edited so its stamps repeat its lines past the
most an export may hold is refused, as any export the backup did not write is. Every
lyric here is invented.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent / "src")]

import fixtures  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_manifest  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_model as lm  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_records as lr  # noqa: E402 - import follows the sys.path bootstrap above
import run_builders as rb  # noqa: E402 - import follows the sys.path bootstrap above
import tag_builders as tb  # noqa: E402 - import follows the sys.path bootstrap above


class RepeatedExportTest(rb.UndoCase):
    """What undo reads from a SYLT frame's LRC export."""

    def stripped(self, frame: lm.FrameRecord) -> tuple[Path, Path]:
        """A track that held *frame*, backed up and rewritten; it and its LRC export."""
        track = self.track("01.mp3", (frame,))
        manifest = self.back_up(track)
        rb.simulate_run(self.album, manifest)
        before = manifest.tracks[0].before
        assert before is not None
        (export,) = before.frames
        self.assertIsNone(export.exact)
        return track, lr.run_folder(self.album, manifest.run_id) / export.file

    def test_an_export_over_the_cap_is_restored_whole(self) -> None:
        frame = tb.sylt(*((ms, "la " * 99 + "la") for ms in range(300)))
        track, _export = self.stripped(frame)
        self.assert_statuses(self.undo(), lr.UndoStatus.UNDONE)
        self.assertEqual(list(rb.lyrics_frames(track)), [frame])

    def test_one_edited_to_repeat_without_end_is_the_tracks_error(self) -> None:
        track, export = self.stripped(tb.sylt((1000, "la la")))
        export.write_text(fixtures.repeated_lrc(), encoding="utf-8", newline="")
        untouched = rb.snapshot(track)
        with mock.patch.object(lyrics_manifest, "MAX_MANIFEST_BYTES", 100_000):
            report = self.undo()
        self.assert_statuses(report, lr.UndoStatus.ERROR)
        self.assertIn("too large", rb.undo_error(report.tracks[0]))
        self.assertEqual(rb.snapshot(track), untouched)

    def test_a_frame_whose_own_text_repeats_is_kept_exactly(self) -> None:
        frame = tb.sylt((1000, "[00:01.00]" * 700 + "la " * 99 + "la"))
        track = self.track("01.mp3", (frame,))
        with mock.patch.object(lyrics_manifest, "MAX_MANIFEST_BYTES", 100_000):
            manifest = self.back_up(track)
            rb.simulate_run(self.album, manifest)
            self.assert_statuses(self.undo(), lr.UndoStatus.UNDONE)
        self.assertEqual(list(rb.lyrics_frames(track)), [frame])


if __name__ == "__main__":
    unittest.main()
