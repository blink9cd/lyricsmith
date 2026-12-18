"""Bounded child-process runner and new run-folder detection for album-tool sweeps.

`run_child` runs an album tool in the same process group and terminal (so progress streams
directly to stderr while the sweep's report owns stdout, and Ctrl-C reaches the child
directly), with a bounded wait, graceful stop grace period, kill fallback, and bounded
post-kill wait. A child that still cannot be reaped after being killed is returned with
``exit_code=None`` and its ``pid`` rather than raising, so the sweep can still record the
album visit.

`new_run_ids` compares the album's run ids (`ak_run_folders.run_ids`) before and after the
child ran so the caller can identify the run created without relying on clock predictions.
Nothing here prints.
"""

from __future__ import annotations

import signal
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ak_exit import EXIT_INTERRUPTED
from ak_layout import ToolLayout
from ak_run_folders import run_ids

#: How long a child sent Ctrl-C's signal may take to stop before being killed.
STOP_GRACE_S = 6 * 60.0
#: How long to wait for a killed child to be reaped.
KILL_WAIT_S = 30.0
#: Whether the bound's stop can be sent as Ctrl-C's own signal (POSIX). On Windows,
#: ``Popen.send_signal`` cannot send SIGINT, so SIGTERM is sent instead. Read at call
#: time so tests can flip it.
CAN_FORWARD_SIGNALS = sys.platform != "win32"
#: Where the child's stdout goes: this process's own stderr, by descriptor, so the
#: sweep's report alone reaches stdout.
_STDERR_FD = 2


@dataclass(frozen=True)
class ChildResult:
    """How the child ended: its exit code, and whether the bound or Ctrl-C ended it.

    *interrupted* is True when Ctrl-C reached the sweep while waiting for the child.
    *exit_code* is None, and *pid* names the child, when it was never reaped: it would
    not stop even when killed, and may still be running.
    """

    exit_code: int | None
    timed_out: bool = False
    interrupted: bool = False
    pid: int | None = None


@dataclass(frozen=True)
class _Settled:
    """How a child sent toward its end ended: its exit code, None if never reaped."""

    exit_code: int | None
    interrupted: bool


#: A child's environment: None for this process's own.
ChildEnv = Mapping[str, str] | None


class ChildRunner(Protocol):
    """Protocol for running an album tool child: `run_child` or a test stand-in."""

    def __call__(
        self,
        argv: Sequence[str],
        timeout_s: float,
        /,
        *,
        env: ChildEnv = None,
    ) -> ChildResult:
        """Run *argv* on *env*, bounded by *timeout_s*; return how it ended."""


class _Process(Protocol):
    """The subset of ``subprocess.Popen`` that `run_child` uses."""

    pid: int

    def wait(self, timeout: float | None = None) -> int:
        """Wait at most *timeout* seconds for the process; return its exit code."""

    def send_signal(self, sig: int) -> None:
        """Send *sig* to the process."""

    def kill(self) -> None:
        """Kill the process."""


#: How a process is started: argv, then ``subprocess.Popen`` keyword arguments.
Spawn = Callable[..., _Process]


def _settle(process: _Process, grace_s: float, kill_wait_s: float) -> _Settled:
    """Wait *grace_s* for *process* to stop by itself, else kill it and wait again.

    A Ctrl-C during the grace kills the child at once: it already had Ctrl-C's signal.
    A child not gone *kill_wait_s* after the kill, or a Ctrl-C during that last wait,
    leaves it unreaped with ``exit_code=None``.
    """
    interrupted = False
    try:
        return _Settled(process.wait(timeout=grace_s), interrupted)
    except subprocess.TimeoutExpired:
        pass
    except KeyboardInterrupt:
        interrupted = True
    process.kill()
    try:
        return _Settled(process.wait(timeout=kill_wait_s), interrupted)
    except subprocess.TimeoutExpired:
        return _Settled(None, interrupted)
    except KeyboardInterrupt:
        return _Settled(None, True)


def _ended(
    process: _Process, settled: _Settled, *, timed_out: bool, interrupted: bool
) -> ChildResult:
    """Build a `ChildResult` for a child settled after a timeout or Ctrl-C."""
    return ChildResult(
        settled.exit_code,
        timed_out=timed_out,
        interrupted=interrupted or settled.interrupted,
        pid=process.pid if settled.exit_code is None else None,
    )


def _stop(process: _Process) -> bool:
    """Stop *process* past its bound as Ctrl-C would; return True if terminated instead.

    Sends SIGINT where supported (`CAN_FORWARD_SIGNALS`), else SIGTERM (Windows
    ``TerminateProcess``), through ``send_signal`` on both paths.
    """
    if CAN_FORWARD_SIGNALS:
        process.send_signal(signal.SIGINT)
        return False
    process.send_signal(signal.SIGTERM)
    return True


def _as_stopped(settled: _Settled) -> _Settled:
    """Map a terminated child's exit code to `EXIT_INTERRUPTED`, keeping unreaped None."""
    if settled.exit_code is None:
        return settled
    return _Settled(EXIT_INTERRUPTED, settled.interrupted)


def run_child(
    argv: Sequence[str],
    timeout_s: float,
    *,
    popen: Spawn = subprocess.Popen,
    stop_grace_s: float = STOP_GRACE_S,
    kill_wait_s: float = KILL_WAIT_S,
    env: ChildEnv = None,
) -> ChildResult:
    """Run *argv* to its end, bounded by *timeout_s*; return how it ended.

    The child runs with *env* (this process's own environment when None), closed stdin,
    and stdout redirected to this process's stderr so the sweep's report owns stdout.
    Past *timeout_s*, the child is sent SIGINT (or SIGTERM when `CAN_FORWARD_SIGNALS`
    is False) and given *stop_grace_s* to exit before being killed. Never raises for a
    child that will not stop: returns ``exit_code=None`` with its ``pid``.
    """
    process = popen(list(argv), stdin=subprocess.DEVNULL, stdout=_STDERR_FD, env=env)
    try:
        return ChildResult(process.wait(timeout=timeout_s))
    except subprocess.TimeoutExpired:
        terminated = _stop(process)
        settled = _settle(process, stop_grace_s, kill_wait_s)
        if terminated:
            settled = _as_stopped(settled)
        return _ended(process, settled, timed_out=True, interrupted=False)
    except KeyboardInterrupt:
        settled = _settle(process, stop_grace_s, kill_wait_s)
        return _ended(process, settled, timed_out=False, interrupted=True)


def new_run_ids(
    album: Path, before: frozenset[str], layout: ToolLayout
) -> frozenset[str]:
    """Return the run ids of *album* under *layout* that were not in *before*."""
    return run_ids(album, layout) - before
