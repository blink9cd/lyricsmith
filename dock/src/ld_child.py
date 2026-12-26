"""Graceful child-process runners for lyricsmith Dock actions.

Provides SIGINT forwarding, timeout enforcement, process-tree termination on Windows or
after the grace window, and live line-streaming capture for global actions that emit
structured ``dock-record:`` summaries.

Entry point assumptions: importable alone; ``run_graceful_child`` accepts injectable
process and tree-kill seams for deterministic unit testing.
"""

from __future__ import annotations

import signal
import subprocess
import sys
import threading
from collections import deque
from collections.abc import Callable, Sequence
from typing import Final, Protocol, TextIO

#: Graceful-stop window matching ``lyricsmith.dock.json``'s ``stop.grace_seconds``.
STOP_GRACE_S: Final = 360.0
#: Bounded post-kill reap timeout when a child ignores the graceful stop signal.
KILL_WAIT_S: Final = 30.0
#: Exit code returned when the child is stopped by ``SIGINT``.
EXIT_INTERRUPTED: Final = 130
#: Whether ``SIGINT`` can be forwarded via ``Popen.send_signal`` (POSIX).
CAN_FORWARD_SIGNALS = sys.platform != "win32"
#: Maximum stdout/stderr head lines retained in memory for record construction.
MAX_CAPTURED_LINES: Final = 5000
#: Maximum stdout/stderr tail lines retained past ``MAX_CAPTURED_LINES`` for summaries.
MAX_TAIL_LINES: Final = 200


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


def _signal_stop(process: _Process) -> None:
    """Forward ``SIGINT`` to *process*, ignoring an already-exited child."""
    try:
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
    process = popen(list(argv))
    try:
        return process.wait(timeout=timeout)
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
        return code if code not in (None, 0) else 1


def _pump_stream(
    pipe: TextIO | None,
    sink: TextIO,
    head: list[str],
    tail: deque[str],
) -> None:
    """Echo *pipe* lines to *sink* while keeping bounded *head* and *tail* buffers."""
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
            line = raw.rstrip("\r\n")
            if len(head) < MAX_CAPTURED_LINES:
                head.append(line)
            else:
                tail.append(line)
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
    stdout_head: list[str] = []
    stdout_tail: deque[str] = deque(maxlen=MAX_TAIL_LINES)
    stderr_head: list[str] = []
    stderr_tail: deque[str] = deque(maxlen=MAX_TAIL_LINES)

    t_out = threading.Thread(
        target=_pump_stream, args=(process.stdout, out, stdout_head, stdout_tail)
    )
    t_out.start()
    t_err = (
        threading.Thread(
            target=_pump_stream, args=(process.stderr, err, stderr_head, stderr_tail)
        )
        if capture_stderr
        else None
    )
    if t_err is not None:
        t_err.start()
    try:
        code = process.wait(timeout=timeout)
    except KeyboardInterrupt:
        settle_child(process, stop_grace_s, kill_wait_s)
        code = EXIT_INTERRUPTED
    except subprocess.TimeoutExpired:
        killed = settle_child(process, stop_grace_s, kill_wait_s)
        print(f"lyricsmith: timed out after {int(timeout)}s", file=err, flush=True)
        code = killed if killed not in (None, 0) else 1
    t_out.join(timeout=kill_wait_s)
    if t_err is not None:
        t_err.join(timeout=kill_wait_s)
    return code, [*stdout_head, *stdout_tail], [*stderr_head, *stderr_tail]
