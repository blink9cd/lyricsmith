"""Tests for ak_progress and its use in `ak_sweep_run.visit_all`'s progress line.

Covers `format_duration`, `SweepTimer`, and the elapsed and time-left suffix that
`visit_all` adds to each album's printed progress line (but not to the label it hands
*should_pass_over*). Every clock is a fake, so nothing sleeps.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

from ak_layout import ToolLayout  # noqa: E402 - import follows the sys.path bootstrap
from ak_progress import (  # noqa: E402
    MIN_VISITS_FOR_ESTIMATE,
    SweepTimer,
    format_duration,
)
from ak_sweep_child import ChildEnv, ChildResult  # noqa: E402
from ak_sweep_run import MadeRun, VisitPlan, visit_all  # noqa: E402

_LAYOUT = ToolLayout(
    tool_name="sampletool",
    run_folder_name=".sampletool",
    is_track_name=lambda name: name.lower().endswith(".mp3"),
)


class _FakeClock:
    """A monotonic clock that reads *now*, moved forward by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FormatDurationTest(unittest.TestCase):
    """`format_duration` writes compact, whole-unit durations."""

    def test_seconds_minutes_and_hours(self) -> None:
        cases = {
            0.0: "0s",
            0.9: "0s",
            45.0: "45s",
            59.99: "59s",
            60.0: "1m",
            12 * 60 + 59: "12m",
            59 * 60 + 59: "59m",
            3600.0: "1h 00m",
            3600 + 5 * 60 + 30: "1h 05m",
            25 * 3600 + 59 * 60: "25h 59m",
        }
        for seconds, text in cases.items():
            with self.subTest(seconds=seconds):
                self.assertEqual(format_duration(seconds), text)

    def test_a_negative_duration_reads_as_zero(self) -> None:
        self.assertEqual(format_duration(-5.0), "0s")


class SweepTimerTest(unittest.TestCase):
    """`SweepTimer` shows elapsed at once, and an estimate after enough visits."""

    def test_elapsed_only_until_the_threshold(self) -> None:
        clock = _FakeClock()
        timer = SweepTimer(clock)
        self.assertEqual(timer.suffix(10), " · 0s elapsed")
        for _ in range(MIN_VISITS_FOR_ESTIMATE - 1):
            clock.now += 30.0
            timer.count_visit()
        self.assertEqual(timer.suffix(10), " · 1m elapsed")

    def test_estimate_is_average_visit_time_times_albums_left(self) -> None:
        clock = _FakeClock()
        timer = SweepTimer(clock)
        for _ in range(610):
            timer.count_visit()
        clock.now += 29 * 60
        self.assertEqual(timer.suffix(1623 - 610), " · 29m elapsed · about 48m left")

    def test_default_clock_is_monotonic(self) -> None:
        self.assertTrue(SweepTimer().suffix(1).startswith(" · 0s elapsed"))


def _ok_child(_a: Sequence[str], _t: float, *, env: ChildEnv = None) -> ChildResult:
    return ChildResult(0)


def _build_visit(_a: Path, name: str, _made: MadeRun[str]) -> str:
    return name


class VisitAllProgressTest(unittest.TestCase):
    """`visit_all` prints each label with the timer's suffix, and counts only visits."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.lib = Path(self._td.name) / "lib"
        self.albums = [self.lib / "Artist" / f"A{i}" for i in range(6)]
        for album in self.albums:
            album.mkdir(parents=True)

    def _run(
        self,
        clock: _FakeClock,
        should_pass_over: Callable[[Path, str, str], bool] | None = None,
    ) -> list[str]:
        notices: list[str] = []

        def _child(
            _argv: Sequence[str], _t: float, *, env: ChildEnv = None
        ) -> ChildResult:
            clock.now += 60.0
            return ChildResult(0)

        visit_all(
            self.lib,
            self.albums,
            layout=_LAYOUT,
            run_child=_child,
            sleep=lambda _s: None,
            progress=notices.append,
            plan_visit=lambda a, _n, _c: VisitPlan(["tool", str(a)], 10.0),
            read_tally=lambda _a, _r: None,
            build_visit=_build_visit,
            build_error_visit=lambda _a, n, _e: n,
            should_pass_over=should_pass_over,
            clock=clock,
        )
        return notices

    def test_progress_lines_gain_elapsed_then_an_estimate(self) -> None:
        notices = self._run(_FakeClock())
        self.assertEqual(
            notices,
            [
                "[1/6] Artist/A0 · 0s elapsed",
                "[2/6] Artist/A1 · 1m elapsed",
                "[3/6] Artist/A2 · 2m elapsed",
                "[4/6] Artist/A3 · 3m elapsed · about 3m left",
                "[5/6] Artist/A4 · 4m elapsed · about 2m left",
                "[6/6] Artist/A5 · 5m elapsed · about 1m left",
            ],
        )

    def test_passed_over_albums_keep_a_bare_label_and_skew_nothing(self) -> None:
        labels: list[str] = []

        def _pass_over(_album: Path, name: str, label: str) -> bool:
            labels.append(label)
            return name in {"Artist/A0", "Artist/A1"}

        notices = self._run(_FakeClock(), _pass_over)
        self.assertEqual(labels[:2], ["[1/6] Artist/A0", "[2/6] Artist/A1"])
        self.assertEqual(len(labels), 6)
        self.assertTrue(all(" · " not in label for label in labels))
        self.assertEqual(
            notices,
            [
                "[3/6] Artist/A2 · 0s elapsed",
                "[4/6] Artist/A3 · 1m elapsed",
                "[5/6] Artist/A4 · 2m elapsed",
                "[6/6] Artist/A5 · 3m elapsed · about 1m left",
            ],
        )

    def test_unvisited_default_clock_still_prints_elapsed(self) -> None:
        notices: list[str] = []
        visit_all(
            self.lib,
            self.albums[:1],
            layout=_LAYOUT,
            run_child=_ok_child,
            sleep=lambda _s: None,
            progress=notices.append,
            plan_visit=lambda a, _n, _c: VisitPlan(["tool", str(a)], 10.0),
            read_tally=lambda _a, _r: None,
            build_visit=_build_visit,
            build_error_visit=lambda _a, n, _e: n,
        )
        self.assertEqual(notices, ["[1/1] Artist/A0 · 0s elapsed"])


if __name__ == "__main__":
    unittest.main()
