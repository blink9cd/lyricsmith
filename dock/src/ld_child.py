"""Graceful child-process runners for lyricsmith Dock actions.

Provides SIGINT forwarding, timeout enforcement, process-tree termination on Windows or
after the grace window, and live line-streaming capture for global actions that emit
structured ``dock-record:`` summaries.

Entry point assumptions: importable alone; ``run_graceful_child`` accepts injectable
process and tree-kill seams for deterministic unit testing.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final, Protocol, TextIO

#: Graceful-stop window strictly below ``lyricsmith.dock.json``'s 360s ``stop.grace_seconds``.
STOP_GRACE_S: Final = 320.0
#: Bounded post-kill reap timeout when a child ignores the graceful stop signal.
KILL_WAIT_S: Final = 30.0
#: Graceful-stop window strictly below ``lyricsmith.dock.json``'s 60s ``stop.grace_seconds``.
SHORT_STOP_GRACE_S: Final = 45.0
#: Bounded post-kill reap timeout for 60s-grace actions.
SHORT_KILL_WAIT_S: Final = 10.0
#: Exit code returned when the child is stopped by ``SIGINT``.
EXIT_INTERRUPTED: Final = 130
#: Whether ``SIGINT`` can be forwarded via ``Popen.send_signal`` (POSIX).
CAN_FORWARD_SIGNALS = sys.platform != "win32"
#: Maximum stdout/stderr head lines retained in memory for record construction.
MAX_CAPTURED_LINES: Final = 5000
#: Maximum stdout/stderr tail lines retained past ``MAX_CAPTURED_LINES`` for summaries.
MAX_TAIL_LINES: Final = 200
#: Sentinel line inserted between head and tail when captured output exceeds the limit.
TRUNCATION_MARKER: Final = "... [output truncated] ..."


class _CaptureBuffer:
    """Thread-safe bounded head+tail line buffer with truncation tracking."""

    def __init__(
        self, max_head: int = MAX_CAPTURED_LINES, max_tail: int = MAX_TAIL_LINES
    ) -> None:
        self._lock = threading.Lock()
        self._max_head = max_head
        self._head: list[str] = []
        self._tail: deque[str] = deque(maxlen=max_tail)
        self._truncated = False

    def append(self, line: str) -> None:
        """Append *line* under the lock, recording truncation once tail evicts."""
        with self._lock:
            if len(self._head) < self._max_head:
                self._head.append(line)
            else:
                if len(self._tail) == self._tail.maxlen:
                    self._truncated = True
                self._tail.append(line)

    def snapshot(self) -> list[str]:
        """Return a thread-safe list of captured lines with truncation marker if set."""
        with self._lock:
            if self._truncated:
                return [*self._head, TRUNCATION_MARKER, *self._tail]
            return [*self._head, *self._tail]


@dataclass(frozen=True)
class ChildBudget:
    """Child timeout and stop-grace budgets strictly below the manifest limits."""

    timeout: float
    stop_grace_s: float
    kill_wait_s: float


#: Per-action child budgets derived from ``lyricsmith.dock.json`` limits.
ACTION_BUDGETS: Final[dict[str, ChildBudget]] = {
    "run": ChildBudget(3580.0, STOP_GRACE_S, KILL_WAIT_S),
    "undo": ChildBudget(580.0, STOP_GRACE_S, KILL_WAIT_S),
    "strip": ChildBudget(580.0, STOP_GRACE_S, KILL_WAIT_S),
    "accept": ChildBudget(580.0, STOP_GRACE_S, KILL_WAIT_S),
    "accept-preview": ChildBudget(580.0, SHORT_STOP_GRACE_S, SHORT_KILL_WAIT_S),
    "prune": ChildBudget(580.0, SHORT_STOP_GRACE_S, SHORT_KILL_WAIT_S),
    "check": ChildBudget(580.0, SHORT_STOP_GRACE_S, SHORT_KILL_WAIT_S),
    "compare": ChildBudget(1780.0, STOP_GRACE_S, KILL_WAIT_S),
    "sync": ChildBudget(7180.0, STOP_GRACE_S, KILL_WAIT_S),
    "words": ChildBudget(7180.0, STOP_GRACE_S, KILL_WAIT_S),
    "transcribe": ChildBudget(7180.0, STOP_GRACE_S, KILL_WAIT_S),
    "setup-models": ChildBudget(3580.0, SHORT_STOP_GRACE_S, SHORT_KILL_WAIT_S),
    "fetch-large-model": ChildBudget(14380.0, SHORT_STOP_GRACE_S, SHORT_KILL_WAIT_S),
    "sweep": ChildBudget(14380.0, STOP_GRACE_S, KILL_WAIT_S),
    "sweep-survey": ChildBudget(1780.0, SHORT_STOP_GRACE_S, SHORT_KILL_WAIT_S),
    "sweep-silence": ChildBudget(14380.0, STOP_GRACE_S, KILL_WAIT_S),
    "sweep-accept": ChildBudget(3580.0, STOP_GRACE_S, KILL_WAIT_S),
    "rescan": ChildBudget(14380.0, STOP_GRACE_S, KILL_WAIT_S),
}


def budget_for_action(action: str) -> ChildBudget:
    """Return the child timeout and stop-grace budget for manifest *action*."""
    return ACTION_BUDGETS[action]


def run_accept_with_refusals(
    argv: list[str],
    *,
    stream_runner: Callable[[list[str]], tuple[int, list[str]]],
    err_stream: TextIO | None = None,
) -> int:
    """Run ``accept`` and mirror stdout ``refused:`` lines to stderr on exit 2."""
    code, lines = stream_runner(argv)
    if code == 2:
        err = sys.stderr if err_stream is None else err_stream
        specific = [
            line
            for line in lines
            if line.startswith("refused: ") and line != "refused: nothing was removed"
        ]
        fallback = [line for line in lines if line.startswith("refused: ")]
        error_lines = [line for line in lines if line.startswith("ERROR: ")]
        for line in specific or fallback or error_lines:
            print(line, file=err, flush=True)
    return code


class _Process(Protocol):
    """The subset of ``subprocess.Popen`` that ``run_graceful_child`` uses."""

    @property
    def pid(self) -> int:
        """Operating-system process ID of the child."""

    def wait(self, timeout: float | None = None) -> int:
        """Wait at most *timeout* seconds for the process; return its exit code."""

    def send_signal(self, sig: int) -> None:
        """Send *sig* to the process."""

    def kill(self) -> None:
        """Kill the process."""


def _spawn_in_group(argv: list[str]) -> _Process:  # pragma: no cover - live spawn seam
    """Spawn *argv* in its own process group so tree-kill can reach every descendant."""
    if sys.platform == "win32":
        return subprocess.Popen(argv, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    return subprocess.Popen(argv, start_new_session=True)


def _kill_process_tree(pid: int) -> None:  # pragma: no cover - live kill seam
    """Kill *pid* and its descendants via ``bounded_run.kill_tree``, ignoring gone PIDs."""
    if pid < 2:
        return
    import bounded_run

    try:
        bounded_run.kill_tree(pid)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass


def _normalize_exit_code(code: int) -> int:
    """Convert a negative POSIX signal exit status into ``128 + signum``."""
    return 128 + (-code) if sys.platform != "win32" and code < 0 else code


def _signal_stop(process: _Process) -> None:
    """Forward ``SIGINT`` to *process*'s process group when available, else *process*."""
    try:
        if hasattr(os, "killpg") and process.pid > 1:  # pragma: only-on posix
            os.killpg(process.pid, signal.SIGINT)
        else:
            process.send_signal(signal.SIGINT)
    except OSError:
        pass


