"""``--word-times`` end to end: what lands beside each track, and what each row says."""

from __future__ import annotations

import contextlib
import io
import signal
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
import lyricsmith_word_times as wt  # noqa: E402 - follows the bootstrap above
import sy_by_hand as bh  # noqa: E402 - import follows the sys.path bootstrap above
import sy_lrc  # noqa: E402 - import follows the sys.path bootstrap above
import sy_models  # noqa: E402 - import follows the sys.path bootstrap above
import sy_modes  # noqa: E402 - import follows the sys.path bootstrap above
import sy_plan  # noqa: E402 - import follows the sys.path bootstrap above
import sy_word_file  # noqa: E402 - import follows the sys.path bootstrap above
import sync  # noqa: E402 - import follows the sys.path bootstrap above
from at_engine import Runner  # noqa: E402 - import follows the sys.path bootstrap above
from sy_cases import fake_child, not_sung_reply, reply_for  # noqa: E402 - follows it
from sy_request import STATUS_TOO_LONG, Reply, dump_reply  # noqa: E402 - follows it
from sy_lines import Span  # noqa: E402 - import follows the sys.path bootstrap above
from sy_types import Label, TimedLrc  # noqa: E402 - follows the bootstrap above
from test_sy_cli import (  # noqa: E402 - the black-box suite's own stand-ins
    DISPATCHED,
    LINES,
    TINY,
    VERSION,
    RecordingAlbum,
)

fixtures = sy_cases.fixtures

GOOD = reply_for(LINES)
#: Confident enough for lines, not for words.
WEAK = reply_for(LINES, score=0.2)
SLOW = reply_for(LINES, widths=(9, 9, 9))
TOO_LONG = dump_reply(Reply(STATUS_TOO_LONG, 1, 0.02, (), sy_cases.HEARD))
THEIRS = b"<tt>mine</tt>\n"


class WordTimesCase(sy_cases.IsolatedCase):
    """One untimed track, the run under test, and the files beside it."""

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(mock.patch.object(sy_models, "MANIFEST", TINY))
        self.models = sy_cases.model_folder(self.tmp / "models", TINY)
        self.whisper = sy_cases.invented_whisper_models(self, self.tmp / "whisper")
        self.album = self.tmp / "Album"
        track = fixtures.TrackSpec("01 A.mp3", seconds=1.0, txt="\n".join(LINES))
        (self.audio,) = fixtures.build_album(self.album, (track,))
        self.lrc = self.audio.with_suffix(".lrc")
        self.ttml = self.audio.with_suffix(".ttml")
        self.rows = self.tmp / "by-hand.tsv"
        self.embed = RecordingAlbum()

    def main(self, *argv: str, child: Runner) -> tuple[int, str, str]:
        """main() on *argv* and the model folders, with *child*; its code and output."""
        seams = sy_modes.Seams(
            run=child,
            embed=self.embed,
            album_entry=self.tmp / "album.py",
            find_spec=lambda name: object(),
            which=lambda name: f"/usr/bin/{name}",
            version=lambda name: VERSION,
        )
        out, err = io.StringIO(), io.StringIO()
        full = [*argv, "--model-dir", str(self.models)]
        full += ["--whisper-model-dir", str(self.whisper)]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sync.main(full, seams=seams, prog=DISPATCHED)
        return code, out.getvalue(), err.getvalue()

    def run_sync(self, *argv: str, child: Runner | None = None) -> tuple[int, str]:
        """A run over the album with *child*, by default a good one; code and output."""
        code, out, err = self.main(
            "--path", str(self.album), *argv, child=child or fake_child(GOOD)
        )
        self.assertEqual(err, "")
        return code, out

    def words(self, reply: str = GOOD, *argv: str) -> tuple[int, str]:
        """A --word-times run whose child answers *reply*."""
        return self.run_sync("--word-times", *argv, child=fake_child(reply))

    def timed(self) -> bytes:
        """The track timed by a run without --word-times; its .lrc's bytes."""
        self.assertEqual(self.run_sync()[0], 0)
        self.assertFalse(self.ttml.exists())
        return self.lrc.read_bytes()

    def state(self) -> wt.WordFile:
        """What sits under the .ttml's name."""
        return wt.word_file(self.audio)

    def landing_then(self, stop: Callable[[], None]) -> None:
        """Each .lrc write lands, then *stop* runs before the write returns."""
        real = sy_lrc.write_lrc

        def write(audio: Path, text: str) -> None:
            real(audio, text)
            stop()

        self.enterContext(mock.patch.object(sy_lrc, "write_lrc", write))

    def listed(self) -> list[tuple[str, str]]:
        """Each --by-hand-list row's reason and detail."""
        return [(r.reason, r.detail) for r in bh.read_by_hand_list(self.rows)]


