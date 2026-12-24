"""``--word-times`` on a track whose ``.lrc`` someone else timed: what lands, and what is said.

The words follow that ``.lrc``'s line times, and no run here may change a byte of it.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sy_cases import (  # noqa: E402 - puts src/ on the path
    fake_child,
    not_sung_reply,
    reply_for,
)
import lyricsmith_word_times as wt  # noqa: E402 - follows the bootstrap above
import sy_by_hand as bh  # noqa: E402 - import follows the sys.path bootstrap above
import sy_cases  # noqa: E402 - import follows the sys.path bootstrap above
import sy_child  # noqa: E402 - import follows the sys.path bootstrap above
import sy_held  # noqa: E402 - import follows the sys.path bootstrap above
import sy_plan  # noqa: E402 - import follows the sys.path bootstrap above
import sy_word_file  # noqa: E402 - import follows the sys.path bootstrap above
from at_engine import Runner  # noqa: E402 - import follows the sys.path bootstrap above
from lyrics_records import MAX_LYRICS_CHARS  # noqa: E402 - follows it
from lyrics_sidecar import SidecarTooLargeError  # noqa: E402 - follows it
from sy_breaks import Levels  # noqa: E402 - import follows the sys.path bootstrap above
from sy_held import LOST_MAX  # noqa: E402 - import follows the sys.path bootstrap above
from sy_lines import Span  # noqa: E402 - import follows the sys.path bootstrap above
from sy_request import (  # noqa: E402 - import follows the sys.path bootstrap above
    STATUS_NO_FIT,
    Reply,
    Request,
    dump_reply,
    load_request,
)
from sy_text import LABELS  # noqa: E402 - import follows the sys.path bootstrap above
from test_sy_cli import LINES  # noqa: E402 - the black-box suite's own lines
from test_sy_word_times_cli import (  # noqa: E402 - the option's own suite's stand-ins
    GOOD,
    THEIRS,
    TOO_LONG,
    WordTimesCase,
)

#: A provider's file: no by-line, a header, a blank line between its two lines, and
#: stamps far from where the made-up replies put the letters.
PROVIDER = "[ar:Nobody]\n[00:10.000]la la\n[00:12.500]\n[00:20.000]lo lo\n"
STAMPS = (10_000, 12_500, 20_000)
#: The lines `PROVIDER` holds, so the replies' spans are its tokens'.
FITS = reply_for((LINES[0], "", LINES[1]), lost=0.0)
#: The same, at a confidence under both bars a track of this tool's must pass.
UNSURE = reply_for((LINES[0], "", LINES[1]), score=0.05, lost=0.0)
NO_PATH = dump_reply(Reply(STATUS_NO_FIT, 9, 0.02, (), sy_cases.HEARD))
OURS = "[by:machine timed]\n"
NEVER = fake_child(None, raises=AssertionError("a child ran"))
ADDED = "word times added"
ALREADY = "skip: already timed"


def losing(lost: float) -> str:
    """A good reply whose words cost *lost* of the free alignment's clarity."""
    return reply_for((LINES[0], "", LINES[1]), lost=lost)


class HeldCase(WordTimesCase):
    """The track beside a provider's .lrc, which must come out of every run unchanged."""

    def setUp(self) -> None:
        super().setUp()
        self.audio.with_suffix(".txt").unlink()
        self.provide(PROVIDER)
        self.listing = ("--by-hand-list", str(self.rows))

    def provide(self, text: str) -> None:
        """The track's .lrc holds *text*."""
        self.lrc.write_text(text, encoding="utf-8", newline="\n")

    def held(self, child: str | Runner, *argv: str) -> tuple[int, str]:
        """A --word-times run whose child is, or answers, *child*; the .lrc as it was."""
        before = self.lrc.read_bytes()
        run = fake_child(child) if isinstance(child, str) else child
        ended = self.run_sync("--word-times", *argv, child=run)
        self.assertEqual(self.lrc.read_bytes(), before)
        return ended

    def list_row(self, reason: str) -> None:
        """A list whose one row gives *reason* for the track."""
        self.rows.write_bytes(bh.format_rows([bh.Row(str(self.audio), reason, "x")]))

    def assert_none(self, why: str, reply: str) -> None:
        """A run answered *reply* writes no words, says *why*, and lists it."""
        self.rows.unlink(missing_ok=True)
        code, out = self.held(reply, *self.listing)
        self.assertEqual((code, self.state()), (0, wt.WordFile.ABSENT))
        self.assertIn(f"    no word times: {why}", out)
        ((reason, detail),) = self.listed()
        self.assertEqual(reason, bh.REASON_NO_WORDS)
        self.assertTrue(detail.startswith(why), detail)


