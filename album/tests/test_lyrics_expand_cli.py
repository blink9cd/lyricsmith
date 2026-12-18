"""`--mode expand` end to end: a re-timed expanded text written over a machine-timed one.

The sweep's expansion copies each line a track's transcript sings again into its
machine-timed text, has sync time the expanded text on a staged copy, and hands the
staged `.lrc` to this mode. The mode takes it only when it is timed, labeled machine
timed, and holds nothing but the track's own lines, every one of them in order, so it
can only add copies. It writes the timed and untimed frames afresh and the library's
`.lrc` as staged, label and all, backed up so undo puts everything back. Each test
drives the entry point with its real wiring; every title and lyric is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent), str(_HERE.parent / "src")]

import album  # noqa: E402 - import follows the sys.path bootstrap above
import cli_fakes  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_backup  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_expand_mode as em  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_manifest  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_model as lm  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_records as lr  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_tags  # noqa: E402 - import follows the sys.path bootstrap above
import run_builders as rb  # noqa: E402 - import follows the sys.path bootstrap above
import run_fakes  # noqa: E402 - import follows the sys.path bootstrap above
import tag_builders  # noqa: E402 - import follows the sys.path bootstrap above
from test_lyrics_run_fresh_unlike import raw  # noqa: E402 - import follows the sys.path bootstrap above
from test_lyrics_run_unchanged import UnchangedCase  # noqa: E402 - import follows the sys.path bootstrap above

#: The label sync writes atop each file it times.
_HEADER = (
    "[re:lyricsmith sync 0.0.0; demucs 0.0.0 htdemucs; "
    "torchaudio 0.0.0 WAV2VEC2_ASR_BASE_960H]\n"
    "[by:machine timed]\n"
)
#: The keeper's machine-timed text: a verse, a blank line, a chorus written once.
_LINES = (
    "[00:01.000]A gull on the railing counts the boats\n"
    "[00:04.000]\n"
    "[00:04.000]the tide comes in the tide goes out\n"
    "[00:07.000]and the harbor lights are low\n"
)
_TIMED = _HEADER + _LINES
#: A provider's untimed text of the keeper, worded apart from the machine-timed one.
_PROVIDER = "A gull upon the railing counted boats\nthe tide came in and out\n"
#: The same text expanded and re-timed: the chorus copied where it was sung again.
_EXPANDED = (
    _HEADER
    + "[00:01.200]A gull on the railing counts the boats\n"
    + "[00:04.100]\n"
    + "[00:04.100]the tide comes in the tide goes out\n"
    + "[00:07.300]and the harbor lights are low\n"
    + "[00:11.000]the tide comes in the tide goes out\n"
    + "[00:14.000]and the harbor lights are low\n"
)


def _synced(text: str) -> lm.SyncedLyrics:
    """*text* parsed, narrowed to the synced lyrics every caller here gives it."""
    lyrics = lm.parse_lrc(text)
    assert isinstance(lyrics, lm.SyncedLyrics)
    return lyrics


class ExpandCase(UnchangedCase):
    """The keeper with its machine-timed `.lrc` embedded by an offline run, and a stage."""

    def setUp(self) -> None:
        """Build and embed the keeper; name the staged `.lrc` outside the album."""
        super().setUp()
        self.paths = self.keeper(lrc=_TIMED)
        self.run_ok("--offline")
        self.mp3 = self.paths[0]
        self.lrc = self.mp3.with_suffix(".lrc")
        self.staged = self.tmp / "staging" / self.lrc.name
        self.staged.parent.mkdir()

    def expand(self, staged: str | None, *extra: str) -> cli_fakes.Result:
        """Expand the keeper from *staged* (None: no file at all), with *extra*."""
        if staged is not None:
            self.staged.write_text(staged, encoding="utf-8", newline="")
        return self.run_album(
            "--mode",
            "expand",
            "--track",
            str(self.mp3),
            "--lrc-from",
            str(self.staged),
            *extra,
        )

    def runs(self) -> int:
        """How many runs the album holds."""
        return len(lyrics_backup.runs_newest_first(self.album))


class WrittenTest(ExpandCase):
    """An expanded text is written to both frames and the `.lrc`, and undo takes it back."""

    def test_the_expansion_is_written_recorded_and_undone(self) -> None:
        # The provider's untimed text, in words the timed text does not hold.
        tag_builders.plant_frames(self.mp3, [tag_builders.uslt(_PROVIDER)])
        self.assertEqual(self.untimed(), _PROVIDER)
        before = (rb.snapshots(self.paths), raw(self.paths))
        changed = self.tmp / "changed.txt"
        result = self.expand(_EXPANDED, "--changed-list", str(changed))
        self.assertEqual(result.code, em.EXIT_WRITTEN, result.stdout + result.stderr)
        # The timed frame and the untimed frame both hold the expanded text.
        self.assertEqual(self.embedded(self.mp3), _synced(_EXPANDED))
        self.assertEqual(self.untimed(), _synced(_EXPANDED).plain_text())
        # The library's .lrc is the staged file, its machine label kept.
        self.assertEqual(self.lrc.read_text(encoding="utf-8"), _EXPANDED)
        outcome = self.keeper_after()
        self.assertEqual(
            (outcome.status, outcome.source, outcome.kind),
            (lr.OutcomeStatus.WRITTEN, lm.Source.MACHINE_TIMED, lm.LyricsKind.SYNCED),
        )
        self.assertEqual([t.path for t in self.newest_run_tracks()], [self.mp3.name])
        self.assertEqual(changed.read_text("utf-8"), f"{self.mp3}\n")
        self.assertIn(em.GENIUS_LABEL, result.stdout)
        undone = self.run_album("--mode", "undo")
        self.assertEqual(undone.code, album.EXIT_OK, undone.stdout + undone.stderr)
        self.assertEqual((rb.snapshots(self.paths), raw(self.paths)), before)
        self.assertEqual(self.untimed(), _PROVIDER)
        self.assertEqual(self.lrc.read_text(encoding="utf-8"), _TIMED)

    def untimed(self) -> str:
        """The keeper's one untimed frame's text."""
        frames = lyrics_tags.read_tags(self.mp3).frames
        (untimed,) = [f.payload for f in frames if f.kind is lm.FrameKind.USLT]
        assert isinstance(untimed, str)
        return untimed

    def test_a_later_offline_run_leaves_the_expansion_as_it_is(self) -> None:
        self.assertEqual(self.expand(_EXPANDED).code, em.EXIT_WRITTEN)
        self.run_ok("--offline")
        self.assert_unchanged(self.keeper_after())
        self.assertEqual(self.lrc.read_text(encoding="utf-8"), _EXPANDED)

    def test_a_txt_left_beside_the_track_is_removed_by_the_write(self) -> None:
        self.assertEqual(self.expand(_EXPANDED).code, em.EXIT_WRITTEN)
        # Expanded again: its frames already hold the text, so nothing is stripped,
        # and the write itself removes the stray .txt.
        txt = self.mp3.with_suffix(".txt")
        txt.write_text("stray words\n", encoding="utf-8", newline="")
        result = self.expand(_EXPANDED)
        self.assertEqual(result.code, em.EXIT_WRITTEN, result.stdout + result.stderr)
        self.assertFalse(txt.exists())
        self.assertEqual(self.lrc.read_text(encoding="utf-8"), _EXPANDED)

    def newest_run_tracks(self) -> list[lr.ManifestTrack]:
        """The tracks the newest run backed up."""
        run_dir = lyrics_backup.select_run(self.album, None)
        return list(lyrics_manifest.read_manifest(run_dir).tracks)


class RefusedTest(ExpandCase):
    """A staged `.lrc` that would do more than add copies is refused, nothing written."""

    def assert_refused(self, result: cli_fakes.Result, why: str) -> None:
        """*result* exited refused, said *why*, made no run and left the `.lrc`."""
        self.assertEqual(result.code, em.EXIT_REFUSED, result.stdout + result.stderr)
        self.assertIn(why, result.stderr)
        self.assertEqual(self.runs(), 1)
        self.assertEqual(self.lrc.read_text(encoding="utf-8"), _TIMED)

    def test_an_unlabeled_lrc_is_refused(self) -> None:
        unlabeled = _EXPANDED.replace("[by:machine timed]\n", "")
        self.assert_refused(self.expand(unlabeled), em.STAGED_NOT_LABELED)

    def test_an_untimed_lrc_is_refused(self) -> None:
        self.assert_refused(self.expand("the tide comes in\n"), em.STAGED_NOT_TIMED)

    def test_a_line_not_in_the_text_is_refused(self) -> None:
        other = _EXPANDED + "[00:17.000]a line the track never held\n"
        self.assert_refused(self.expand(other), em.NOT_ONLY_COPIES)

    def test_a_line_of_the_text_left_out_is_refused(self) -> None:
        shorter = _EXPANDED.replace(
            "[00:01.200]A gull on the railing counts the boats\n", ""
        )
        self.assert_refused(self.expand(shorter), em.NOT_ONLY_COPIES)

    def test_lines_out_of_order_are_refused(self) -> None:
        swapped = _HEADER + (
            "[00:01.000]the tide comes in the tide goes out\n"
            "[00:04.000]A gull on the railing counts the boats\n"
            "[00:07.000]and the harbor lights are low\n"
        )
        self.assert_refused(self.expand(swapped), em.NOT_ONLY_COPIES)

    def test_a_track_whose_text_is_not_machine_timed_is_refused(self) -> None:
        self.lrc.write_text(_LINES, encoding="utf-8", newline="")
        result = self.expand(_EXPANDED)
        self.assertEqual(result.code, em.EXIT_REFUSED, result.stdout + result.stderr)
        self.assertIn(em.NOT_MACHINE_TIMED, result.stderr)
        self.assertEqual(self.runs(), 1)

    def test_a_track_whose_text_is_untimed_is_refused(self) -> None:
        self.lrc.write_text(
            "the tide comes in the tide goes out\n", encoding="utf-8", newline=""
        )
        result = self.expand(_EXPANDED)
        self.assertEqual(result.code, em.EXIT_REFUSED, result.stdout + result.stderr)
        self.assertIn(em.NOT_MACHINE_TIMED, result.stderr)
        self.assertEqual(self.runs(), 1)

    def test_a_refusal_whose_changed_list_cannot_be_written_is_exit_3(self) -> None:
        # A folder where the list would go: a file cannot replace it.
        unwritable = self.tmp / "a-folder"
        unwritable.mkdir()
        unlabeled = _EXPANDED.replace("[by:machine timed]\n", "")
        result = self.expand(unlabeled, "--changed-list", str(unwritable))
        self.assertEqual(result.code, album.EXIT_RECORD_NOT_WRITTEN, result.stderr)
        self.assertIn(em.STAGED_NOT_LABELED, result.stderr)
        self.assertIn("could not write --changed-list", result.stderr)
        self.assertTrue(unwritable.is_dir())

    def test_a_track_whose_sidecar_cannot_be_read_is_refused(self) -> None:
        self.lrc.write_bytes(b"\xff\xfe\xfa")
        result = self.expand(_EXPANDED)
        self.assertEqual(result.code, em.EXIT_REFUSED, result.stdout + result.stderr)
        self.assertIn(em.UNREADABLE_TRACK, result.stderr)

    def test_a_staged_lrc_that_cannot_be_read_cannot_run(self) -> None:
        result = self.expand(None)
        self.assertEqual(result.code, album.EXIT_CANNOT_RUN, result.stderr)
        self.assertIn("--lrc-from cannot be read", result.stderr)
        self.assertEqual(self.runs(), 1)

    def test_a_text_changed_under_the_lock_is_the_tracks_error(self) -> None:
        shorter = _EXPANDED.replace(
            "[00:01.200]A gull on the railing counts the boats\n", ""
        )
        # The guard before the run is passed by force; the step's own refuses.
        with mock.patch.object(
            em, "judge_staged", side_effect=lambda _now, staged: staged.lyrics
        ):
            result = self.expand(shorter)
        self.assertEqual(result.code, em.EXIT_ERROR, result.stdout + result.stderr)
        self.assertEqual(self.runs(), 2)
        self.assertEqual(self.keeper_after().status, lr.OutcomeStatus.ERROR)
        self.assertEqual(self.lrc.read_text(encoding="utf-8"), _TIMED)


class OptionsTest(ExpandCase):
    """The mode's options: what it needs, and what it and the other modes refuse."""

    def test_the_mode_needs_a_track_and_a_staged_lrc(self) -> None:
        for argv, missing in (
            (("--lrc-from", "x.lrc"), "--track"),
            (("--track", "x.mp3"), "--lrc-from"),
        ):
            with self.subTest(missing=missing):
                result = self.run_album("--mode", "expand", *argv)
                self.assertEqual(result.code, album.EXIT_CANNOT_RUN)
                self.assertIn(
                    f"{missing} is required with --mode expand", result.stderr
                )

    def test_the_mode_refuses_what_it_does_not_take(self) -> None:
        for argv in (
            ("--offline",),
            ("--run-id", "x"),
            ("--text-from", "x"),
            ("--heard-dir", "x"),
            ("--dry-run",),
        ):
            with self.subTest(option=argv[0]):
                result = self.expand(_EXPANDED, *argv)
                self.assertEqual(result.code, album.EXIT_CANNOT_RUN)
                self.assertIn(
                    f"{argv[0]} cannot be used with --mode expand", result.stderr
                )

    def test_every_other_mode_refuses_the_staged_lrc(self) -> None:
        for mode in ("run", "undo", "check", "strip", "paste", "fix-text"):
            with self.subTest(mode=mode):
                result = self.run_album("--mode", mode, "--lrc-from", "x.lrc")
                self.assertEqual(result.code, album.EXIT_CANNOT_RUN)
                self.assertIn(
                    f"--lrc-from cannot be used with --mode {mode}", result.stderr
                )

    def test_the_frame_is_written_under_the_lang(self) -> None:
        result = self.expand(_EXPANDED, "--lang", "fra")
        self.assertEqual(result.code, em.EXIT_WRITTEN, result.stdout + result.stderr)
        frames = lyrics_tags.read_tags(self.mp3).frames
        self.assertEqual({frame.lang for frame in frames}, {"fra"})
        self.assertNotEqual(run_fakes.LANG, "fra")
