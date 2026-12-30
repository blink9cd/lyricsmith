"""Tests for ``ld_global`` process-group launch and tree-kill escalation."""

from __future__ import annotations

import signal
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ld_global  # noqa: E402 - import follows sys.path bootstrap


class _FakeTreeProcess:
    """Minimal process stub with a PID for tree-kill escalation tests."""

    def __init__(self, waits: list[int | BaseException], *, pid: int = 4242) -> None:
        self.pid = pid
        self._waits = list(waits)
        self.signals: list[int] = []
        self.killed = False

    def wait(self, timeout: float | None = None) -> int:
        outcome = self._waits.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def send_signal(self, sig: int) -> None:
        self.signals.append(sig)

    def kill(self) -> None:
        self.killed = True


class ProcessGroupTreeKillTest(unittest.TestCase):
    """``run_graceful_child`` spawns in a process group and tree-kills on escalation."""

    def test_default_launcher_spawns_in_own_process_group(self) -> None:
        seen_kwargs: list[dict[str, object]] = []
        proc = _FakeTreeProcess([0])

        def fake_popen(argv: list[str], **kwargs: object) -> _FakeTreeProcess:
            seen_kwargs.append(kwargs)
            return proc

        with mock.patch.object(subprocess, "Popen", side_effect=fake_popen):
            code = ld_global.run_graceful_child(["py", "child.py"], timeout=30.0)
        self.assertEqual(code, 0)
        self.assertEqual(len(seen_kwargs), 1)
        if sys.platform == "win32":
            self.assertEqual(
                seen_kwargs[0].get("creationflags"),
                subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        else:
            self.assertTrue(seen_kwargs[0].get("start_new_session"))

    def test_forced_kill_escalation_calls_tree_kill(self) -> None:
        import os

        proc = _FakeTreeProcess(
            [KeyboardInterrupt(), subprocess.TimeoutExpired(["py"], 360.0), -9],
            pid=5150,
        )
        killed_pids: list[int] = []
        pg_signals: list[tuple[int, int]] = []
        with mock.patch.object(ld_global, "CAN_FORWARD_SIGNALS", True):
            if hasattr(os, "killpg"):
                with mock.patch.object(
                    os,
                    "killpg",
                    side_effect=lambda p, s: pg_signals.append((p, s)),
                ):
                    code = ld_global.run_graceful_child(
                        ["py", "child.py"],
                        timeout=60.0,
                        popen=lambda argv: proc,
                        kill_tree=killed_pids.append,
                    )
                self.assertEqual(pg_signals, [(5150, signal.SIGINT)])
            else:
                code = ld_global.run_graceful_child(
                    ["py", "child.py"],
                    timeout=60.0,
                    popen=lambda argv: proc,
                    kill_tree=killed_pids.append,
                )
                self.assertEqual(proc.signals, [signal.SIGINT])
        self.assertEqual(code, 130)
        self.assertEqual(killed_pids, [5150])
        self.assertTrue(proc.killed)

    def test_kill_process_tree_delegates_and_ignores_errors(self) -> None:
        import bounded_run

        with mock.patch.object(bounded_run, "kill_tree") as mock_kill:
            ld_global._kill_process_tree(0)
            mock_kill.assert_not_called()
            ld_global._kill_process_tree(4242)
            mock_kill.assert_called_once_with(4242)

        for error in (
            OSError("already exited"),
            ValueError("bad pid"),
            subprocess.TimeoutExpired(["taskkill"], 10.0),
        ):
            with (
                self.subTest(error=type(error).__name__),
                mock.patch.object(bounded_run, "kill_tree", side_effect=error),
            ):
                ld_global._kill_process_tree(4242)

    def test_windows_stop_tree_kills_before_process_kill_and_without_sigterm(
        self,
    ) -> None:
        events: list[str] = []

        class _RecordingProcess(_FakeTreeProcess):
            def wait(self, timeout: float | None = None) -> int:
                events.append("wait")
                return super().wait(timeout)

            def send_signal(self, sig: int) -> None:
                events.append(f"signal:{sig}")
                super().send_signal(sig)

            def kill(self) -> None:
                events.append("kill")
                super().kill()

        proc = _RecordingProcess([KeyboardInterrupt(), 1], pid=5150)

        def record_tree_kill(pid: int) -> None:
            events.append(f"kill_tree:{pid}")

        with mock.patch.object(ld_global, "CAN_FORWARD_SIGNALS", False):
            code = ld_global.run_graceful_child(
                ["py", "child.py"],
                timeout=60.0,
                popen=lambda argv: proc,
                kill_tree=record_tree_kill,
            )
        self.assertEqual(code, 130)
        self.assertEqual(proc.signals, [])
        self.assertEqual(events, ["wait", "kill_tree:5150", "kill", "wait"])

    def test_taskkill_timeout_still_falls_back_to_process_kill_and_wait(self) -> None:
        import bounded_run

        proc = _FakeTreeProcess([KeyboardInterrupt(), 1], pid=5150)
        with (
            mock.patch.object(ld_global, "CAN_FORWARD_SIGNALS", False),
            mock.patch.object(
                bounded_run,
                "kill_tree",
                side_effect=subprocess.TimeoutExpired(["taskkill"], 10.0),
            ),
        ):
            code = ld_global.run_graceful_child(
                ["py", "child.py"], timeout=60.0, popen=lambda argv: proc
            )
        self.assertEqual(code, 130)
        self.assertTrue(proc.killed)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
