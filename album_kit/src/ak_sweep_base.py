"""Shared sweep base primitives: Ctrl-C retry, exclusive sweep lock, and argparse types.

`finished_despite_ctrl_c` repeats an idempotent step (such as appending a ledger line or
merging a changed-list) until it finishes even when Ctrl-C arrives mid-way, reporting
whether an interrupt occurred so the caller can stop cleanly afterward.

`lock_path` and `held` guard one sweep per library at a time using the OS-level
non-blocking lock from ``run_lock`` beside the ledger file. The lock file is
created with mode ``0o600`` inside a ``0o700`` state directory (`ak_state.make_state_folder`)
and is never unlinked.

`positive_int`, `seconds`, and `absolute_path` are argparse option-type converters for
sweep CLIs. Nothing here prints.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final, TypeVar

from ak_state import STATE_FILE_MODE, make_state_folder

#: Sibling shared lock utility resolved relative to this file so it works from any cwd.
_RUN_LOCK_DIR: Final = str(Path(__file__).resolve().parents[2] / "run_lock")


def _add_path(directory: str) -> None:
    """Append *directory* to ``sys.path`` when it exists and is not already present."""
    if Path(directory).is_dir() and directory not in sys.path:
        sys.path.append(directory)


_add_path(_RUN_LOCK_DIR)

import run_lock  # noqa: E402 - sibling utility added to sys.path above

_T = TypeVar("_T")

#: The lock file's suffix, in place of the ledger's own.
_LOCK_SUFFIX: Final = ".lock"
#: The lock file's mode when created: private to the running user.
_LOCK_MODE: Final = STATE_FILE_MODE


def finished_despite_ctrl_c(action: Callable[[], _T]) -> tuple[_T, bool]:
    """Run *action* to its end even when Ctrl-C cuts it short; return ``(value, interrupted)``.

    Each Ctrl-C starts *action* again, so it must be safe to repeat: making an entry,
    or an append that skips a record already written.
    """
    interrupted = False
    while True:
        try:
            return action(), interrupted
        except KeyboardInterrupt:
            interrupted = True


class SweepLockError(Exception):
    """The lock could not be taken: another sweep holds it, or it cannot be made."""


def lock_path(ledger: Path) -> Path:
    """Return the lock file beside the ledger at *ledger*."""
    return ledger.with_suffix(_LOCK_SUFFIX)


@contextmanager
def held(path: Path) -> Iterator[None]:
    """Hold the lock at *path* for the ``with`` body; raise `SweepLockError` if not.

    Never waits: a lock another sweep holds is refused at once. The lock file is made
    0o600 in a folder made 0o700, as the ledger's write makes it
    (`ak_state.make_state_folder`).
    """
    try:
        make_state_folder(path.parent)
    except OSError as error:
        raise SweepLockError(f"the lock cannot be made: {path}: {error}") from error
    try:
        if os.name == "posix":  # pragma: only-on posix
            lock = run_lock.acquire(path, private=True)
        else:  # pragma: only-on win32
            lock = run_lock.acquire(path, mode=_LOCK_MODE)
    # Any refusal other than another holder's (unopenable file, lockless filesystem)
    # is reported as a lock error so the sweep exits cleanly rather than with a traceback.
    except OSError as error:
        raise SweepLockError(f"the lock cannot be taken: {path}: {error}") from error
    if lock is None:
        raise SweepLockError(
            f"another sweep is running on this library; it holds {path}"
        )
    # Leaving the block releases the lock, however the body ends.
    with lock:
        yield


def positive_int(text: str) -> int:
    """Parse *text* as a whole number of at least 1, else raise `ArgumentTypeError`."""
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(
            f"must be a whole number of at least 1, not {text!r}"
        )
    return value


def seconds(text: str) -> float:
    """Parse *text* as a finite number of seconds (0 or more), else raise `ArgumentTypeError`."""
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(
            f"must be a number of seconds, 0 or more, not {text!r}"
        )
    return value


def absolute_path(text: str) -> Path:
    """Return *text* as an absolute path with leading ``~`` expanded, without resolving links.

    Made absolute once so each child and any printed resume command name the same
    folder regardless of later working-directory changes.
    """
    return Path(text).expanduser().absolute()