class TimingTest(WordTimesCase):
    """A track timed now gets both files, and never loses its .lrc to the second."""

    def test_both_files_land_and_the_lrc_is_the_same_as_without(self) -> None:
        before = self.timed()
        self.lrc.unlink()
        self.audio.with_suffix(".txt").write_text(
            "\n".join(LINES), encoding="utf-8", newline="\n"
        )
        code, out = self.words()
        self.assertEqual((code, self.lrc.read_bytes()), (0, before))
        self.assertIs(self.state(), wt.WordFile.CURRENT)
        self.assertIn(b"<ttm:title>01 A</ttm:title>", self.ttml.read_bytes())
        self.assertIn("timed", out)

    def test_under_the_word_floor_only_the_lrc_lands_and_the_row_is_listed(
        self,
    ) -> None:
        code, out = self.words(WEAK, "--by-hand-list", str(self.rows))
        self.assertEqual(code, 0)
        self.assertTrue(self.lrc.exists())
        self.assertFalse(self.ttml.exists())
        why = "median line confidence 0.20, under 0.30"
        self.assertIn(f"    no word times: {why}\n", out)
        self.assertEqual(self.listed(), [(bh.REASON_NO_WORDS, why)])

    def test_a_persons_ttml_is_left_and_said_but_not_listed(self) -> None:
        self.ttml.write_bytes(THEIRS)
        code, out = self.words(GOOD, "--by-hand-list", str(self.rows))
        self.assertEqual((code, self.ttml.read_bytes()), (0, THEIRS))
        self.assertIn(sy_word_file.THEIRS, out)
        self.assertFalse(self.rows.exists())

    def test_a_failed_ttml_write_keeps_and_embeds_the_lrc(self) -> None:
        failed = OSError("disk full")
        with mock.patch.object(sy_word_file, "replace_atomically", side_effect=failed):
            code, out = self.words(GOOD, "--embed")
        self.assertEqual(code, 1)
        self.assertIn("ERROR write", out)
        self.assertIn("its .lrc was written, its .ttml was not written: disk full", out)
        self.assertTrue(self.lrc.exists())
        self.assertEqual(len(self.embed.calls), 1)

    def test_a_document_over_the_bound_is_not_written(self) -> None:
        with mock.patch.object(sy_word_file, "MAX_TTML_BYTES", 100):
            _code, out = self.words()
        self.assertIn(sy_word_file.TOO_LARGE, out)
        self.assertFalse(self.ttml.exists())

    def test_an_overwrite_replaces_both(self) -> None:
        self.words()
        old = self.ttml.read_bytes()
        code, _out = self.words(SLOW, "--overwrite")
        self.assertEqual((code, self.state()), (0, wt.WordFile.CURRENT))
        self.assertNotEqual(self.ttml.read_bytes(), old)

    def test_an_overwrite_without_the_option_removes_the_old_words(self) -> None:
        self.words()
        code, out = self.run_sync("--overwrite", child=fake_child(SLOW))
        self.assertEqual((code, self.state()), (0, wt.WordFile.ABSENT))
        self.assertIn("    removed 01 A.ttml: ", out)


