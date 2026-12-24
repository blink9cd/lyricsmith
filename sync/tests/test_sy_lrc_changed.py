"""A ``.lrc`` added, changed, or removed after the plan was made is never written over."""

from __future__ import annotations

import shutil
import signal
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sy_cases import fake_child  # noqa: E402 - puts src/ on the path
import lyricsmith_word_times as wt  # noqa: E402 - follows the bootstrap above
import sy_in_hand  # noqa: E402 - import follows the sys.path bootstrap above
import sy_lrc  # noqa: E402 - import follows the sys.path bootstrap above
import sy_plan  # noqa: E402 - import follows the sys.path bootstrap above
import sy_track  # noqa: E402 - import follows the sys.path bootstrap above
from lyrics_sidecar import SidecarState, plan_sidecars  # noqa: E402 - follows it
from sy_types import Action  # noqa: E402 - import follows the sys.path bootstrap above
from test_sy_cli import LINES  # noqa: E402 - the black-box suite's own lines
from test_sy_word_times_cli import (  # noqa: E402 - the option's own suite's stand-ins
    SLOW,
    WordTimesCase,
)

PROVIDER = "[00:10.000]la la\n[00:20.000]lo lo\n"
CORRECTED = "[by:machine timed]\n[00:01.000]la la\n[00:02.000]lo lo\n"
CHANGED = "skip: .lrc changed during the run"
SAID = "    its .lrc was added, changed, or removed during the run: left as it is\n"
DENIED = PermissionError(13, "Permission denied")