def _force_kill_child(
    process: _Process,
    kill_wait_s: float,
    *,
    kill_tree: Callable[[int], None] = _kill_process_tree,
) -> int | None:
    """Tree-kill *process* while its PID is still live, then ensure it is reaped."""
    kill_tree(process.pid)
    try:
        process.kill()
    except OSError:
        pass
    try:
        return process.wait(timeout=kill_wait_s)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        return None


def settle_child(
    process: _Process,
    grace_s: float,
    kill_wait_s: float,
    *,
    can_forward: bool | None = None,
    kill_tree: Callable[[int], None] = _kill_process_tree,
) -> int | None:
    """Stop *process* gracefully where supported, else tree-kill while its PID is live."""
    forward = CAN_FORWARD_SIGNALS if can_forward is None else can_forward
    if not forward:
        return _force_kill_child(process, kill_wait_s, kill_tree=kill_tree)
    _signal_stop(process)
    try:
        return process.wait(timeout=grace_s)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        pass
    return _force_kill_child(process, kill_wait_s, kill_tree=kill_tree)


def run_graceful_child(
    argv: Sequence[str],
    *,
    timeout: float,
    stop_grace_s: float = STOP_GRACE_S,
    kill_wait_s: float = KILL_WAIT_S,
    can_forward: bool | None = None,
    popen: Callable[[list[str]], _Process] = _spawn_in_group,
    kill_tree: Callable[[int], None] = _kill_process_tree,
    err_stream: TextIO | None = None,
) -> int:
    """Run *argv* inheriting stdout/stderr with graceful SIGINT forwarding and timeout."""
    try:
        process = popen(list(argv))
    except OSError as error:
        err = sys.stderr if err_stream is None else err_stream
        cmd = argv[0] if argv else "<empty>"
        print(
            f"lyricsmith: could not execute {cmd}: {type(error).__name__}",
            file=err,
            flush=True,
        )
        return 2
    try:
        return _normalize_exit_code(process.wait(timeout=timeout))
    except KeyboardInterrupt:
        settle_child(
            process,
            stop_grace_s,
            kill_wait_s,
            can_forward=can_forward,
            kill_tree=kill_tree,
        )
        return EXIT_INTERRUPTED
    except subprocess.TimeoutExpired:
        code = settle_child(
            process,
            stop_grace_s,
            kill_wait_s,
            can_forward=can_forward,
            kill_tree=kill_tree,
        )
        err = sys.stderr if err_stream is None else err_stream
        print(f"lyricsmith: timed out after {int(timeout)}s", file=err, flush=True)
        return _normalize_exit_code(code) if code not in (None, 0) else 1