class FillTest(WordTimesCase):
    """A track timed before gets its words, its .lrc untouched."""

    def test_the_words_are_added_and_nothing_is_embedded(self) -> None:
        before = self.timed()
        code, out = self.words(GOOD, "--embed")
        self.assertEqual((code, self.lrc.read_bytes()), (0, before))
        self.assertIs(self.state(), wt.WordFile.CURRENT)
        self.assertIn("word times added", out)
        self.assertEqual(self.embed.calls, [])
        # And a second run has nothing to do.
        _code, out = self.words()
        self.assertIn("skip: already timed 1", out)

    def test_a_stale_file_is_removed_then_filled_in(self) -> None:
        self.words()
        self.lrc.write_bytes(self.lrc.read_bytes() + b"\n")
        _code, out = self.words()
        self.assertIn("    removed 01 A.ttml: ", out)
        self.assertIn("word times added", out)
        self.assertIs(self.state(), wt.WordFile.CURRENT)

    def test_a_persons_ttml_is_skipped_and_said(self) -> None:
        self.timed()
        self.ttml.write_bytes(THEIRS)
        _code, out = self.words()
        self.assertIn("skip: already timed", out)
        self.assertIn("    01 A.ttml is not this tool's: left alone\n", out)
        self.assertEqual(self.ttml.read_bytes(), THEIRS)

    def test_each_reason_for_none_is_a_planned_outcome_listed_once(self) -> None:
        before = self.timed()
        cases = (
            (WEAK, "median line confidence 0.20, under 0.30"),
            (SLOW, sy_word_file.MOVED),
            (not_sung_reply(), "not sung, 0.04 of the 30 word pairs heard are"),
            (TOO_LONG, "text longer than the track"),
        )
        for reply, why in cases:
            with self.subTest(why=why):
                self.rows.unlink(missing_ok=True)
                code, out = self.words(reply, "--by-hand-list", str(self.rows))
                self.assertEqual(code, 0)
                self.assertIn(f"    no word times: {why}", out)
                ((reason, detail),) = self.listed()
                self.assertEqual(reason, bh.REASON_NO_WORDS)
                self.assertTrue(detail.startswith(why), detail)
                self.assertFalse(self.ttml.exists())
                self.assertEqual(self.lrc.read_bytes(), before)

    def test_a_listed_track_is_not_filled_again_but_is_re_timed(self) -> None:
        self.timed()
        listing = ("--by-hand-list", str(self.rows))
        self.words(WEAK, *listing)
        _code, out = self.words(GOOD, *listing)
        self.assertIn("skip: listed as no word times", out)
        self.assertFalse(self.ttml.exists())
        _code, out = self.words(GOOD, "--overwrite", *listing)
        self.assertIn("re-timed", out)
        self.assertEqual((self.listed(), self.state()), ([], wt.WordFile.CURRENT))

    def test_filling_in_at_last_drops_the_row(self) -> None:
        # Its row was read, then removed by hand, before the fill that worked.
        self.timed()
        row = bh.Row(str(self.audio), bh.REASON_NO_WORDS, "x")
        self.rows.write_bytes(bh.format_rows([row]))
        timed = TimedLrc((0,), wt.digest(self.lrc.read_bytes()))
        spans = (Span(0, 1, 0.9), Span(1, 2, 0.9))
        aligned = sy_word_file.Alignment(("la",), spans, 0.02, 0.9)
        result = sy_word_file.filled(
            self.audio, timed, aligned, (0.0,), Label("1", "2", "3")
        )
        bh.Recorder(self.rows, [row]).record(result)
        self.assertEqual(self.listed(), [])

    def test_a_lrc_changed_under_the_run_gets_no_words(self) -> None:
        self.timed()
        good = fake_child(GOOD)

        def edits(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> CompletedProcess[str]:
            self.lrc.write_bytes(self.lrc.read_bytes() + b"\n")
            return good(argv, timeout=timeout, memory_limit=memory_limit)

        listing = ("--by-hand-list", str(self.rows))
        code, out = self.run_sync("--word-times", *listing, child=edits)
        self.assertIn(sy_word_file.CHANGED, out)
        self.assertEqual((code, self.state()), (0, wt.WordFile.ABSENT))
        self.assertFalse(self.rows.exists())

    def test_a_failed_write_is_an_error(self) -> None:
        before = self.timed()
        failed = OSError("disk full")
        with mock.patch.object(sy_word_file, "replace_atomically", side_effect=failed):
            code, out = self.words()
        self.assertEqual((code, self.lrc.read_bytes()), (1, before))
        self.assertIn("ERROR write", out)

    def test_a_lrc_that_cannot_be_hashed_is_the_tracks_error(self) -> None:
        self.timed()
        refused = PermissionError(13, "Permission denied", str(self.lrc))
        with mock.patch.object(sy_plan, "word_file", side_effect=refused):
            code, out = self.words()
        self.assertEqual(code, 1)
        self.assertIn("01 A.lrc: Permission denied", out)

    def test_a_lrc_of_headers_alone_has_no_words_to_add(self) -> None:
        self.lrc.write_text(
            "[by:machine timed]\n[00:01.000][Chorus]\n", encoding="utf-8", newline="\n"
        )
        _code, out = self.words()
        self.assertIn("skip: already timed", out)

    def test_a_ctrl_c_once_the_ttml_landed_counts_the_track(self) -> None:
        self.timed()
        real = sy_word_file.replace_atomically

        def land_then_stop(target: Path, data: bytes) -> None:
            real(target, data)
            raise KeyboardInterrupt

        with mock.patch.object(sy_word_file, "replace_atomically", land_then_stop):
            code, out = self.words()
        self.assertEqual(code, 130)
        self.assertIn("word times added 1", out)


class StaleTest(WordTimesCase):
    """Any run removes a stale file of this tool's; a dry run only says so."""

    def test_a_run_without_the_option_removes_it(self) -> None:
        self.words()
        self.lrc.write_bytes(self.lrc.read_bytes() + b"\n")
        code, out = self.run_sync("--dry-run")
        self.assertEqual((code, self.state()), (0, wt.WordFile.STALE))
        self.assertIn("    would remove 01 A.ttml: ", out)
        _code, out = self.run_sync()
        self.assertEqual(self.state(), wt.WordFile.ABSENT)
        self.assertIn("    removed 01 A.ttml: ", out)

    def test_a_dry_run_plans_the_fill_and_says_nothing_of_a_current_file(self) -> None:
        self.timed()
        self.assertIn("add word times", self.run_sync("--word-times", "--dry-run")[1])
        self.words()
        self.assertNotIn("would remove", self.run_sync("--dry-run")[1])

    def test_a_row_that_is_no_track_is_not_judged(self) -> None:
        linked = self.album / "02 B.mp3"
        linked.symlink_to(self.audio.name)
        beside = linked.with_suffix(".ttml")
        beside.write_bytes(wt.sealed("1", wt.digest(b"gone"), b"<tt/>"))
        self.assertNotIn("would remove", self.run_sync("--dry-run")[1])
        self.run_sync()
        self.assertTrue(beside.exists())

    def test_a_dry_run_survives_a_lrc_it_cannot_read(self) -> None:
        self.words()
        with mock.patch.object(sy_modes, "word_file", side_effect=OSError("no")):
            code, out = self.run_sync("--dry-run")
        self.assertEqual(code, 0)
        self.assertNotIn("would remove", out)


class NamedTest(WordTimesCase):
    """Every .ttml removed is named, however the track or the run then ends."""

    REMOVED = "    removed 01 A.ttml: its word times were of an earlier .lrc\n"

    def stale(self) -> None:
        """A .ttml of this tool's whose .lrc was changed by hand since."""
        self.words()
        self.lrc.write_bytes(self.lrc.read_bytes() + b"\n")

    def test_a_track_that_then_fails_still_names_it_once(self) -> None:
        self.stale()
        code, out = self.run_sync("--word-times", child=fake_child(None, code=9))
        self.assertEqual((code, out.count(self.REMOVED)), (1, 1))

    def test_a_warning_is_on_the_row(self) -> None:
        self.stale()
        refused = PermissionError(13, "Permission denied")
        with mock.patch.object(wt, "drop_stale", side_effect=refused):
            code, out = self.run_sync()
        self.assertEqual(code, 0)
        warning = "warning: could not remove the stale 01 A.ttml: Permission denied"
        self.assertIn(f"    {warning}\n", out)

    def test_a_ctrl_c_while_the_words_are_added_names_it(self) -> None:
        self.stale()
        child = fake_child(None, raises=KeyboardInterrupt())
        code, out = self.run_sync("--word-times", child=child)
        self.assertEqual((code, self.state()), (130, wt.WordFile.ABSENT))
        self.assertIn(f"stopped at 01 A.mp3\n{self.REMOVED}", out)

    def test_a_ctrl_c_before_the_new_words_land_names_the_old(self) -> None:
        self.words()
        stop = mock.patch.object(
            sy_word_file, "replace_atomically", side_effect=KeyboardInterrupt
        )
        with stop:
            code, out = self.words(SLOW, "--overwrite", "--record")
        self.assertEqual((code, self.state()), (130, wt.WordFile.ABSENT))
        self.assertIn(self.REMOVED, out)
        self.assertIn("\nre-timed 1\n", out)
        (record,) = self.album.glob(".lyricsmith/sync/*/record.json")
        self.assertIn(self.REMOVED.strip(), record.read_text(encoding="utf-8"))

    def test_a_ctrl_c_as_the_lrc_lands_leaves_no_stale_words(self) -> None:
        self.words()
        self.landing_then(lambda: signal.raise_signal(signal.SIGINT))
        code, out = self.words(SLOW, "--overwrite")
        self.assertEqual((code, self.state()), (130, wt.WordFile.ABSENT))
        self.assertIn(self.REMOVED, out)

    def test_a_lrc_that_landed_though_its_write_failed_leaves_none(self) -> None:
        self.words()

        def fail() -> None:
            raise OSError("folder not synced")

        self.landing_then(fail)
        code, out = self.words(SLOW, "--overwrite")
        self.assertEqual((code, self.state()), (1, wt.WordFile.ABSENT))
        self.assertIn(f"{self.REMOVED}    its .lrc is in place", out)


class NoLettersTest(WordTimesCase):
    """A text with nothing to align never reaches the child, nor the words."""

    def test_no_plan_takes_one(self) -> None:
        child = fake_child(None, raises=AssertionError("a child ran"))
        self.audio.with_suffix(".txt").write_text(
            "[Chorus]\n1999\n", encoding="utf-8", newline="\n"
        )
        _code, out = self.run_sync("--word-times", child=child)
        self.assertIn("skip: no untimed text", out)
        self.lrc.write_text(
            "[by:machine timed]\n[00:01.000][Chorus]\n[00:02.000]1999\n",
            encoding="utf-8",
            newline="\n",
        )
        _code, out = self.run_sync("--word-times", child=child)
        self.assertIn("skip: already timed", out)
        _code, out = self.run_sync("--word-times", "--overwrite", child=child)
        self.assertIn("skip: no untimed text", out)
        self.assertFalse(self.ttml.exists())


class MisplacedTest(WordTimesCase):
    def test_the_other_modes_refuse_the_option(self) -> None:
        for argv in (
            ("--mode", "hear", "--path", "x", "--hearing-log", "y"),
            ("--mode", "fetch-models"),
        ):
            with self.subTest(argv=argv):
                code, _out, err = self.main(
                    *argv, "--word-times", child=fake_child(GOOD)
                )
                self.assertEqual(code, 2)
                self.assertIn("--word-times is ", err)
