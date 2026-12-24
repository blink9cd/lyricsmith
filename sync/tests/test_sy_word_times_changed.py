"""``--word-times`` when a file changes under the run, or lands though its write failed."""

from __future__ import annotations

import signal
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sy_cases import (  # noqa: E402 - puts src/ on the path
    fake_child,
    not_sung_reply,
    reply_for,
)
import lyricsmith_word_times as wt  # noqa: E402 - follows the bootstrap above
import sy_by_hand as bh  # noqa: E402 - import follows the sys.path bootstrap above
import sy_heard_dir  # noqa: E402 - import follows the sys.path bootstrap above
import sy_in_hand  # noqa: E402 - import follows the sys.path bootstrap above
import sy_lrc  # noqa: E402 - import follows the sys.path bootstrap above
import sy_modes  # noqa: E402 - import follows the sys.path bootstrap above
import sy_plan  # noqa: E402 - import follows the sys.path bootstrap above
import sy_track  # noqa: E402 - import follows the sys.path bootstrap above
import sy_summary  # noqa: E402 - import follows the sys.path bootstrap above
import sy_word_file  # noqa: E402 - import follows the sys.path bootstrap above
from at_engine import Runner  # noqa: E402 - import follows the sys.path bootstrap above
from sy_words import SungLine  # noqa: E402 - follows the bootstrap above
from test_sy_word_times_cli import (  # noqa: E402 - the option's own suite's stand-ins
    GOOD,
    SLOW,
    THEIRS,
    TOO_LONG,
    WEAK,
    WordTimesCase,
)

#: Three lines, and a reply whose first spans over twice their median.
THREE = ("la la", "lo lo", "li li")
STRETCHED = reply_for(THREE, widths=(100, 10, 10))
DENIED = PermissionError(13, "Permission denied")