class WriteTest(WordTimesCase):
    """The check just before a .lrc is written."""

    def while_run(self, act: Callable[[], object], *options: str) -> str:
        """A run that must end well, *act* done while its first track is aligned."""
        acts = [act]
        child = fake_child(SLOW)

        def run(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> CompletedProcess[str]:
            if acts:
                acts.pop()()
            return child(argv, timeout=timeout, memory_limit=memory_limit)

        code, out = self.run_sync(
            "--by-hand-list", str(self.rows), "--embed", *options, child=run
        )
        self.assertEqual(code, 0)
        self.assertFalse(self.rows.exists())
        return out

    def put(self, lrc: Path, text: str) -> None:
        """*lrc* holds *text*, as another program would leave it."""
        lrc.write_text(text, encoding="utf-8", newline="\n")

    def assert_left(self, out: str) -> None:
        """The one track's row says its .lrc changed, and nothing was made of it."""
        self.assertIn(f"{CHANGED} ", out)
        self.assertIn(SAID, out)
        self.assertFalse(self.ttml.exists())
        self.assertEqual(self.embed.calls, [])

    def test_one_that_appears_while_its_track_is_aligned_is_left(self) -> None:
        self.assert_left(
            self.while_run(lambda: self.put(self.lrc, PROVIDER), "--word-times")
        )
        self.assertEqual(self.lrc.read_text(encoding="utf-8"), PROVIDER)
        self.assertIn("skip: already timed", self.run_sync()[1])

    def test_one_that_appears_before_its_tracks_turn_is_left(self) -> None:
        second = self.audio.with_name("02 B.mp3")
        shutil.copyfile(self.audio, second)
        self.put(second.with_suffix(".txt"), "\n".join(LINES))
        theirs = second.with_suffix(".lrc")
        out = self.while_run(lambda: self.put(theirs, PROVIDER))
        self.assertRegex(out, r"(?m)^timed +01 A\.mp3$")
        self.assertRegex(out, rf"(?m)^{CHANGED} +02 B\.mp3$")
        self.assertEqual(theirs.read_text(encoding="utf-8"), PROVIDER)

    def test_a_link_that_appears_is_left(self) -> None:
        self.assert_left(self.while_run(lambda: self.lrc.symlink_to("gone.lrc")))
        self.assertTrue(self.lrc.is_symlink())

    def test_one_corrected_under_a_re_time_is_left_then_re_timed(self) -> None:
        self.timed()
        self.assert_left(
            self.while_run(lambda: self.put(self.lrc, CORRECTED), "--overwrite")
        )
        self.assertEqual(self.lrc.read_text(encoding="utf-8"), CORRECTED)
        self.assertIn("re-timed", self.run_sync("--overwrite")[1])

    def test_one_removed_under_a_re_time_stays_removed(self) -> None:
        self.timed()
        self.assert_left(self.while_run(self.lrc.unlink, "--overwrite"))
        self.assertFalse(self.lrc.exists())

    def test_one_that_cannot_be_read_then_is_an_error_and_is_left(self) -> None:
        before = self.timed()
        with mock.patch.object(sy_track, "lrc_seen", side_effect=DENIED):
            code, out = self.run_sync("--overwrite", child=fake_child(SLOW))
        self.assertEqual((code, self.lrc.read_bytes()), (1, before))
        self.assertRegex(out, r"ERROR text +01 A\.mp3")
        self.assertIn("    01 A.lrc: Permission denied\n", out)

    def test_an_untouched_one_of_stamps_alone_is_still_replaced(self) -> None:
        self.put(self.lrc, "[00:01.000]\n[00:02.000]\n")
        self.assertRegex(self.run_sync()[1], r"(?m)^timed ")
        head, _, body = self.lrc.read_bytes().partition(b"\n")
        self.assertTrue(head.startswith(b"[re:lyricsmith sync "))
        self.assertEqual(
            body, b"[by:machine timed]\n[00:00.000]la la\n[00:00.120]lo lo\n"
        )


class StoppedTest(WordTimesCase):
    """A Ctrl-C counts the track in hand only when the .lrc there is what it wrote."""

    def assert_not_counted(self, out: str) -> None:
        """The run stopped with no track timed and no album to embed."""
        self.assertIn("with 1 track(s) left", out)
        self.assertNotRegex(out, r"(?m)^(re-)?timed 1$")
        self.assertNotIn("embed them:", out)

    def assert_counted(self, out: str) -> None:
        """The run stopped with its one track timed, and names its album."""
        self.assertRegex(out, r"(?m)^(re-)?timed 1$")
        self.assertIn("embed them:", out)

    def test_one_another_program_wrote_meanwhile_is_not_this_runs(self) -> None:
        def write_then_stop(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> CompletedProcess[str]:
            self.lrc.write_text(PROVIDER, encoding="utf-8", newline="\n")
            raise KeyboardInterrupt

        code, out = self.run_sync(child=write_then_stop)
        self.assertEqual((code, self.lrc.read_text(encoding="utf-8")), (130, PROVIDER))
        self.assert_not_counted(out)

    def test_one_another_program_wrote_as_the_write_failed_is_not(self) -> None:
        def theirs(audio: Path, text: str) -> None:
            self.lrc.write_text(PROVIDER, encoding="utf-8", newline="\n")
            signal.raise_signal(signal.SIGINT)
            raise OSError("disk full")

        with mock.patch.object(sy_lrc, "write_lrc", theirs):
            code, out = self.run_sync()
        self.assertEqual(code, 130)
        self.assert_not_counted(out)

    def test_one_that_landed_though_its_folders_sync_failed_is(self) -> None:
        def stop() -> None:
            signal.raise_signal(signal.SIGINT)
            raise OSError("folder not synced")

        self.landing_then(stop)
        for argv in ((), ("--overwrite",)):
            with self.subTest(argv=argv):
                code, out = self.run_sync(*argv)
                self.assertEqual(code, 130)
                self.assert_counted(out)

    def test_one_that_cannot_be_read_back_is_not(self) -> None:
        self.landing_then(lambda: signal.raise_signal(signal.SIGINT))
        with mock.patch.object(sy_in_hand, "lrc_digest", side_effect=DENIED):
            code, out = self.run_sync()
        self.assertEqual(code, 130)
        self.assert_not_counted(out)


class SeenTest(WordTimesCase):
    """What the plan and the write each find at the .lrc's name."""

    def test_each_kind_of_entry_is_told_apart(self) -> None:
        self.assertEqual(sy_lrc.lrc_seen(self.audio), sy_lrc.NO_LRC)
        self.lrc.write_bytes(b"one")
        self.assertEqual(sy_lrc.lrc_seen(self.audio), wt.digest(b"one"))
        with mock.patch.object(wt, "MAX_LRC_BYTES", 2):
            unread = sy_lrc.lrc_seen(self.audio)
        self.lrc.unlink()
        self.lrc.symlink_to("gone.lrc")
        kinds = {sy_lrc.NO_LRC, wt.digest(b"one"), unread, sy_lrc.lrc_seen(self.audio)}
        self.assertEqual(len(kinds), 4)


class PlanTest(WordTimesCase):
    """The plan's lines and its fingerprint are of the same bytes."""

    def plan_while(self, *texts: str) -> sy_plan.Planned:
        """The fill planned while each read of the .lrc is followed by the next text."""
        left = list(texts)

        def read(mp3: Path, album: Path) -> SidecarState:
            state = plan_sidecars(mp3, album)
            if left:
                self.lrc.write_text(left.pop(0), encoding="utf-8", newline="\n")
            return state

        self.lrc.write_text(PROVIDER, encoding="utf-8", newline="\n")
        with mock.patch.object(sy_plan, "plan_sidecars", read):
            return sy_plan.plan_track(self.audio, overwrite=False, word_times=True)

    def test_a_lrc_replaced_after_its_lines_were_read_is_planned_again(self) -> None:
        planned = self.plan_while("[00:03.000]li li\n")
        assert planned.timed is not None
        digest = wt.digest(self.lrc.read_bytes())
        self.assertEqual((planned.action, planned.lines), (Action.FILL, ("li li",)))
        self.assertEqual((planned.timed.sha256, planned.lrc_seen), (digest, digest))

    def test_one_that_keeps_changing_is_the_tracks_error(self) -> None:
        planned = self.plan_while(*(f"[00:0{n}.000]la\n" for n in range(9)))
        expected = (Action.ERROR_TEXT, "01 A.lrc kept changing while it was read")
        self.assertEqual((planned.action, planned.detail), expected)

    def test_one_that_cannot_be_looked_at_is_the_tracks_error(self) -> None:
        with mock.patch.object(sy_plan, "lrc_seen", side_effect=DENIED):
            planned = sy_plan.plan_track(self.audio, overwrite=False)
        expected = (Action.ERROR_TEXT, "01 A.lrc: Permission denied")
        self.assertEqual((planned.action, planned.detail), expected)
