"""Tests for ak_sweep_base and ak_sweep_child sweep primitives.

Covers Ctrl-C retry loops, exclusive sweep locks, argparse types, bounded child-process
execution (unit tests for all signal/timeout/interrupt branches plus live subprocess
smoke tests), and new run-folder detection.
"""

from __future__ import annotations

import argparse
import os
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_exit  # noqa: E402 - import follows the sys.path bootstrap above
import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above
import ak_run_folders  # noqa: E402 - import follows the sys.path bootstrap above
import ak_sweep_base  # noqa: E402 - import follows the sys.path bootstrap above
import ak_sweep_child  # noqa: E402 - import follows the sys.path bootstrap above

#: A sample ToolLayout for run-folder detection tests.
_LAYOUT = ak_layout.ToolLayout(
    tool_name="sampletool",
    run_folder_name=".sampletool",
    is_track_name=lambda name: name.lower().endswith(".mp3"),
)


class _FakeProcess:
    """Controllable stand-in for ``subprocess.Popen`` used by `run_child` unit tests."""

    def __init__(self, outcomes: list[int | BaseException], *, pid: int = 4242) -> None:
        self.pid = pid
        self._outcomes = list(outcomes)
        self.wait_timeouts: list[float | None] = []
        self.signals: list[int] = []
        self.killed = False

    def wait(self, timeout: float | None = None) -> int:
        self.wait_timeouts.append(timeout)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def send_signal(self, sig: int) -> None:
        self.signals.append(sig)

    def kill(self) -> None:
        self.killed = True


class TestFinishedDespiteCtrlC(unittest.TestCase):
    """Behavior of `ak_sweep_base.finished_despite_ctrl_c`."""

    def test_completes_without_interrupt(self) -> None:
        calls = 0

        def action() -> str:
            nonlocal calls
            calls += 1
            return "done"

        result, interrupted = ak_sweep_base.finished_despite_ctrl_c(action)
        self.assertEqual(result, "done")
        self.assertFalse(interrupted)
        self.assertEqual(calls, 1)

    def test_retries_after_keyboard_interrupts(self) -> None:
        calls = 0

        def action() -> int:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise KeyboardInterrupt
            return 99

        result, interrupted = ak_sweep_base.finished_despite_ctrl_c(action)
        self.assertEqual(result, 99)
        self.assertTrue(interrupted)
        self.assertEqual(calls, 3)

    def test_other_exceptions_propagate(self) -> None:
        def action() -> None:
            raise RuntimeError("boom")

        with self.assertRaisesRegex(RuntimeError, "boom"):
            ak_sweep_base.finished_despite_ctrl_c(action)


class TestSweepLock(unittest.TestCase):
    """Behavior of `ak_sweep_base.lock_path`, `held`, and `run_lock` path setup."""

    def test_lock_path_replaces_suffix(self) -> None:
        ledger = Path("/tmp/state/sampletool/sweep/ledger-0123456789abcdef.jsonl")
        self.assertEqual(
            ak_sweep_base.lock_path(ledger),
            Path("/tmp/state/sampletool/sweep/ledger-0123456789abcdef.lock"),
        )

    def test_held_creates_private_lock_and_releases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "sub" / "ledger-abc.lock"
            with mock.patch.object(
                ak_sweep_base.run_lock,
                "acquire",
                wraps=ak_sweep_base.run_lock.acquire,
            ) as spy:
                with ak_sweep_base.held(lock):
                    self.assertTrue(lock.is_file())
                    if os.name == "posix":
                        self.assertEqual(
                            stat.S_IMODE(lock.parent.stat().st_mode), 0o700
                        )
                        self.assertEqual(stat.S_IMODE(lock.stat().st_mode) & 0o077, 0)
            if os.name == "posix":
                spy.assert_called_once_with(lock, private=True)
            # Released on exit, so a second acquisition succeeds immediately.
            with ak_sweep_base.held(lock):
                pass

    def test_held_refuses_second_holder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "ledger-abc.lock"
            with ak_sweep_base.held(lock):
                with self.assertRaisesRegex(
                    ak_sweep_base.SweepLockError, "another sweep is running"
                ):
                    with ak_sweep_base.held(lock):
                        pass  # pragma: no cover - unreachable when refused

    def test_held_releases_when_body_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "ledger-abc.lock"
            with self.assertRaises(ValueError):
                with ak_sweep_base.held(lock):
                    raise ValueError("inside")
            with ak_sweep_base.held(lock):
                pass

    def test_held_wraps_folder_creation_oserror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "not-a-dir"
            blocker.write_bytes(b"x")
            lock = blocker / "ledger.lock"
            with self.assertRaisesRegex(
                ak_sweep_base.SweepLockError, "the lock cannot be made"
            ):
                with ak_sweep_base.held(lock):
                    pass  # pragma: no cover - unreachable when refused

    def test_held_wraps_acquire_oserror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "ledger.lock"
            with mock.patch.object(
                ak_sweep_base.run_lock,
                "acquire",
                side_effect=OSError("no locks on filesystem"),
            ):
                with self.assertRaisesRegex(
                    ak_sweep_base.SweepLockError, "the lock cannot be taken"
                ):
                    with ak_sweep_base.held(lock):
                        pass  # pragma: no cover - unreachable when refused

    def test_add_path_avoids_duplicates_and_skips_missing(self) -> None:
        missing = "/nonexistent/album_kit_test_sentinel_path"
        before = list(sys.path)
        with tempfile.TemporaryDirectory() as tmp:
            try:
                ak_sweep_base._add_path(missing)
                self.assertEqual(sys.path.count(missing), 0)
                ak_sweep_base._add_path(tmp)
                ak_sweep_base._add_path(tmp)
                self.assertEqual(sys.path.count(tmp), 1)
            finally:
                sys.path[:] = before