def _pump_stream(
    pipe: TextIO | None,
    sink: TextIO,
    buf: _CaptureBuffer,
) -> None:
    """Echo *pipe* lines to *sink* while keeping bounded head and tail buffers."""
    if pipe is None:  # pragma: no cover - guarded by subprocess.PIPE
        return
    sink_open = True
    try:
        for raw in pipe:
            if sink_open:
                try:
                    sink.write(raw)
                    sink.flush()
                except (OSError, ValueError):
                    sink_open = False
            buf.append(raw.rstrip("\r\n"))
    finally:
        pipe.close()


def run_streaming_child(
    argv: Sequence[str],
    *,
    timeout: float,
    stop_grace_s: float = STOP_GRACE_S,
    kill_wait_s: float = KILL_WAIT_S,
    out_stream: TextIO | None = None,
    err_stream: TextIO | None = None,
    capture_stderr: bool = False,
) -> tuple[int, list[str], list[str]]:  # pragma: no cover - live pipe subprocess seam
    """Run *argv* echoing stdout live while capturing bounded stdout/stderr lines."""
    out = sys.stdout if out_stream is None else out_stream
    err = sys.stderr if err_stream is None else err_stream
    kwargs: dict[str, object] = {
        "stdout": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if capture_stderr:
        kwargs["stderr"] = subprocess.PIPE
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    process = subprocess.Popen(list(argv), **kwargs)  # type: ignore[call-overload]
    stdout_buf = _CaptureBuffer()
    stderr_buf = _CaptureBuffer()

    t_out = threading.Thread(
        target=_pump_stream,
        args=(process.stdout, out, stdout_buf),
        daemon=True,
    )
    t_out.start()
    t_err = (
        threading.Thread(
            target=_pump_stream,
            args=(process.stderr, err, stderr_buf),
            daemon=True,
        )
        if capture_stderr
        else None
    )
    if t_err is not None:
        t_err.start()
    try:
        code = _normalize_exit_code(process.wait(timeout=timeout))
    except KeyboardInterrupt:
        settle_child(process, stop_grace_s, kill_wait_s)
        code = EXIT_INTERRUPTED
    except subprocess.TimeoutExpired:
        killed = settle_child(process, stop_grace_s, kill_wait_s)
        print(f"lyricsmith: timed out after {int(timeout)}s", file=err, flush=True)
        code = _normalize_exit_code(killed) if killed not in (None, 0) else 1
    t_out.join(timeout=kill_wait_s)
    if t_err is not None:
        t_err.join(timeout=kill_wait_s)
    return code, stdout_buf.snapshot(), stderr_buf.snapshot()
