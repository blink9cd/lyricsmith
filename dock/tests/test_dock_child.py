"""Tests for ``ld_child``: graceful SIGINT forwarding, timeouts, and process-tree kill."""

from __future__ import annotations

import io
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
if str(_DOCK_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "src"))

import ld_child  # noqa: E402 - sibling src/ inserted above
import ld_global  # noqa: E402 - verifies re-exports


class _FakeProcess:
    """Minimal Popen stand-in scripting wait(), send_signal(), and kill()."""

    def __init__(
        self,
        waits: list[int | BaseException],
        *,
        signal_error: OSError | None = None,
        kill_error: OSError | None = None,
    ) -> None:
        self._waits = list(waits)
        self._signal_error = signal_error
        self._kill_error = kill_error
        self.pid = 0
        self.wait_timeouts: list[float | None] = []
        self.signals: list[int] = []
        self.killed = False

    def wait(self, timeout: float | None = None) -> int:
        self.wait_timeouts.append(timeout)
        outcome = self._waits.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def send_signal(self, sig: int) -> None:
        self.signals.append(sig)
        if self._signal_error is not None:
            raise self._signal_error

    def kill(self) -> None:
        self.killed = True
        if self._kill_error is not None:
            raise self._kill_error


class GracefulChildTest(unittest.TestCase):
    """``run_graceful_child`` forwards SIGINT and honors the 360 s stop grace window."""

    def test_normal_exit_returns_returncode_without_signaling(self) -> None:
        proc = _FakeProcess([0])
        code = ld_global.run_graceful_child(
            ["py", "child.py"], timeout=60.0, popen=lambda argv: proc
        )
        self.assertEqual(code, 0)
        self.assertEqual(proc.wait_timeouts, [60.0])
        self.assertEqual(proc.signals, [])
        self.assertFalse(proc.killed)

    def test_sigint_forwards_signal_and_waits_grace_period(self) -> None:
        proc = _FakeProcess([KeyboardInterrupt(), 130])
        with mock.patch.object(ld_child, "CAN_FORWARD_SIGNALS", True):
            code = ld_child.run_graceful_child(
                ["py", "child.py"], timeout=60.0, popen=lambda argv: proc
            )
        self.assertEqual(code, 130)
        self.assertEqual(proc.signals, [signal.SIGINT])
        self.assertEqual(proc.wait_timeouts, [60.0, ld_child.STOP_GRACE_S])
        self.assertFalse(proc.killed)

    def test_sigint_on_windows_tree_kills_without_sigterm(self) -> None:
        proc = _FakeProcess([KeyboardInterrupt(), 0])
        with mock.patch.object(ld_child, "CAN_FORWARD_SIGNALS", False):
            code = ld_child.run_graceful_child(
                ["py", "child.py"], timeout=60.0, popen=lambda argv: proc
            )
        self.assertEqual(code, 130)
        self.assertEqual(proc.signals, [])
        self.assertTrue(proc.killed)
        self.assertEqual(proc.wait_timeouts, [60.0, ld_child.KILL_WAIT_S])

    def test_grace_timeout_and_second_interrupt_kill_child(self) -> None:
        for second_exc in (
            subprocess.TimeoutExpired(["py"], 360.0),
            KeyboardInterrupt(),
        ):
            with self.subTest(second_exc=type(second_exc).__name__):
                proc = _FakeProcess([KeyboardInterrupt(), second_exc, -9])
                with mock.patch.object(ld_child, "CAN_FORWARD_SIGNALS", True):
                    code = ld_child.run_graceful_child(
                        ["py", "child.py"], timeout=60.0, popen=lambda argv: proc
                    )
                self.assertEqual(code, 130)
                self.assertTrue(proc.killed)
                self.assertEqual(
                    proc.wait_timeouts,
                    [60.0, ld_child.STOP_GRACE_S, ld_child.KILL_WAIT_S],
                )

    def test_unreaped_child_after_kill_returns_without_raising(self) -> None:
        for post_kill_exc in (
            subprocess.TimeoutExpired(["py"], 30.0),
            KeyboardInterrupt(),
        ):
            with self.subTest(post_kill_exc=type(post_kill_exc).__name__):
                proc = _FakeProcess(
                    [
                        KeyboardInterrupt(),
                        subprocess.TimeoutExpired(["py"], 360.0),
                        post_kill_exc,
                    ]
                )
                with mock.patch.object(ld_child, "CAN_FORWARD_SIGNALS", True):
                    code = ld_child.run_graceful_child(
                        ["py", "child.py"], timeout=60.0, popen=lambda argv: proc
                    )
                self.assertEqual(code, 130)
                self.assertTrue(proc.killed)

    def test_outer_timeout_forwards_signal_and_prints_notice_without_traceback(
        self,
    ) -> None:
        proc = _FakeProcess([subprocess.TimeoutExpired(["py"], 60.0), 0])
        err = io.StringIO()
        with mock.patch.object(ld_child, "CAN_FORWARD_SIGNALS", True):
            code = ld_child.run_graceful_child(
                ["py", "child.py"],
                timeout=60.0,
                popen=lambda argv: proc,
                err_stream=err,
            )
        self.assertEqual(code, 1)
        self.assertEqual(proc.signals, [signal.SIGINT])
        self.assertIn("timed out", err.getvalue())
        self.assertFalse(proc.killed)

    def test_signal_and_kill_oserror_are_ignored_when_child_already_exited(
        self,
    ) -> None:
        proc = _FakeProcess(
            [
                subprocess.TimeoutExpired(["py"], 10.0),
                subprocess.TimeoutExpired(["py"], 360.0),
                7,
            ],
            signal_error=ProcessLookupError(),
            kill_error=ProcessLookupError(),
        )
        err = io.StringIO()
        with mock.patch.object(ld_child, "CAN_FORWARD_SIGNALS", True):
            code = ld_child.run_graceful_child(
                ["py", "child.py"],
                timeout=10.0,
                popen=lambda argv: proc,
                err_stream=err,
            )
        self.assertEqual(code, 7)
        self.assertTrue(proc.killed)

    def test_pump_stream_retains_tail_past_cap_and_survives_sink_errors(self) -> None:
        from collections import deque

        lines = [f"line {i}\n" for i in range(ld_child.MAX_CAPTURED_LINES + 50)]
        head: list[str] = []
        tail: deque[str] = deque(maxlen=ld_child.MAX_TAIL_LINES)
        sink = io.StringIO()
        ld_child._pump_stream(io.StringIO("".join(lines)), sink, head, tail)
        self.assertEqual(len(head), ld_child.MAX_CAPTURED_LINES)
        self.assertEqual(len(tail), 50)
        self.assertEqual(tail[-1], f"line {ld_child.MAX_CAPTURED_LINES + 49}")

        class _BrokenSink(io.StringIO):
            def write(self, s: str) -> int:
                raise OSError("broken pipe")

        head2: list[str] = []
        tail2: deque[str] = deque(maxlen=ld_child.MAX_TAIL_LINES)
        ld_child._pump_stream(
            io.StringIO("keep me\nand me\n"), _BrokenSink(), head2, tail2
        )
        self.assertEqual(head2, ["keep me", "and me"])


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