class TestArgparseTypes(unittest.TestCase):
    """Behavior of `positive_int`, `seconds`, and `absolute_path`."""

    def test_positive_int_valid_and_invalid(self) -> None:
        self.assertEqual(ak_sweep_base.positive_int("1"), 1)
        self.assertEqual(ak_sweep_base.positive_int("42"), 42)
        for bad in ("0", "-1", "abc", "1.5", ""):
            with self.assertRaises(argparse.ArgumentTypeError):
                ak_sweep_base.positive_int(bad)

    def test_seconds_valid_and_invalid(self) -> None:
        self.assertEqual(ak_sweep_base.seconds("0"), 0.0)
        self.assertEqual(ak_sweep_base.seconds("2.5"), 2.5)
        for bad in ("-0.1", "nan", "inf", "-inf", "abc"):
            with self.assertRaises(argparse.ArgumentTypeError):
                ak_sweep_base.seconds(bad)

    def test_absolute_path_expands_and_preserves_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "real"
            target.mkdir()
            link = Path(tmp) / "link"
            link.symlink_to(target)
            result = ak_sweep_base.absolute_path(str(link))
            self.assertTrue(result.is_absolute())
            self.assertEqual(result, link.absolute())

        home_sub = ak_sweep_base.absolute_path("~/music")
        self.assertTrue(home_sub.is_absolute())
        self.assertEqual(home_sub, Path.home() / "music")