class AddedTest(HeldCase):
    """Whoever timed the lines, the track gets its words."""

    def test_the_words_are_added_with_or_without_overwrite(self) -> None:
        for argv in ((), ("--overwrite",)):
            with self.subTest(argv=argv):
                self.ttml.unlink(missing_ok=True)
                code, out = self.held(FITS, "--embed", *argv)
                self.assertEqual((code, self.state()), (0, wt.WordFile.CURRENT))
                self.assertIn(ADDED, out)
                self.assertEqual(self.embed.calls, [])

    def test_a_dry_run_plans_them(self) -> None:
        _code, out = self.held(NEVER, "--dry-run")
        self.assertIn("add word times", out)
        self.assertFalse(self.ttml.exists())

    def test_a_stale_file_of_this_tools_is_replaced(self) -> None:
        self.held(FITS)
        self.provide(PROVIDER + "\n")
        _code, out = self.held(FITS)
        self.assertIn("    removed 01 A.ttml: ", out)
        self.assertIn(ADDED, out)
        self.assertIs(self.state(), wt.WordFile.CURRENT)

    def test_neither_the_confidence_bars_nor_the_agreement_hold_them_back(self) -> None:
        _code, out = self.held(UNSURE)
        self.assertIn(ADDED, out)
        self.assertIs(self.state(), wt.WordFile.CURRENT)

    def test_a_machine_transcript_is_someone_elses_too(self) -> None:
        self.provide("[by:machine transcript]\n" + PROVIDER)
        self.assertIn(ADDED, self.held(FITS)[1])


class StoppedTest(HeldCase):
    """A Ctrl-C while a track someone else timed gets its words."""

    def test_while_it_is_aligned_nothing_is_left(self) -> None:
        code, out = self.held(fake_child(None, raises=KeyboardInterrupt()))
        self.assertEqual((code, self.state()), (130, wt.WordFile.ABSENT))
        self.assertIn("with 1 track(s) left", out)
        self.assertIn(ADDED, self.held(FITS)[1])

    def test_once_the_ttml_landed_the_track_counts(self) -> None:
        real = sy_word_file.replace_atomically

        def land_then_stop(target: Path, data: bytes) -> None:
            real(target, data)
            raise KeyboardInterrupt

        with mock.patch.object(sy_word_file, "replace_atomically", land_then_stop):
            code, out = self.held(FITS)
        self.assertEqual((code, self.state()), (130, wt.WordFile.CURRENT))
        self.assertIn(f"{ADDED} 1", out)