class ChangedCase(WordTimesCase):
    """A run with a --by-hand-list, and ways to change files while it goes."""

    def setUp(self) -> None:
        super().setUp()
        self.listing = ("--by-hand-list", str(self.rows))

    def edit_lrc(self) -> None:
        """The .lrc changed by hand, its by-line and its text kept."""
        self.lrc.write_bytes(self.lrc.read_bytes() + b"\n")

    def while_run(self, act: Callable[[], object], reply: str) -> Runner:
        """A child that answers *reply* once *act* is done."""
        child = fake_child(reply)

        def run(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> CompletedProcess[str]:
            act()
            return child(argv, timeout=timeout, memory_limit=memory_limit)

        return run

    def list_no_words(self) -> None:
        """A list whose one row says the track has no word times."""
        row = bh.Row(str(self.audio), bh.REASON_NO_WORDS, "x")
        self.rows.write_bytes(bh.format_rows([row]))

    def assert_next_run_fills(self) -> None:
        """No row holds the track back: one more run adds its words."""
        _code, out = self.words(GOOD, *self.listing)
        self.assertIn("word times added", out)
        self.assertIs(self.state(), wt.WordFile.CURRENT)


class LrcChangedTest(ChangedCase):
    """A .lrc changed during a fill is said, never listed: its new text was not tried."""

    def check(self, reply: str) -> None:
        """A fill ending as *reply* does lists nothing, and the next run fills."""
        self.timed()
        child = self.while_run(self.edit_lrc, reply)
        code, out = self.run_sync("--word-times", *self.listing, child=child)
        self.assertEqual(code, 0)
        self.assertIn(f"    no word times: {sy_word_file.CHANGED}\n", out)
        self.assertFalse(self.rows.exists())
        self.assert_next_run_fills()

    def test_when_its_lines_time_differently(self) -> None:
        self.check(SLOW)

    def test_when_its_text_is_not_sung(self) -> None:
        self.check(not_sung_reply())

    def test_when_its_text_is_longer_than_the_track(self) -> None:
        self.check(TOO_LONG)

    def test_when_its_words_are_under_the_floor(self) -> None:
        self.check(WEAK)

    def test_one_removed_by_hand_did_change(self) -> None:
        self.timed()
        child = self.while_run(self.lrc.unlink, SLOW)
        code, out = self.run_sync("--word-times", *self.listing, child=child)
        self.assertEqual(code, 0)
        self.assertIn(f"    no word times: {sy_word_file.CHANGED}\n", out)
        self.assertFalse(self.rows.exists())

    def test_one_that_cannot_be_read_is_an_error_not_a_change(self) -> None:
        self.timed()
        for reply in (SLOW, not_sung_reply(), TOO_LONG, GOOD):
            with self.subTest(reply=reply[:80]):
                with mock.patch.object(sy_word_file, "lrc_digest", side_effect=DENIED):
                    code, out = self.words(reply, *self.listing)
                self.assertEqual(code, 1)
                self.assertRegex(out, r"ERROR text +01 A\.mp3")
                self.assertIn("    01 A.lrc: Permission denied\n", out)
                self.assertNotIn("no word times", out)
                self.assertFalse(self.rows.exists())
                self.assertIs(self.state(), wt.WordFile.ABSENT)
        self.assert_next_run_fills()

    def test_a_read_error_that_names_no_file_is_the_lrcs(self) -> None:
        self.timed()
        failed = OSError(5, "Input/output error")
        with mock.patch.object(sy_plan, "word_file", side_effect=failed):
            _code, out = self.words()
        self.assertIn("    01 A.lrc: Input/output error\n", out)


class NewLrcTest(ChangedCase):
    """A new .lrc ends the old one's ``no word times`` row, however its track ended."""

    def test_when_a_ctrl_c_stops_the_run_as_it_lands(self) -> None:
        self.timed()
        self.list_no_words()

        def stop() -> None:
            raise KeyboardInterrupt

        with self.subTest("stopped"):
            self.landing_then(stop)
            code, out = self.words(SLOW, "--overwrite", *self.listing, "--record")
            self.assertEqual((code, self.listed()), (130, []))
            self.assertIn("\nre-timed 1\n", out)
            (record,) = self.album.glob(".lyricsmith/sync/*/record.json")
            self.assertIn('"re-timed"', record.read_text(encoding="utf-8"))
        _code, out = self.words(SLOW, *self.listing)
        self.assertIn("word times added", out)

    def test_a_list_that_cannot_be_saved_as_a_run_stops_is_said(self) -> None:
        self.timed()
        self.list_no_words()

        def stop() -> None:
            raise KeyboardInterrupt

        self.landing_then(stop)
        with mock.patch.object(bh, "write_state_file", side_effect=DENIED):
            code, out = self.words(SLOW, "--overwrite", *self.listing)
        self.assertEqual(code, 130)
        self.assertIn("stopped at 01 A.mp3\n    --by-hand-list: could not write", out)
        self.assertEqual(out.count("could not write"), 1)

    def test_when_its_write_failed_once_it_had_landed(self) -> None:
        self.timed()
        self.list_no_words()

        def fail() -> None:
            raise OSError("folder not synced")

        self.landing_then(fail)
        code, out = self.words(SLOW, "--overwrite", "--embed", *self.listing)
        self.assertEqual((code, self.listed()), (1, []))
        said = "its .lrc is in place, though its write failed: folder not synced"
        self.assertIn(f"    {said}\n", out)
        self.assertEqual(len(self.embed.calls), 1)
        _code, out = self.words(SLOW, *self.listing)
        self.assertIn("word times added", out)

    def test_a_write_that_left_the_old_one_changes_nothing(self) -> None:
        before = self.timed()
        self.list_no_words()
        failed = mock.patch.object(sy_lrc, "write_lrc")
        with failed as write:
            write.side_effect = OSError("disk full")
            code, out = self.words(SLOW, "--overwrite", "--embed", *self.listing)
        self.assertEqual((code, self.lrc.read_bytes()), (1, before))
        self.assertIn("    disk full\n", out)
        self.assertEqual(len(self.listed()), 1)
        self.assertEqual(self.embed.calls, [])

    def test_a_new_one_that_cannot_be_read_back_is_not_counted(self) -> None:
        self.timed()

        def fail() -> None:
            raise OSError("folder not synced")

        self.landing_then(fail)
        with mock.patch.object(sy_track, "lrc_digest", side_effect=DENIED):
            _code, out = self.words(SLOW, "--overwrite")
        self.assertIn("    folder not synced\n", out)

    def test_a_stretched_first_line_is_noted_though_its_write_failed(self) -> None:
        def fail() -> None:
            raise OSError("folder not synced")

        self.audio.with_suffix(".txt").write_text(
            "\n".join(THREE), encoding="utf-8", newline="\n"
        )
        self.landing_then(fail)
        code, out = self.words(STRETCHED, "--embed", *self.listing)
        self.assertEqual((code, len(self.embed.calls)), (1, 1))
        self.assertIn("    check the first line: 01 A.lrc [00:00.000]\n", out)
        self.assertEqual(self.listed(), [(bh.REASON_FIRST, "[00:00.000]")])


class SecondCtrlCTest(ChangedCase):
    """A second Ctrl-C, while a stopped run settles its last track, costs nothing."""

    def setUp(self) -> None:
        super().setUp()
        self.timed()
        self.list_no_words()

        def stop() -> None:
            raise KeyboardInterrupt

        self.landing_then(stop)

    def ctrl_c_then(self, target: object, name: str) -> None:
        """A Ctrl-C as each call of *target*'s *name* starts."""
        real = getattr(target, name)

        def call(*args: object) -> object:
            signal.raise_signal(signal.SIGINT)
            return real(*args)

        self.enterContext(mock.patch.object(target, name, call))

    def check(self) -> None:
        """The stopped run settles whole: its exit, its footer, and the row gone."""
        try:
            code, out = self.words(SLOW, "--overwrite", *self.listing)
        except KeyboardInterrupt:
            self.fail("the second Ctrl-C escaped the run")
        self.assertEqual((code, self.listed()), (130, []))
        self.assertIn("interrupted: timing stopped with 0 track(s) left", out)
        self.assertIn("\nre-timed 1\n", out)
        self.assertIn("\nembed them: lyricsmith album --offline", out)

    def test_as_the_track_is_recorded(self) -> None:
        self.ctrl_c_then(sy_heard_dir.Keeper, "keep")
        self.check()

    def test_while_the_list_is_saved(self) -> None:
        self.ctrl_c_then(bh, "write_state_file")
        self.check()

    def test_while_the_stopped_track_is_named(self) -> None:
        self.ctrl_c_then(sy_summary, "stopped_lines")
        self.check()

    def test_while_the_footer_prints(self) -> None:
        self.ctrl_c_then(sy_summary, "interrupted_line")
        self.check()


class TtmlChangedTest(ChangedCase):
    """A person's .ttml that appears during the run is theirs; one that landed is ours."""

    def test_one_saved_while_the_document_is_built_is_kept(self) -> None:
        self.timed()
        real = sy_word_file.document

        def build(title: str, sung: Sequence[SungLine]) -> bytes:
            self.ttml.write_bytes(THEIRS)
            return real(title, sung)

        with mock.patch.object(sy_word_file, "document", build):
            _code, out = self.words()
        self.assertIn(sy_word_file.THEIRS, out)
        self.assertEqual(self.ttml.read_bytes(), THEIRS)

    def test_one_saved_before_a_ctrl_c_is_not_counted_as_added(self) -> None:
        self.timed()

        def save_and_stop() -> None:
            self.ttml.write_bytes(THEIRS)
            raise KeyboardInterrupt

        child = self.while_run(save_and_stop, GOOD)
        code, out = self.run_sync("--word-times", child=child)
        self.assertEqual(code, 130)
        self.assertNotIn("word times added", out)
        self.assertIn("with 1 track(s) left", out)

    def test_one_that_cannot_be_judged_is_not_counted_either(self) -> None:
        self.timed()

        def save_and_stop() -> None:
            self.ttml.write_bytes(THEIRS)
            raise KeyboardInterrupt

        child = self.while_run(save_and_stop, GOOD)
        with mock.patch("sy_in_hand.word_file", side_effect=DENIED):
            _code, out = self.run_sync("--word-times", child=child)
        self.assertNotIn("word times added", out)

    def landing_fails(self, then: Callable[[], object] = lambda: None) -> None:
        """Each .ttml write lands, *then* runs, and its folder's sync fails."""
        real = sy_word_file.replace_atomically

        def write(target: Path, data: bytes) -> None:
            real(target, data)
            then()
            raise OSError("folder not synced")

        self.enterContext(mock.patch.object(sy_word_file, "replace_atomically", write))

    def test_a_write_that_failed_once_it_had_landed_says_so(self) -> None:
        self.landing_fails()
        code, out = self.words()
        self.assertEqual((code, self.state()), (1, wt.WordFile.CURRENT))
        said = "its .lrc was written, its .ttml is in place, though its write failed"
        self.assertIn(f"    {said}: folder not synced\n", out)

    def test_one_never_written_is_not_said_to_be_in_place(self) -> None:
        checks = [wt.WordFile.ABSENT]

        def judged(_track: Path) -> wt.WordFile:
            if checks:
                return checks.pop()
            raise DENIED

        with mock.patch.object(sy_word_file, "word_file", judged):
            code, out = self.words()
        self.assertEqual((code, self.ttml.exists()), (1, False))
        said = "its .lrc was written, its .ttml was not written"
        self.assertIn(f"    {said}: [Errno 13] Permission denied\n", out)

    def test_one_that_cannot_be_read_back_is_said_to_be_unknown(self) -> None:
        self.timed()
        lost = mock.patch.object(sy_word_file, "read_regular", side_effect=DENIED)
        self.landing_fails(lambda: self.enterContext(lost))
        code, out = self.words()
        self.assertEqual(code, 1)
        said = "its .ttml may be in place, but its write failed: folder not synced"
        self.assertIn(f"    {said}\n", out)

    def test_a_fill_that_failed_once_it_had_landed_says_so(self) -> None:
        self.timed()
        self.landing_fails()
        code, out = self.words()
        self.assertEqual((code, self.state()), (1, wt.WordFile.CURRENT))
        said = "its .ttml is in place, though its write failed: folder not synced"
        self.assertIn(f"    {said}\n", out)

    def test_one_that_landed_beside_an_unreadable_lrc_says_so_too(self) -> None:
        self.timed()
        lost = mock.patch.object(wt, "lrc_digest", side_effect=DENIED)
        self.landing_fails(lambda: self.enterContext(lost))
        _code, out = self.words()
        self.assertIn("    its .ttml is in place, though its write failed", out)


class SaidTest(ChangedCase):
    """What a run and a dry run say of a stale .ttml, and of the rows they add."""

    def test_a_ctrl_c_before_any_track_is_in_hand_names_none(self) -> None:
        early = mock.patch.object(
            sy_in_hand, "lrc_identity", side_effect=KeyboardInterrupt
        )
        with early:
            code, out = self.words()
        self.assertEqual(code, 130)
        self.assertIn("with 1 track(s) left", out)
        self.assertNotIn("stopped at", out)

    def test_a_run_an_error_ends_still_names_what_it_removed(self) -> None:
        self.words()
        self.edit_lrc()
        child = fake_child(None, raises=RuntimeError("broken"))
        said: list[str] = []
        with (
            mock.patch.object(sy_modes, "say", said.append),
            self.assertRaisesRegex(RuntimeError, "broken"),
        ):
            self.run_sync("--word-times", child=child)
        self.assertEqual(said[0], "stopped at 01 A.mp3")
        self.assertTrue(said[1].startswith("    removed 01 A.ttml: "), said)

    CLAIM = ("--extensions", "mp3,flac", "--dry-run")

    def test_beside_a_lrc_no_longer_utf_8_it_is_removed(self) -> None:
        self.words()
        self.lrc.write_bytes(self.lrc.read_bytes() + b"\xff\n")
        self.assertIn("    would remove 01 A.ttml: ", self.run_sync("--dry-run")[1])
        code, out = self.run_sync()
        self.assertEqual((code, self.state()), (1, wt.WordFile.ABSENT))
        self.assertIn("ERROR text", out)
        self.assertIn("    removed 01 A.ttml: ", out)

    def test_a_second_claimant_and_a_folder_judge_none(self) -> None:
        self.words()
        self.edit_lrc()
        self.audio.with_suffix(".flac").write_bytes(self.audio.read_bytes())
        _code, out = self.run_sync(*self.CLAIM)
        self.assertIn("another track already claims 01 A.lrc", out)
        self.assertEqual(out.count("would remove 01 A.ttml"), 1)
        folder = sy_modes.unreadable_folder(OSError("refused"), self.album)
        self.assertFalse(folder.names_track)

    def test_a_dry_run_warns_as_a_run_does_when_it_cannot_tell(self) -> None:
        self.words()
        warning = (
            "    warning: could not check whether 01 A.ttml is stale:"
            " Permission denied\n"
        )
        with mock.patch.object(wt, "lrc_digest", side_effect=DENIED):
            self.assertIn(warning, self.run_sync("--dry-run")[1])
            self.assertIn(warning, self.run_sync()[1])

    def test_a_row_says_one_warning_once(self) -> None:
        self.words()
        with mock.patch.object(wt, "drop_stale", side_effect=DENIED):
            _code, out = self.run_sync("--overwrite", child=fake_child(SLOW))
        self.assertEqual(out.count("could not remove the stale 01 A.ttml"), 1)

    def test_the_footer_asks_nobody_to_time_a_track_with_no_word_times(self) -> None:
        _code, out = self.words(WEAK, *self.listing)
        self.assertNotIn("listed for timing by hand", out)
        added = f"listed as having no word times: 1 row(s) added to {self.rows}"
        self.assertIn(f"\n{added}\n", out)
