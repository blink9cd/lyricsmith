"""``sweep --mode expand``: each listed track's text expanded, staged, re-timed and handed on.

`main` runs over an invented library of machine-timed tracks, a hearing log and a track
list, with both children faked (`expand_fixtures.FakeChildren`): sync times the staged
copy's ``.txt``, and the album tool's ``--mode expand`` is only asked, never run, so no
test writes the library. Every name and word here is invented.
"""

from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402, F401 - import follows the sys.path bootstrap above
import expand_fixtures as ef  # noqa: E402 - import follows the sys.path bootstrap above
import hear_fixtures as hf  # noqa: E402 - import follows the sys.path bootstrap above
import repeat_fixtures as rf  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_child  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_expand as se  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_fixtures as sf  # noqa: E402 - import follows the sys.path bootstrap above


def library_bytes(root: Path) -> dict[str, bytes]:
    """Every file under *root*, by its relative path: what the library holds."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class PreviewTest(ef.ExpandCase):
    """``--preview`` writes each expanded text into ``--out`` and runs no child."""

    def test_the_expanded_text_is_staged_and_nothing_else_changes(self) -> None:
        track = self.song("01 Kettle.mp3", ef.SUNG_TWICE)
        self.listing(track)
        before = library_bytes(self.library)
        result = self.expand("--preview")
        self.assertEqual(result.code, 0, result.stderr)
        (staged,) = self.staged(".txt")
        self.assertEqual(staged.name, "01 Kettle.txt")
        self.assertEqual(staged.read_text(encoding="utf-8"), ef.EXPANDED)
        self.assertEqual(self.children.calls, [])
        self.assertEqual(self.staged(".mp3"), [])
        self.assertEqual(library_bytes(self.library), before)
        self.assertIn(f"previewed {track}: 2 lines copied", result.stdout)
        self.assertIn("expand: 0 expanded, 1 previewed,", result.stdout)


class ExpandRunTest(ef.ExpandCase):
    """Without ``--preview``: staged, timed by sync, then handed to the album tool."""

    def test_a_track_sung_twice_is_staged_timed_and_handed_on(self) -> None:
        track = self.song("01 Kettle.mp3", ef.SUNG_TWICE)
        self.listing(track)
        before = library_bytes(self.library)
        result = self.expand()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(self.children.tools(), ["sync.py", "album.py"])
        sync_call, album_call = self.children.calls
        (staged_mp3,) = self.staged(".mp3")
        self.assertEqual(self.children.texts, [ef.EXPANDED])
        self.assertEqual(sync_call[0], sys.executable)
        self.assertEqual(sync_call[2:], ["--mode", "run", "--path", str(staged_mp3)])
        self.assertEqual(
            album_call[2:],
            [
                "--album",
                str(self.album),
                "--mode",
                "expand",
                "--track",
                str(track),
                "--lrc-from",
                str(staged_mp3.with_suffix(".lrc")),
            ],
        )
        # The children get no Genius key, and the library is the album tool's to write.
        self.assertTrue(
            all("GENIUS_ACCESS_TOKEN" not in env for env in self.children.envs)
        )
        self.assertEqual(library_bytes(self.library), before)
        self.assertIn(f"expanded {track}: 2 lines copied", result.stdout)
        self.assertIn("expand: 1 expanded,", result.stdout)
        changed = self.staging / se.CHANGED_NAME
        self.assertEqual(changed.read_text(encoding="utf-8"), f"{track}\n")

    def test_a_track_in_no_album_folder_is_handed_on_with_its_own_folder(self) -> None:
        self.album = self.library / "Invented Artist"
        track = self.song("01 Loose.mp3", ef.VERSE + "carry me home across the river\n")
        self.listing(track)
        result = self.expand()
        self.assertEqual(result.code, 0, result.stderr)
        album_call = self.children.calls[1]
        self.assertEqual(sf.option_value(album_call, "--album"), str(self.album))
        self.assertIn(f"expanded {track}: 1 line copied", result.stdout)

    def test_a_track_heard_once_through_is_unchanged_and_runs_nothing(self) -> None:
        track = self.song("01 Kettle.mp3", ef.SUNG_ONCE)
        self.listing(track)
        result = self.expand()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(self.children.calls, [])
        self.assertEqual(self.staged(".txt"), [])
        self.assertIn(f"unchanged {track}: no line heard again", result.stdout)

    def test_sync_leaving_no_lrc_is_left_untimed_and_not_handed_on(self) -> None:
        track = self.song("01 Kettle.mp3", ef.SUNG_TWICE)
        self.listing(track)
        self.children.timed = False
        result = self.expand()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(self.children.tools(), ["sync.py"])
        self.assertIn(f"left untimed {track}", result.stdout)

    def test_a_failed_child_fails_its_track_and_the_walk_goes_on(self) -> None:
        first = self.song("01 Kettle.mp3", ef.SUNG_TWICE)
        second = self.song("02 Kettle.mp3", ef.SUNG_TWICE)
        third = self.song("03 Kettle.mp3", ef.SUNG_TWICE)
        self.listing(first, second, third)
        self.children.sync_codes = [1, 0, 0]
        self.children.album_codes = [4, 0]
        result = self.expand()
        self.assertEqual(result.code, 1, result.stderr)
        self.assertIn(f"failed {first}: sync exited 1", result.stdout)
        self.assertIn(f"failed {second}: the album tool exited 4", result.stdout)
        self.assertIn(f"expanded {third}", result.stdout)
        self.assertIn("expand: 1 expanded, 0 previewed,", result.stdout)
        changed = self.staging / se.CHANGED_NAME
        self.assertEqual(changed.read_text(encoding="utf-8"), f"{third}\n")

    def test_a_child_past_its_bound_or_never_reaped_is_a_failure(self) -> None:
        self.assertEqual(
            se.child_failure("sync", sweep_child.ChildResult(130, timed_out=True)),
            "sync ran past its bound",
        )
        self.assertEqual(
            se.child_failure("sync", sweep_child.ChildResult(None, pid=7)),
            "sync would not stop",
        )

    def test_ctrl_c_in_a_child_ends_the_walk(self) -> None:
        first = self.song("01 Kettle.mp3", ef.SUNG_TWICE)
        second = self.song("02 Kettle.mp3", ef.SUNG_TWICE)
        self.listing(first, second)
        self.children.interrupted = True
        result = self.expand()
        self.assertEqual(result.code, 130, result.stderr)
        self.assertEqual(len(self.children.calls), 1)
        self.assertIn("interrupted", result.stderr)
        self.assertIn("expand: 0 expanded,", result.stdout)

    def test_a_track_that_cannot_be_copied_fails(self) -> None:
        track = self.song("01 Kettle.mp3", ef.SUNG_TWICE)
        self.listing(track)
        with mock.patch.object(
            se, "open_regular", side_effect=PermissionError("permission denied")
        ):
            result = self.expand()
        self.assertEqual(result.code, 1, result.stderr)
        self.assertIn(f"failed {track}: it could not be staged", result.stdout)
        self.assertEqual(self.children.calls, [])

    def test_lang_is_forwarded_to_album_argv_and_duplicate_hearings_keep_first(
        self,
    ) -> None:
        argv = se.album_argv(
            self.album, self.album / "a.mp3", self.tmp / "a.lrc", lang="pol"
        )
        self.assertEqual(argv[-2:], ["--lang", "pol"])

        track = rf.machine_track(self.album, "01 Dup.mp3", ef.VERSE)
        first = rf.heard(track, ef.VERSE, ef.SUNG_TWICE)
        second = rf.heard(track, ef.VERSE, ef.VERSE)
        spellings = se.library_spellings(str(self.library), self.library.resolve())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            found = se.hearings_by_track((first, second), spellings, first.model)
        self.assertEqual(found[track.resolve()], first)
        self.assertIn("duplicate hearing", err.getvalue())

    def test_the_match_threshold_is_passed_to_the_matcher(self) -> None:
        misheard = ef.VERSE + (
            "carry me home across the rivers\ncarry me down to the silver seas\n"
        )
        track = self.song("01 Kettle.mp3", misheard)
        self.listing(track)
        result = self.expand("--preview")
        self.assertIn(f"previewed {track}: 2 lines copied", result.stdout)
        result = self.expand("--preview", "--match", "1")
        self.assertEqual(result.code, 0, result.stderr)
        self.assertIn(f"unchanged {track}: no line heard again", result.stdout)


class PassedOverTest(ef.ExpandCase):
    """A listed track the expansion cannot take is passed over, counted by why."""

    def test_each_reason_is_said_and_counted(self) -> None:
        changed = rf.machine_track(self.album, "01 Changed.mp3", ef.VERSE)
        hf.log(self.log, rf.heard(changed, hf.song("zo"), ef.SUNG_TWICE))
        unheard = rf.machine_track(self.album, "02 Unheard.mp3", ef.VERSE)
        untimed = sf.add_track(self.album, "03 Untimed.mp3", txt=ef.VERSE)
        hf.log(self.log, rf.heard(untimed, ef.VERSE, ef.SUNG_TWICE))
        outside = self.tmp / "elsewhere" / "04 Outside.mp3"
        missing = self.album / "05 Missing.mp3"
        # A record whose track is gone is never paired.
        hf.log(self.log, rf.heard(missing, ef.VERSE, ef.SUNG_TWICE))
        unreadable = sf.add_track(self.album, "06 Unreadable.mp3")
        unreadable.with_suffix(".lrc").write_bytes(b"\xff\xfe\xfa")
        hf.log(self.log, rf.heard(unreadable, ef.VERSE, ef.SUNG_TWICE))
        self.listing(changed, unheard, untimed, outside, missing, unreadable)
        result = self.expand()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(self.children.calls, [])
        for track, why in (
            (changed, "text changed since heard"),
            (unheard, "no hearing by the model"),
            (untimed, "no machine-timed text now"),
            (outside, "outside the library"),
            (missing, "track missing"),
            (unreadable, "text unreadable"),
        ):
            with self.subTest(why=why):
                self.assertIn(f"passed over {track}: {why}", result.stdout)
        self.assertIn("6 passed over", result.stdout)

    def test_a_hearing_by_another_model_is_no_hearing(self) -> None:
        track = rf.machine_track(self.album, "01 Kettle.mp3", ef.VERSE)
        hf.log(self.log, rf.heard(track, ef.VERSE, ef.SUNG_TWICE, model=hf.LARGE))
        self.listing(track)
        result = self.expand()
        self.assertIn(f"passed over {track}: no hearing by the model", result.stdout)

    def test_an_unreadable_log_file_is_said_and_the_rest_read(self) -> None:
        track = self.song("01 Kettle.mp3", ef.SUNG_TWICE)
        (self.log / ("0" * 64 + ".json")).write_text("{", encoding="utf-8", newline="")
        self.listing(track)
        result = self.expand("--preview")
        self.assertEqual(result.code, 0, result.stderr)
        self.assertIn("--hearing-log:", result.stderr)
        self.assertIn(f"previewed {track}", result.stdout)


class SetupTest(ef.ExpandCase):
    """What stops the mode before any track: each exit 2, nothing staged."""

    def setUp(self) -> None:
        """An empty log and an empty list."""
        super().setUp()
        hf.log(self.log)
        self.listing()

    def test_an_empty_list_stages_nothing_and_exits_0(self) -> None:
        result = self.expand()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertIn("expand: 0 expanded, 0 previewed,", result.stdout)

    def test_an_out_inside_the_library_is_refused(self) -> None:
        self.staging = self.library / "staging"
        result = self.expand()
        self.assertEqual(result.code, 2)
        self.assertIn("--out is inside the library", result.stderr)
        self.assertFalse(self.staging.exists())

    def test_a_log_that_is_not_a_folder_is_refused(self) -> None:
        self.log = self.tmp / "not-a-log"
        result = self.expand()
        self.assertEqual(result.code, 2)
        self.assertIn("--hearing-log is not a folder", result.stderr)

    def test_a_list_that_cannot_be_read_is_refused(self) -> None:
        self.tracks_from = self.tmp / "absent.txt"
        result = self.expand()
        self.assertEqual(result.code, 2)
        self.assertIn("--tracks-from cannot be read", result.stderr)

    def test_an_out_that_cannot_be_made_is_refused(self) -> None:
        self.staging = self.tracks_from / "under-a-file"
        result = self.expand()
        self.assertEqual(result.code, 2)
        self.assertIn("--out cannot be written", result.stderr)

    def test_a_log_that_cannot_be_listed_is_refused(self) -> None:
        with mock.patch.object(
            se, "list_hearings", side_effect=PermissionError("cannot list")
        ):
            result = self.expand()
        self.assertEqual(result.code, 2)
        self.assertIn("cannot be read", result.stderr)

    def test_a_changed_list_that_cannot_be_written_is_said(self) -> None:
        track = self.song("01 Kettle.mp3", ef.SUNG_TWICE)
        self.listing(track)
        self.staging.mkdir()
        (self.staging / se.CHANGED_NAME).mkdir()
        result = self.expand()
        self.assertEqual(result.code, 2, result.stderr)
        self.assertIn(se.CHANGED_NAME, result.stderr)


class OptionsTest(ef.ExpandCase):
    """The mode's options: required, refused elsewhere, bounded, and in the help."""

    def setUp(self) -> None:
        """An empty log and list: the options are judged before either is read."""
        super().setUp()
        hf.log(self.log)
        self.listing()

    def test_the_mode_needs_its_list_log_and_out(self) -> None:
        full = {
            "--tracks-from": str(self.tracks_from),
            "--hearing-log": str(self.log),
            "--out": str(self.staging),
        }
        for missing in full:
            argv = ["--mode", "expand"]
            for flag, value in full.items():
                argv += [] if flag == missing else [flag, value]
            with self.subTest(missing=missing):
                result = self.main(*argv)
                self.assertEqual(result.code, 2)
                self.assertIn(
                    f"{missing} is required with --mode expand", result.stderr
                )

    def test_a_match_out_of_range_is_refused(self) -> None:
        for value in ("0", "1.5", "nan", "close"):
            with self.subTest(value=value):
                result = self.expand("--match", value)
                self.assertEqual(result.code, 2)
                self.assertIn("--match", result.stderr)

    def test_the_mode_refuses_every_option_it_does_not_take(self) -> None:
        for argv in (("--multiple", "2"), ("--seed", "1"), ("--offline",)):
            with self.subTest(option=argv[0]):
                result = self.expand(*argv)
                self.assertEqual(result.code, 2)
                self.assertIn(
                    f"{argv[0]} cannot be used with --mode expand", result.stderr
                )

    def test_its_own_options_are_refused_by_every_other_mode(self) -> None:
        for argv in (("--match", "0.8"), ("--preview",)):
            for mode in ("survey", "repeat-survey", "genius-check"):
                with self.subTest(option=argv[0], mode=mode):
                    result = self.main("--mode", mode, *argv)
                    self.assertEqual(result.code, 2)
                    self.assertIn(
                        f"{argv[0]} cannot be used with --mode {mode}", result.stderr
                    )

    def test_the_help_shows_the_mode_and_the_match_default(self) -> None:
        result = self.main("--help")
        self.assertEqual(result.code, 0)
        self.assertIn("expand:", result.stdout)
        self.assertIn("--match", result.stdout)
        self.assertIn("(default: 0.75)", " ".join(result.stdout.split()))


class ArgvTest(sf.IsolatedCase):
    """The two children's command lines."""

    def test_sync_times_the_staged_copy_alone(self) -> None:
        staged = self.tmp / "0001-x" / "01 A.mp3"
        argv = se.sync_argv(staged, interpreter="py")
        self.assertEqual(
            argv, ["py", str(se.SYNC_ENTRY), "--mode", "run", "--path", str(staged)]
        )
        self.assertEqual(se.SYNC_ENTRY.name, "sync.py")
        self.assertTrue(se.SYNC_ENTRY.is_file())

    def test_the_album_tool_expands_the_one_track(self) -> None:
        argv = se.album_argv(
            Path("/a"), Path("/a/t.mp3"), Path("/s/t.lrc"), interpreter="py"
        )
        self.assertEqual(
            argv[2:],
            [
                "--album",
                str(Path("/a")),
                "--mode",
                "expand",
                "--track",
                str(Path("/a/t.mp3")),
                "--lrc-from",
                str(Path("/s/t.lrc")),
            ],
        )
