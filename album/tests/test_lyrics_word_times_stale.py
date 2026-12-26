"""A `.ttml` that `sync` wrote never outlives its `.lrc`, whichever mode changes it.

Each test puts a current one beside the keeper, drives one mode through the entry point,
and looks again: this tool's file is gone and said to be, on stderr; a person's stays. It
is gone and said to be, too, when a later step of the same change fails, the run is
interrupted, or its report is lost.
"""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Callable
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent), str(_HERE.parent / "src")]

import album  # noqa: E402 - import follows the sys.path bootstrap above
import cli_fakes  # noqa: E402 - import follows the sys.path bootstrap above
import fixtures  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_expand as lx  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_expand_mode as em  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_fetch  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_model as lm  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_sidecar as lsc  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_word_notes as wn  # noqa: E402 - import follows the sys.path bootstrap above
import lyricsmith_word_times as wt  # noqa: E402 - on sys.path once album is imported
from test_lyrics_report_lost import ClosingStream  # noqa: E402 - follows the bootstrap
from test_lyrics_run_unchanged import UnchangedCase  # noqa: E402 - follows the bootstrap

_TIMED = (
    "[by:machine timed]\n"
    "[00:01.000]A gull on the railing counts the boats\n"
    "[00:04.000]the tide comes in the tide goes out\n"
)
_EXPANDED = _TIMED + "[00:09.000]the tide comes in the tide goes out\n"
_THEIRS = b"<tt>timed by hand</tt>\n"
_REMOVED = "removed 01 Keeper.ttml: its word times were of an earlier .lrc\n"


class StaleWordsCase(UnchangedCase):
    """The keeper, its machine-timed `.lrc` embedded, and a `.ttml` made from it."""

    def setUp(self) -> None:
        super().setUp()
        self.mp3 = self.keeper(lrc=_TIMED)[0]
        self.lrc = self.mp3.with_suffix(".lrc")
        self.ttml = self.mp3.with_suffix(".ttml")
        self.run_ok("--offline")

    def seal(self) -> None:
        """Put a current `.ttml` of this tool's beside the `.lrc` as it is now."""
        lrc = wt.digest(self.lrc.read_bytes())
        self.ttml.write_bytes(wt.sealed("1.0", lrc, b"<tt/>\n"))

    def assert_dropped(self, change: Callable[[], cli_fakes.Result]) -> None:
        """*change* removes a current `.ttml` and says so once."""
        self.seal()
        result = change()
        self.assertFalse(self.ttml.exists(), result.stderr)
        # Beside the album's other tracks, not in a folder of its own: no folder named.
        said = [line for line in result.stderr.splitlines(True) if _REMOVED in line]
        self.assertEqual(said, [_REMOVED], result.stderr)
        self.assertNotIn(".ttml", result.stdout)

    def expand(self) -> cli_fakes.Result:
        """--mode expand, the last line copied."""
        staged = self.tmp / "staged.lrc"
        staged.write_text(_EXPANDED, encoding="utf-8", newline="")
        argv = ("--mode", "expand", "--track", str(self.mp3), "--lrc-from")
        result = self.run_album(*argv, str(staged))
        self.assertEqual(result.code, em.EXIT_WRITTEN, result.stderr)
        return result

    def strip(self) -> cli_fakes.Result:
        """--mode strip."""
        return self.run_ok("--mode", "strip")


class EachModeTest(StaleWordsCase):
    def test_the_run_sync_embeds_with_leaves_it_current(self) -> None:
        self.seal()
        before = self.ttml.read_bytes()
        result = self.run_ok("--offline")
        self.assertEqual(self.ttml.read_bytes(), before)
        self.assertNotIn(".ttml", result.stderr)

    def test_a_sidecar_written_from_the_frames_drops_it(self) -> None:
        def rewrite() -> cli_fakes.Result:
            self.lrc.unlink()
            return self.run_ok("--offline")

        self.assert_dropped(rewrite)
        self.assertTrue(self.lrc.exists())

    def test_a_renamed_lrc_drops_it(self) -> None:
        # Stripped first: from lyrics frames, the run would write the .lrc again.
        self.strip()
        self.lrc.write_text("words with no stamps\n", encoding="utf-8", newline="")
        self.assert_dropped(lambda: self.run_ok("--offline"))
        self.assertFalse(self.lrc.exists())
        self.assertTrue(self.mp3.with_suffix(".txt").exists())

    def test_an_expansion_drops_it(self) -> None:
        self.assert_dropped(self.expand)

    def test_a_strip_drops_it(self) -> None:
        self.assert_dropped(self.strip)

    def test_an_undo_drops_it(self) -> None:
        self.expand()
        self.assert_dropped(lambda: self.run_ok("--mode", "undo"))
        self.assertEqual(self.lrc.read_text(encoding="utf-8"), _TIMED)

    def test_a_persons_file_stays_through_them_all(self) -> None:
        self.ttml.write_bytes(_THEIRS)
        self.expand()
        self.run_ok("--mode", "undo")
        self.strip()
        self.assertEqual(self.ttml.read_bytes(), _THEIRS)

    def test_one_that_cannot_be_removed_is_a_warning(self) -> None:
        self.seal()
        refused = OSError(13, "Permission denied")
        with mock.patch.object(wt, "drop_stale", side_effect=refused):
            result = self.run_album("--mode", "strip")
        self.assertEqual(result.code, album.EXIT_OK)
        self.assertIn(
            "warning: could not remove the stale 01 Keeper.ttml", result.stderr
        )
        self.assertFalse(self.lrc.exists())
        self.assertEqual(wn.take_notes(self.album), ())