class SkippedTest(HeldCase):
    """The tracks no child is started for."""

    def test_a_current_file_leaves_nothing_to_do(self) -> None:
        self.held(FITS)
        for argv in ((), ("--overwrite",)):
            with self.subTest(argv=argv):
                self.assertIn(f"{ALREADY} 1", self.held(NEVER, *argv)[1])
                self.assertIs(self.state(), wt.WordFile.CURRENT)

    def test_without_the_option_nothing_is_done(self) -> None:
        for argv in ((), ("--overwrite",)):
            with self.subTest(argv=argv):
                code, out = self.run_sync(*argv, child=NEVER)
                self.assertEqual((code, self.ttml.exists()), (0, False))
                self.assertIn(ALREADY, out)
                self.assertEqual(self.lrc.read_text(encoding="utf-8"), PROVIDER)

    def test_a_persons_ttml_is_left_and_said(self) -> None:
        self.ttml.write_bytes(THEIRS)
        said = "    01 A.ttml is not this tool's: left alone\n"
        for argv in ((), ("--overwrite",)):
            with self.subTest(argv=argv):
                _code, out = self.held(NEVER, *argv)
                self.assertIn(ALREADY, out)
                self.assertIn(said, out)
                self.assertEqual(self.ttml.read_bytes(), THEIRS)

    def test_a_lrc_with_word_times_of_its_own_is_left_and_said(self) -> None:
        self.provide("[00:10.000]<00:10.000>la <00:10.500>la\n[00:20.000]lo lo\n")
        for argv in ((), ("--overwrite",)):
            with self.subTest(argv=argv):
                _code, out = self.held(NEVER, *argv)
                self.assertIn(ALREADY, out)
                self.assertIn("    its .lrc has word times already\n", out)
                self.assertFalse(self.ttml.exists())

    def test_a_persons_ttml_is_answered_before_the_lrcs_own_word_times(self) -> None:
        self.provide("[00:10.000]<00:10.000>la la\n")
        self.ttml.write_bytes(THEIRS)
        _code, out = self.held(NEVER)
        self.assertIn("01 A.ttml is not this tool's: left alone", out)
        self.assertNotIn(sy_plan.OWN_WORDS, out)

    def test_a_lrc_reached_through_a_link_is_left(self) -> None:
        kept = self.lrc.with_name("kept.lrc")
        self.lrc.replace(kept)
        self.lrc.symlink_to(kept.name)
        for argv in ((), ("--overwrite",)):
            with self.subTest(argv=argv):
                self.assertIn(ALREADY, self.held(NEVER, *argv)[1])
                self.assertTrue(self.lrc.is_symlink())
                self.assertFalse(self.ttml.exists())

    def test_a_lrc_with_nothing_to_align_is_left(self) -> None:
        self.provide("[00:10.000][Chorus]\n[00:20.000]1999\n")
        self.assertIn(ALREADY, self.held(NEVER)[1])

    def test_a_lrc_that_cannot_be_read_again_is_the_tracks_error(self) -> None:
        refused = PermissionError(13, "Permission denied", str(self.lrc))
        cases: tuple[tuple[Exception, str], ...] = (
            (refused, "01 A.lrc: Permission denied"),
            (SidecarTooLargeError("01 A.lrc is too large"), "01 A.lrc is too large"),
        )
        for error, said in cases:
            with (
                self.subTest(said=said),
                mock.patch.object(sy_plan, "read_sidecar_text", side_effect=error),
            ):
                code, out = self.held(NEVER)
                self.assertEqual(code, 1)
                self.assertRegex(out, r"ERROR text +01 A\.mp3")
                self.assertIn(f"    {said}\n", out)


