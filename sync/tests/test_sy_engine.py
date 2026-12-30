"""Running one track's child process: success, timeout, crash, an unreadable reply."""

from __future__ import annotations

import dataclasses
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
import sy_engine  # noqa: E402 - import follows the sys.path bootstrap above
from at_models import LARGE_MODEL_NAME, WHISPER_MODEL_NAME  # noqa: E402 - same
from bounded_run import MemoryLimitExceeded, MemoryWatchFailed  # noqa: E402 - same
import sy_request as rq  # noqa: E402 - import follows the sys.path bootstrap above
from sy_cases import fake_child  # noqa: E402 - import follows the sys.path bootstrap above
from sy_types import MAX_TRACK_S  # noqa: E402 - import follows the sys.path bootstrap above
from lyrics_heard import Heard  # noqa: E402 - import follows the sys.path bootstrap above
from sy_lines import Span  # noqa: E402 - import follows the sys.path bootstrap above

REQUEST = rq.Request(
    Path("a.mp3"), (2, 3), Path("models"), (0, 0), Path("whisper-cli"), Path("w")
)
HEARD = Heard(30, 0.9)


class EngineTest(sy_cases.IsolatedCase):
    def test_a_good_reply_comes_back(self) -> None:
        good = rq.Reply(
            rq.STATUS_OK, 9, 0.02, (Span(0, 1, 0.5), Span(2, 3, 0.5)), HEARD
        )
        aligned = sy_engine.align(
            REQUEST, self.tmp, fake_child(rq.dump_reply(good)), 10.0
        )
        self.assertEqual((aligned.reply, aligned.detail), (good, ()))

    def test_a_held_reply_is_taken_only_for_a_request_with_line_starts(self) -> None:
        spans = (Span(0, 1, 0.5), Span(2, 3, 0.5))
        reply = rq.Reply(rq.STATUS_OK, 9, 0.02, spans, HEARD, lost=0.01)
        child = fake_child(rq.dump_reply(reply))
        held = dataclasses.replace(REQUEST, starts_ms=(0,))
        self.assertEqual(sy_engine.align(held, self.tmp, child, 10.0).reply, reply)
        refused = sy_engine.align(REQUEST, self.tmp, child, 10.0)
        self.assertIsNone(refused.reply)
        self.assertTrue(refused.detail[0].startswith("unreadable reply"))

    def test_the_request_is_written_where_the_child_reads_it(self) -> None:
        sy_engine.align(REQUEST, self.tmp, fake_child(None, code=1), 10.0)
        written = (self.tmp / sy_engine.REQUEST_NAME).read_text(encoding="utf-8")
        self.assertEqual(rq.load_request(written), REQUEST)

    def test_a_crash_carries_its_exit_and_the_last_error_lines(self) -> None:
        aligned = sy_engine.align(REQUEST, self.tmp, fake_child(None, code=3), 10.0)
        self.assertIsNone(aligned.reply)
        self.assertEqual(aligned.detail[0], "exit 3")
        self.assertIn("last words", aligned.detail)

    def test_a_timeout_and_a_failed_start_are_each_said(self) -> None:
        timeout = subprocess.TimeoutExpired(["x"], 1.0)
        timed_out = sy_engine.align(
            REQUEST, self.tmp, fake_child(None, raises=timeout), 1.0
        )
        self.assertEqual(timed_out.detail, ("timed out",))
        failed = sy_engine.align(
            REQUEST, self.tmp, fake_child(None, raises=OSError("no")), 1.0
        )
        self.assertTrue(failed.detail[0].startswith("could not start"))

    def test_an_unreadable_or_missing_reply_is_said(self) -> None:
        for reply in ("{}", None):
            with self.subTest(reply=reply):
                aligned = sy_engine.align(REQUEST, self.tmp, fake_child(reply), 1.0)
                self.assertTrue(aligned.detail[0].startswith("unreadable reply"))
                (self.tmp / sy_engine.REPLY_NAME).unlink(missing_ok=True)

    def test_a_not_sung_reply_comes_back(self) -> None:
        not_sung = rq.NotSung(Heard(30, 0.1), "what was heard")
        aligned = sy_engine.align(
            REQUEST, self.tmp, fake_child(rq.dump_reply(not_sung)), 10.0
        )
        self.assertEqual((aligned.reply, aligned.detail), (not_sung, ()))

    def test_the_timeout_is_two_minutes_plus_two_and_a_half_times_the_length(
        self,
    ) -> None:
        # A minute and twice the length to time it, as before the sung check, and
        # whisper-cli's own bound on top: a minute and half the length.
        self.assertEqual(sy_engine.child_timeout(100.0), 370.0)
        self.assertEqual(sy_engine.child_timeout(None), 120.0 + 2.5 * MAX_TRACK_S)

    def test_the_timeout_never_trusts_a_length_past_the_longest_track(self) -> None:
        self.assertEqual(sy_engine.child_timeout(1e9), 120.0 + 2.5 * MAX_TRACK_S)
        self.assertEqual(MAX_TRACK_S, 3600)

    def test_the_child_is_bounded_in_memory_by_its_length_and_model(self) -> None:
        limits: list[int] = []
        child = fake_child(None, code=1)

        def recording(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> subprocess.CompletedProcess[str]:
            limits.append(memory_limit)
            return child(argv, timeout=timeout, memory_limit=memory_limit)

        large = dataclasses.replace(REQUEST, whisper_model=LARGE_MODEL_NAME)
        sy_engine.align(REQUEST, self.tmp, recording, 100.0)
        sy_engine.hear(large, self.tmp, recording, None)
        self.assertEqual(
            limits,
            [
                sy_engine.child_memory_limit(100.0),
                sy_engine.child_memory_limit(None, model=LARGE_MODEL_NAME),
            ],
        )

    def test_the_memory_bound_grows_with_the_length_up_to_the_longest_track(
        self,
    ) -> None:
        def bound(seconds: float | None, model: str = WHISPER_MODEL_NAME) -> int:
            # A machine roomy enough that the share of its memory never holds the bound.
            return sy_engine.child_memory_limit(seconds, model=model, physical=1 << 50)

        self.assertLess(bound(30.0), bound(300.0))
        self.assertEqual(bound(None), bound(float(MAX_TRACK_S)))
        self.assertEqual(bound(1e9), bound(float(MAX_TRACK_S)))
        self.assertGreater(bound(30.0, model=LARGE_MODEL_NAME), bound(30.0))
        self.assertIsInstance(bound(12.3), int)

    def test_the_bound_is_held_to_a_share_of_the_machines_memory(self) -> None:
        bound = sy_engine.child_memory_limit
        formula = bound(300.0, physical=1 << 50)
        roomy = int(formula / sy_engine.CAP_FRACTION) + 1
        self.assertEqual(bound(300.0, physical=roomy), formula)
        small = 4 << 30
        self.assertEqual(
            bound(300.0, physical=small), int(small * sy_engine.CAP_FRACTION)
        )
        self.assertEqual(sy_engine.CAP_FRACTION, 0.75)

    def test_an_unknown_machine_memory_leaves_the_formula(self) -> None:
        with mock.patch.object(sy_engine, "physical_memory", return_value=None):
            self.assertEqual(
                sy_engine.child_memory_limit(300.0),
                sy_engine.child_memory_limit(300.0, physical=1 << 50),
            )

    def test_the_machine_memory_is_read_when_none_is_given(self) -> None:
        with mock.patch.object(sy_engine, "physical_memory", return_value=4 << 30):
            self.assertEqual(sy_engine.child_memory_limit(300.0), 3 << 30)

    def test_physical_memory_is_pages_times_page_size(self) -> None:
        sizes = {"SC_PAGE_SIZE": 16384, "SC_PHYS_PAGES": 1000}
        self.assertEqual(sy_engine.physical_memory(sizes.__getitem__), 16384000)

    def test_physical_memory_is_unknown_without_sysconf_or_an_answer(self) -> None:
        def refuses(name: str) -> int:
            raise ValueError(name)

        def unanswered(name: str) -> int:
            return -1

        self.assertIsNone(sy_engine.physical_memory(None))
        self.assertIsNone(sy_engine.physical_memory(refuses))
        self.assertIsNone(sy_engine.physical_memory(unanswered))

    def test_a_child_past_its_memory_bound_is_said(self) -> None:
        cases = (
            (
                MemoryLimitExceeded(["x"], 3 << 30, 4 << 30),
                "passed its memory bound of 3 GiB",
            ),
            (MemoryWatchFailed(["x"], 3 << 30), "its memory could not be watched"),
        )
        for error, words in cases:
            with self.subTest(words=words):
                aligned = sy_engine.align(
                    REQUEST, self.tmp, fake_child(None, raises=error), 1.0
                )
                self.assertIsNone(aligned.reply)
                self.assertEqual(len(aligned.detail), 1)
                self.assertIn(words, aligned.detail[0])

    def test_the_argv_runs_the_child_with_this_interpreter(self) -> None:
        argv = sy_engine.child_argv(self.tmp)
        self.assertEqual((argv[0], Path(argv[1]).name), (sys.executable, "sy_child.py"))

    def test_track_seconds_reads_the_length_or_none(self) -> None:
        track = sy_cases.fixtures.TrackSpec("01 A.mp3", seconds=2.0)
        (audio,) = sy_cases.fixtures.build_album(self.tmp, (track,))
        self.assertAlmostEqual(sy_engine.track_seconds(audio) or 0.0, 2.0, delta=0.2)
        junk = self.tmp / "junk.mp3"
        junk.write_bytes(b"not audio")
        self.assertIsNone(sy_engine.track_seconds(junk))
        self.assertIsNone(sy_engine.track_seconds(self.tmp / "gone.mp3"))

    def test_only_a_positive_length_is_a_length(self) -> None:
        for length, seconds in (
            (0.5, 0.5),
            (0, None),
            (-1.0, None),
            ("2", None),
            (True, None),
            (float("inf"), None),
            (float("nan"), None),
            (float("-inf"), None),
        ):
            with self.subTest(length=length):
                found = SimpleNamespace(info=SimpleNamespace(length=length))
                audio = self.tmp / "a.mp3"
                audio.write_bytes(b"")
                with mock.patch.object(sy_engine.mutagen, "File", return_value=found):
                    self.assertEqual(sy_engine.track_seconds(audio), seconds)