class LaterFailureTest(StaleWordsCase):
    """The `.lrc` changed, then the `.txt` beside it could not be removed."""

    def setUp(self) -> None:
        super().setUp()
        self.txt = self.mp3.with_suffix(".txt")

    def refuse_txt(self) -> mock._patch[mock.MagicMock]:
        """Every removal of the track's `.txt` refused, any other made."""
        unlink = Path.unlink

        def refuse(path: Path, missing_ok: bool = False) -> None:
            if path == self.txt:
                raise PermissionError(13, "Permission denied")
            unlink(path, missing_ok=missing_ok)

        return mock.patch.object(Path, "unlink", autospec=True, side_effect=refuse)

    def assert_dropped_though(self, change: Callable[[], cli_fakes.Result]) -> None:
        """*change*, its `.txt` removal refused, still drops the `.ttml` and says so."""
        self.txt.write_text("words with no stamps\n", encoding="utf-8", newline="")
        with self.refuse_txt():
            self.assert_dropped(change)
        self.assertTrue(self.txt.exists())

    def assert_write_drops(self, write: Callable[[lm.Lyrics], object]) -> None:
        """*write*, called alone since a run clears the `.txt` before it, drops it too."""
        self.txt.write_text("words with no stamps\n", encoding="utf-8", newline="")
        self.seal()
        lyrics = lm.SyncedLyrics((lm.SyncedLine(1000, "A gull"),))
        with self.refuse_txt(), self.assertRaises(PermissionError):
            write(lyrics)
        self.assertFalse(self.ttml.exists())
        self.assertEqual(wn.take_notes(self.album), (_REMOVED.rstrip("\n"),))

    def test_a_sidecar_write(self) -> None:
        self.assert_write_drops(lambda lyrics: lsc.write_sidecar(self.mp3, lyrics))

    def test_a_staged_write(self) -> None:
        staged = _EXPANDED.encode()
        self.assert_write_drops(
            lambda lyrics: lx.write_staged(staged, self.mp3, lyrics)
        )
        self.assertEqual(self.lrc.read_bytes(), staged)

    def test_a_normalize(self) -> None:
        # No plan today removes another file after a rename, so this one is made up.
        planned = lsc.SidecarState(
            None,
            renamed=(lsc.SidecarRename(self.lrc.name, "kept.txt"),),
            removed=(self.txt.name,),
        )
        with mock.patch.object(lsc, "plan_sidecars", return_value=planned):
            self.assert_write_drops(
                lambda _lyrics: lsc.normalize_sidecars(
                    self.mp3, album=self.album, apply=True
                )
            )
        self.assertFalse(self.lrc.exists())

    def test_a_strip(self) -> None:
        def strip() -> cli_fakes.Result:
            result = self.run_album("--mode", "strip")
            self.assertEqual(result.code, album.EXIT_TRACK_ERRORS, result.stderr)
            return result

        self.assert_dropped_though(strip)
        self.assertFalse(self.lrc.exists())

    def test_an_undo(self) -> None:
        def undo() -> cli_fakes.Result:
            result = self.run_album("--mode", "undo")
            self.assertEqual(result.code, album.EXIT_TRACK_ERRORS, result.stderr)
            return result

        self.expand()
        self.assert_dropped_though(undo)
        self.assertEqual(self.lrc.read_text(encoding="utf-8"), _TIMED)


class InterruptedTest(StaleWordsCase):
    def test_a_ctrl_c_after_the_drop_still_names_it(self) -> None:
        def fetch(
            query: lm.TrackQuery, *args: object, **options: object
        ) -> lm.FetchResult:
            """The real fetch, a Ctrl-C landing in the second track's."""
            if query.title == "The Mill":
                self.assertFalse(self.ttml.exists())
                raise KeyboardInterrupt
            return lyrics_fetch.fetch_lyrics(query, *args, **options)  # type: ignore[arg-type] # the stage's own arguments, passed on

        def interrupted() -> cli_fakes.Result:
            self.lrc.unlink()
            self.overrides["fetch"] = fetch
            result = self.run_album("--offline")
            self.assertEqual(result.code, album.EXIT_INTERRUPTED, result.stderr)
            return result

        self.assert_dropped(interrupted)
        self.assertEqual(wn.take_notes(self.album), ())

    def test_a_ctrl_c_as_the_lrc_is_renamed_still_drops_it(self) -> None:
        replace = Path.replace

        def landed(path: Path, target: Path) -> Path:
            """The real rename, a Ctrl-C landing just after the .lrc's."""
            moved = replace(path, target)
            if path == self.lrc:
                raise KeyboardInterrupt
            return moved

        def interrupted() -> cli_fakes.Result:
            with mock.patch.object(Path, "replace", landed):
                result = self.run_album("--offline")
            self.assertEqual(result.code, album.EXIT_INTERRUPTED, result.stderr)
            return result

        self.run_ok("--mode", "strip")
        self.lrc.write_text("words with no stamps\n", encoding="utf-8", newline="")
        self.assert_dropped(interrupted)
        self.assertFalse(self.lrc.exists())