#: An ordinary timed .lrc over the cap: one stamp, and one line too long.
OVER_CAP = "[00:01.000]" + "la " * (MAX_LYRICS_CHARS // 3) + "\n"


class RepeatedLineTest(HeldCase):
    """A small .lrc whose stamps repeat one long line past the lyrics cap."""

    SAID = "    01 A.lrc is too large: "

    def refused(self, *argv: str) -> None:
        """A run with *argv* starts no child and ends the track as its text's error."""
        code, out = self.held(NEVER, *argv)
        self.assertEqual(code, 1)
        self.assertRegex(out, r"ERROR text +01 A\.mp3")
        self.assertIn(self.SAID, out)

    def test_it_gets_no_words_whoever_timed_it(self) -> None:
        # A line with no letters costs the same to read, so it is refused alike.
        for line in ("la " * 100, "1999 " * 60):
            for header in ("", OURS):
                with self.subTest(line=line[:5], header=header):
                    self.provide(sy_cases.repeating_lrc(line, header=header))
                    self.refused()
                    self.refused("--dry-run")

    def test_it_is_not_re_timed(self) -> None:
        self.provide(sy_cases.repeating_lrc("la " * 100, header=OURS))
        self.refused("--overwrite")
        self.assertIn("ERROR text", self.run_sync("--overwrite", child=NEVER)[1])

    def test_with_no_words_wanted_it_is_refused_as_any_over_the_cap(self) -> None:
        for lrc in (sy_cases.repeating_lrc("la " * 100), OVER_CAP):
            with self.subTest(chars=len(lrc)):
                self.provide(lrc)
                code, out = self.run_sync(child=NEVER)
                self.assertEqual(code, 1)
                self.assertRegex(out, r"ERROR text +01 A\.mp3")
                self.assertIn(self.SAID, out)
                self.assertEqual(self.lrc.read_text(encoding="utf-8"), lrc)

    def test_a_chorus_with_several_stamps_still_gets_its_words(self) -> None:
        self.provide(sy_cases.repeating_lrc(LINES[0], stamps=20))
        reply = reply_for((LINES[0],) * 20, lost=0.0)
        self.assertIn(ADDED, self.held(reply)[1])


class HeldBackTest(HeldCase):
    """The tracks whose words are not written, and why."""

    WHY = "its line times do not fit the singing"

    def test_no_path_near_the_line_times(self) -> None:
        self.assert_none(self.WHY, NO_PATH)

    def test_line_times_that_allow_too_much_are_held_back_and_not_retried(
        self,
    ) -> None:
        # The child's own code answers, over a budget its few windows pass.
        def run(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> CompletedProcess[str]:
            text = Path(argv[argv.index("--request") + 1]).read_text(encoding="utf-8")
            request = load_request(text)
            frames = 2 * len(request.ids)
            scores = [[-1.0] * len(LABELS)] * frames
            emissions = SimpleNamespace(shape=(frames,), tolist=lambda: scores)
            loud = (1.0,) * frames
            free = [Span(at, at + 1, 0.9) for at in range(len(request.ids))]
            found = (emissions, float(frames), Levels(loud, loud))
            with (
                mock.patch.object(sy_child, "_emissions", return_value=found),
                mock.patch.object(sy_child, "_align", return_value=free),
                mock.patch.object(sy_held, "MAX_PLACES", 1),
            ):
                reply = sy_child._scored(None, (), request, sy_cases.HEARD)
            return fake_child(dump_reply(reply))(
                argv, timeout=timeout, memory_limit=memory_limit
            )

        self.provide("[00:01.000]la la\n[00:01.000]lo lo\n")
        code, out = self.held(run, *self.listing)
        self.assertEqual((code, self.state()), (0, wt.WordFile.ABSENT))
        self.assertIn(f"    no word times: {self.WHY}\n", out)
        self.assertEqual(self.listed(), [(bh.REASON_NO_WORDS, self.WHY)])
        _code, out = self.held(NEVER, *self.listing)
        self.assertIn("skip: listed as no word times", out)

    def test_only_a_loss_over_the_bar(self) -> None:
        self.assert_none(self.WHY, losing(LOST_MAX + 1e-9))
        self.rows.unlink()
        self.assertIn(ADDED, self.held(losing(0.03))[1])

    def test_a_text_not_sung_or_longer_than_the_track(self) -> None:
        self.assert_none("not sung, 0.04 of the 30 word pairs", not_sung_reply())
        self.assert_none("text longer than the track", TOO_LONG)

    def test_a_document_over_the_bound(self) -> None:
        with mock.patch.object(sy_word_file, "MAX_TTML_BYTES", 100):
            self.assert_none(sy_word_file.TOO_LARGE, FITS)

    def test_with_no_list_it_is_tried_again(self) -> None:
        self.held(NO_PATH)
        self.assertIn(ADDED, self.held(FITS)[1])

    def test_a_failed_write_is_an_error(self) -> None:
        failed = OSError("disk full")
        with mock.patch.object(sy_word_file, "replace_atomically", side_effect=failed):
            code, out = self.held(FITS)
        self.assertEqual((code, self.ttml.exists()), (1, False))
        self.assertIn("ERROR write", out)

    def after(self, act: Callable[[], object], reply: str) -> str:
        """The output of a run whose child answers *reply* once *act* is done.

        The .lrc must stay as *act* left it.
        """
        left: list[bytes] = []
        child = fake_child(reply)

        def run(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> CompletedProcess[str]:
            act()
            left.append(self.lrc.read_bytes())
            return child(argv, timeout=timeout, memory_limit=memory_limit)

        out = self.run_sync("--word-times", *self.listing, child=run)[1]
        self.assertEqual([self.lrc.read_bytes()], left)
        return out

    def test_a_lrc_changed_under_the_run_is_said_and_not_listed(self) -> None:
        for reply in (FITS, NO_PATH):
            with self.subTest(reply=reply[:60]):
                self.provide(PROVIDER)
                out = self.after(lambda: self.provide(PROVIDER + "\n"), reply)
                self.assertIn(f"    no word times: {sy_word_file.CHANGED}\n", out)
                self.assertFalse(self.rows.exists())
                self.assertFalse(self.ttml.exists())

    def test_a_ttml_a_person_saved_under_the_run_is_kept(self) -> None:
        out = self.after(lambda: self.ttml.write_bytes(THEIRS), FITS)
        self.assertIn(sy_word_file.THEIRS, out)
        self.assertEqual(self.ttml.read_bytes(), THEIRS)


class ListedTest(HeldCase):
    """What each --by-hand-list row does to a track someone else timed."""

    def test_a_low_confidence_row_does_not_stop_its_words(self) -> None:
        self.list_row(bh.REASON_LOW)
        self.assertIn(ADDED, self.held(FITS, *self.listing)[1])
        self.assertIs(self.state(), wt.WordFile.CURRENT)

    def test_a_low_confidence_row_still_stops_a_track_this_tool_timed(self) -> None:
        self.provide("[by:machine timed]\n" + PROVIDER)
        self.list_row(bh.REASON_LOW)
        _code, out = self.held(NEVER, *self.listing)
        self.assertIn("skip: listed for timing by hand", out)

    def test_a_not_sung_row_stops_them(self) -> None:
        self.list_row(bh.REASON_NOT_SUNG)
        _code, out = self.held(NEVER, *self.listing)
        self.assertIn("skip: listed as not sung", out)

    def test_a_no_word_times_row_stops_them(self) -> None:
        self.held(NO_PATH, *self.listing)
        _code, out = self.held(NEVER, *self.listing)
        self.assertIn("skip: listed as no word times", out)


class RequestTest(HeldCase):
    """Only a track someone else timed sends its line starts to the child."""

    def sent(self, reply: str, *argv: str) -> Request:
        """The request one --word-times run gave its child, which answered *reply*."""
        sent: list[Request] = []
        child = fake_child(reply)

        def run(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> CompletedProcess[str]:
            text = Path(argv[argv.index("--request") + 1]).read_text(encoding="utf-8")
            sent.append(load_request(text))
            return child(argv, timeout=timeout, memory_limit=memory_limit)

        before = self.lrc.read_bytes() if self.lrc.exists() else None
        self.assertEqual(self.run_sync("--word-times", *argv, child=run)[0], 0)
        (request,) = sent
        if request.starts_ms is not None:
            self.assertEqual(self.lrc.read_bytes(), before)
        return request

    def test_every_lines_stamp_is_sent_blank_ones_too(self) -> None:
        self.assertEqual(self.sent(FITS).starts_ms, STAMPS)

    def test_lines_out_of_order_or_with_two_stamps_are_sent_in_time_order(self) -> None:
        self.provide("[00:20.000][00:05.000]la la\n[00:01.000]lo lo\n")
        sung = reply_for((LINES[1], LINES[0], LINES[0]), lost=0.0)
        self.assertEqual(self.sent(sung).starts_ms, (1000, 5000, 20_000))
        self.assertIs(self.state(), wt.WordFile.CURRENT)

    def test_a_track_this_tool_timed_sends_none(self) -> None:
        self.provide("[by:machine timed]\n" + PROVIDER)
        plain = reply_for((LINES[0], "", LINES[1]))
        self.assertIsNone(self.sent(plain).starts_ms)
        self.assertIsNone(self.sent(plain, "--overwrite").starts_ms)

    def test_an_untimed_track_sends_none(self) -> None:
        self.lrc.unlink()
        self.audio.with_suffix(".txt").write_text(
            "\n".join(LINES), encoding="utf-8", newline="\n"
        )
        self.assertIsNone(self.sent(GOOD).starts_ms)