class TestRunChildUnit(unittest.TestCase):
    """Unit tests covering every branch of `ak_sweep_child.run_child`."""

    def test_constants_and_protocol(self) -> None:
        self.assertEqual(ak_sweep_child.STOP_GRACE_S, 360.0)
        self.assertEqual(ak_sweep_child.KILL_WAIT_S, 30.0)
        self.assertEqual(ak_sweep_child.CAN_FORWARD_SIGNALS, sys.platform != "win32")
        runner: ak_sweep_child.ChildRunner = ak_sweep_child.run_child
        self.assertIs(runner, ak_sweep_child.run_child)

    def test_normal_exit_passes_argv_stdio_and_env(self) -> None:
        fake = _FakeProcess([0])
        captured: dict[str, object] = {}

        def fake_popen(*args: object, **kwargs: object) -> _FakeProcess:
            captured["args"] = args
            captured["kwargs"] = kwargs
            return fake

        env = {"CUSTOM": "1"}
        result = ak_sweep_child.run_child(
            ("python", "-c", "pass"), 15.0, popen=fake_popen, env=env
        )
        self.assertEqual(result, ak_sweep_child.ChildResult(0))
        self.assertEqual(captured["args"], (["python", "-c", "pass"],))
        self.assertEqual(
            captured["kwargs"],
            {"stdin": subprocess.DEVNULL, "stdout": 2, "env": env},
        )
        self.assertEqual(fake.wait_timeouts, [15.0])

    def test_timeout_forwards_sigint_and_reaps_in_grace(self) -> None:
        fake = _FakeProcess([subprocess.TimeoutExpired("cmd", 5.0), 130])
        with mock.patch.object(ak_sweep_child, "CAN_FORWARD_SIGNALS", True):
            result = ak_sweep_child.run_child(
                ["cmd"],
                5.0,
                popen=lambda *a, **k: fake,
                stop_grace_s=10.0,
                kill_wait_s=2.0,
            )
        self.assertEqual(
            result, ak_sweep_child.ChildResult(130, timed_out=True, interrupted=False)
        )
        self.assertEqual(fake.signals, [signal.SIGINT])
        self.assertFalse(fake.killed)
        self.assertEqual(fake.wait_timeouts, [5.0, 10.0])

    def test_timeout_kills_after_grace_expires(self) -> None:
        fake = _FakeProcess(
            [
                subprocess.TimeoutExpired("cmd", 5.0),
                subprocess.TimeoutExpired("cmd", 10.0),
                -9,
            ]
        )
        with mock.patch.object(ak_sweep_child, "CAN_FORWARD_SIGNALS", True):
            result = ak_sweep_child.run_child(
                ["cmd"],
                5.0,
                popen=lambda *a, **k: fake,
                stop_grace_s=10.0,
                kill_wait_s=2.0,
            )
        self.assertEqual(result, ak_sweep_child.ChildResult(-9, timed_out=True))
        self.assertTrue(fake.killed)
        self.assertEqual(fake.wait_timeouts, [5.0, 10.0, 2.0])

    def test_timeout_ctrl_c_during_grace_kills_immediately(self) -> None:
        fake = _FakeProcess(
            [subprocess.TimeoutExpired("cmd", 5.0), KeyboardInterrupt(), -9]
        )
        with mock.patch.object(ak_sweep_child, "CAN_FORWARD_SIGNALS", True):
            result = ak_sweep_child.run_child(
                ["cmd"],
                5.0,
                popen=lambda *a, **k: fake,
                stop_grace_s=10.0,
                kill_wait_s=2.0,
            )
        self.assertEqual(
            result, ak_sweep_child.ChildResult(-9, timed_out=True, interrupted=True)
        )
        self.assertTrue(fake.killed)

    def test_timeout_unreaped_after_kill_timeout_reports_pid(self) -> None:
        fake = _FakeProcess(
            [
                subprocess.TimeoutExpired("cmd", 5.0),
                subprocess.TimeoutExpired("cmd", 10.0),
                subprocess.TimeoutExpired("cmd", 2.0),
            ],
            pid=7777,
        )
        with mock.patch.object(ak_sweep_child, "CAN_FORWARD_SIGNALS", True):
            result = ak_sweep_child.run_child(
                ["cmd"],
                5.0,
                popen=lambda *a, **k: fake,
                stop_grace_s=10.0,
                kill_wait_s=2.0,
            )
        self.assertEqual(
            result,
            ak_sweep_child.ChildResult(
                None, timed_out=True, interrupted=False, pid=7777
            ),
        )

    def test_timeout_ctrl_c_during_kill_wait_reports_pid_and_interrupted(self) -> None:
        fake = _FakeProcess(
            [
                subprocess.TimeoutExpired("cmd", 5.0),
                subprocess.TimeoutExpired("cmd", 10.0),
                KeyboardInterrupt(),
            ],
            pid=8888,
        )
        with mock.patch.object(ak_sweep_child, "CAN_FORWARD_SIGNALS", True):
            result = ak_sweep_child.run_child(
                ["cmd"],
                5.0,
                popen=lambda *a, **k: fake,
                stop_grace_s=10.0,
                kill_wait_s=2.0,
            )
        self.assertEqual(
            result,
            ak_sweep_child.ChildResult(
                None, timed_out=True, interrupted=True, pid=8888
            ),
        )

    def test_timeout_without_signal_forwarding_sends_sigterm_and_maps_exit(
        self,
    ) -> None:
        fake = _FakeProcess([subprocess.TimeoutExpired("cmd", 5.0), 1])
        with mock.patch.object(ak_sweep_child, "CAN_FORWARD_SIGNALS", False):
            result = ak_sweep_child.run_child(
                ["cmd"],
                5.0,
                popen=lambda *a, **k: fake,
                stop_grace_s=10.0,
                kill_wait_s=2.0,
            )
        self.assertEqual(fake.signals, [signal.SIGTERM])
        self.assertEqual(
            result,
            ak_sweep_child.ChildResult(
                ak_exit.EXIT_INTERRUPTED, timed_out=True, interrupted=False
            ),
        )

    def test_timeout_without_signal_forwarding_unreaped_keeps_none(self) -> None:
        fake = _FakeProcess(
            [
                subprocess.TimeoutExpired("cmd", 5.0),
                subprocess.TimeoutExpired("cmd", 10.0),
                subprocess.TimeoutExpired("cmd", 2.0),
            ],
            pid=9999,
        )
        with mock.patch.object(ak_sweep_child, "CAN_FORWARD_SIGNALS", False):
            result = ak_sweep_child.run_child(
                ["cmd"],
                5.0,
                popen=lambda *a, **k: fake,
                stop_grace_s=10.0,
                kill_wait_s=2.0,
            )
        self.assertEqual(fake.signals, [signal.SIGTERM])
        self.assertEqual(
            result,
            ak_sweep_child.ChildResult(
                None, timed_out=True, interrupted=False, pid=9999
            ),
        )

    def test_ctrl_c_during_initial_wait_gives_grace_without_sending_signal(
        self,
    ) -> None:
        fake = _FakeProcess([KeyboardInterrupt(), 130])
        result = ak_sweep_child.run_child(
            ["cmd"], 5.0, popen=lambda *a, **k: fake, stop_grace_s=10.0, kill_wait_s=2.0
        )
        self.assertEqual(fake.signals, [])
        self.assertFalse(fake.killed)
        self.assertEqual(
            result, ak_sweep_child.ChildResult(130, timed_out=False, interrupted=True)
        )