class NoWorkingFolderTest(StaleWordsCase):
    """The working folder a relative --album is read from was removed."""

    def gone(self) -> mock._patch[mock.MagicMock]:
        """`os.path.realpath` raising on relative paths once `.ttml` is gone."""
        real = os.path.realpath

        def realpath(path: os.PathLike[str] | str) -> str:
            if self.ttml.exists() or os.path.isabs(path):
                return real(path)
            raise FileNotFoundError(2, "No such file or directory")

        return mock.patch.object(os.path, "realpath", side_effect=realpath)

    def test_the_run_keeps_its_exit_code_and_its_lines(self) -> None:
        self.seal()
        argv = ("--album", self.album.name, "--mode", "strip")
        with contextlib.chdir(self.album.parent), self.gone():
            result = self.main(*argv)
        self.assertEqual(result.code, album.EXIT_OK, result.stderr)
        self.assertFalse(self.ttml.exists())
        self.assertIn(f"{self.mp3.parent.name}: {_REMOVED}", result.stderr)

    def test_no_line_is_kept_for_the_next_call(self) -> None:
        with mock.patch.object(wn, "drop_noted", return_value=("a line",)):
            wn.drop_stale_words(self.mp3)
        relative = Path(self.album.name)
        with self.gone():
            said = wn.take_notes(relative)
        self.assertEqual(said, (f"{self.mp3.parent.name}: a line",))
        self.assertEqual(wn.take_notes(self.album), ())


class TwoDiscsTest(UnchangedCase):
    """Two discs holding the same file name: each line says whose `.ttml` it means."""

    def strip_both(self) -> list[str]:
        """--mode strip over both, each with a current `.ttml`; stderr's lines."""
        discs = ("Live/Disc 1", "Studio/Disc 1")
        specs = [fixtures.TrackSpec(f"{d}/01 Keeper.mp3", lrc=_TIMED) for d in discs]
        for mp3 in fixtures.build_album(self.album, tuple(specs)):
            lrc = wt.digest(mp3.with_suffix(".lrc").read_bytes())
            mp3.with_suffix(".ttml").write_bytes(wt.sealed("1.0", lrc, b"<tt/>\n"))
        return self.run_ok("--mode", "strip").stderr.splitlines()

    def test_each_removal_names_its_folder(self) -> None:
        line = _REMOVED.rstrip("\n")
        self.assertEqual(
            self.strip_both()[-2:],
            [f"Live/Disc 1: {line}", f"Studio/Disc 1: {line}"],
        )

    def test_each_warning_names_its_folder(self) -> None:
        refused = OSError(13, "Permission denied")
        with mock.patch.object(wt, "drop_stale", side_effect=refused):
            lines = self.strip_both()
        warning = (
            "warning: could not remove the stale 01 Keeper.ttml: Permission denied"
        )
        self.assertEqual(
            lines[-2:], [f"Live/Disc 1: {warning}", f"Studio/Disc 1: {warning}"]
        )

    def test_a_track_not_under_the_album_names_its_own_folder(self) -> None:
        with mock.patch.object(wn, "drop_noted", return_value=("a line",)):
            wn.drop_stale_words(self.tmp / "elsewhere" / "01 Keeper.mp3")
        self.assertEqual(wn.take_notes(self.album), ("elsewhere: a line",))


class LostReportTest(StaleWordsCase):
    """The lines and the exit code do not depend on what else could be printed."""

    def strip_with(
        self,
        *,
        stdout: ClosingStream | None = None,
        stderr: ClosingStream | None = None,
    ) -> cli_fakes.Result:
        """--mode strip of a track with a current `.ttml`, printing to the streams given."""
        self.seal()
        argv = ("--album", str(self.album), "--mode", "strip")
        result = self.main(*argv, stdout=stdout, stderr=stderr)
        self.assertFalse(self.ttml.exists())
        return result

    def test_a_summary_that_cannot_be_printed_still_names_it(self) -> None:
        result = self.strip_with(stdout=ClosingStream(""))
        self.assertEqual(result.code, album.EXIT_RECORD_NOT_WRITTEN)
        self.assertIn(_REMOVED, result.stderr)

    def test_a_line_that_cannot_be_printed_changes_no_exit_code(self) -> None:
        result = self.strip_with(stderr=ClosingStream("removed 01 Keeper.ttml"))
        self.assertEqual(result.code, album.EXIT_OK)
        self.assertEqual(wn.take_notes(self.album), ())