class TestRunChildLiveSmoke(unittest.TestCase):
    """Live subprocess smoke tests for `ak_sweep_child.run_child`."""

    def test_live_success_and_custom_env(self) -> None:
        env = dict(os.environ, AK_TEST_CODE="7")
        result = ak_sweep_child.run_child(
            [
                sys.executable,
                "-c",
                "import os, sys; sys.exit(int(os.environ['AK_TEST_CODE']))",
            ],
            10.0,
            env=env,
        )
        self.assertEqual(
            result, ak_sweep_child.ChildResult(7, timed_out=False, interrupted=False)
        )

    def test_live_timeout_stops_child(self) -> None:
        script = (
            "import signal, sys, time; "
            "signal.signal(signal.SIGINT, lambda *_: sys.exit(130)); "
            "time.sleep(30)"
        )
        result = ak_sweep_child.run_child(
            [sys.executable, "-c", script],
            0.15,
            stop_grace_s=2.0,
            kill_wait_s=2.0,
        )
        self.assertTrue(result.timed_out)
        self.assertFalse(result.interrupted)
        self.assertEqual(result.exit_code, ak_exit.EXIT_INTERRUPTED)
        self.assertIsNone(result.pid)


class TestNewRunIds(unittest.TestCase):
    """Behavior of `ak_sweep_child.new_run_ids`."""

    def test_returns_only_runs_added_after_before(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            album = Path(tmp) / "album"
            runs_dir = album / _LAYOUT.run_folder_name
            first = runs_dir / "20260101T000000Z"
            second = runs_dir / "20260101T000001Z"
            incomplete = runs_dir / "20260101T000002Z"
            for folder in (first, second, incomplete):
                folder.mkdir(parents=True)
            (first / ak_run_folders.MANIFEST_NAME).write_bytes(b"{}")
            before = ak_run_folders.run_ids(album, _LAYOUT)
            self.assertEqual(before, frozenset({"20260101T000000Z"}))

            (second / ak_run_folders.MANIFEST_NAME).write_bytes(b"{}")
            self.assertEqual(
                ak_sweep_child.new_run_ids(album, before, _LAYOUT),
                frozenset({"20260101T000001Z"}),
            )


if __name__ == "__main__":  # pragma: no cover - direct unittest invocation
    unittest.main()
