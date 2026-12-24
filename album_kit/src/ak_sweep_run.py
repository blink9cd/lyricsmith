"""Generic album-tool sweep runner: made-run tallying, link rechecks, and visit loop.

`tally_made_run` identifies the single new run an album tool child created on an album
since a pre-run snapshot (`ak_run_folders.run_ids`), invokes the caller's tally reader,
and preserves Ctrl-C and unreadable-run semantics.

`linked_now` re-verifies before each visit that neither the album nor any parent below
the library became a symbolic link or Windows junction since the survey, and that the
resolved album still lies inside the resolved library.

`visit_all` drives the generic paced, stoppable sweep loop across pending albums:
enforcing ``--limit``, ``--pause-seconds``, ``--stop-after`` consecutive stop-signal
streaks, pre-visit pass-over hooks, `linked_now` drops, `ChangedUnion` child-list
attachment and Ctrl-C-safe absorption, pre-start `OSError` isolation, and idempotent
ledger recording. Each album's printed ``[i/N] <album>`` line gains `ak_progress`'s
elapsed and time-left suffix. Nothing here prints: every notice goes to the caller's
*progress*.
"""

from __future__ import annotations

import dataclasses
import functools
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Generic, TypeVar

from ak_changed import ChangedUnion, made_something
from ak_errors import ReadBackError
from ak_exit import EXIT_CANNOT_RUN, EXIT_OK
from ak_layout import ToolLayout
from ak_progress import SweepTimer
from ak_run_folders import is_link_or_junction, run_ids
from ak_summary import spell_unsafe
from ak_sweep_base import finished_despite_ctrl_c
from ak_sweep_child import ChildEnv, ChildResult, ChildRunner, new_run_ids

_T = TypeVar("_T")
_V = TypeVar("_V")

#: Default errors treated as ledger read/write failures during `visit_all`.
LEDGER_ERRORS: tuple[type[Exception], ...] = (OSError, ReadBackError)


class StopReason(StrEnum):
    """Why a sweep loop stopped."""

    FINISHED = "finished"
    LIMIT = "limit"
    REFUSALS = "refusals"
    INTERRUPTED = "interrupted"
    LEDGER = "ledger"


class InterruptedBeforeStartError(Exception):
    """Ctrl-C reached the sweep while setting up an album visit, before the child ran.

    Nothing of the album ran, so the sweep stops before it with no visit record.
    """


@dataclass(frozen=True)
class VisitPlan:
    """How an album's child process runs: its argv, time bound, and environment."""

    argv: Sequence[str]
    timeout_s: float
    env: ChildEnv = None


@dataclass(frozen=True)
class MadeRun(Generic[_T]):
    """The run a child made, as far as it was read.

    *run_id* is None when no run was found or when the run could not be read; *tally* is
    None until the run was read and tallied. *no_run* is True only when the run folder
    was listed and no new run appeared.
    """

    run_id: str | None
    tally: _T | None
    result: ChildResult
    no_run: bool = False


@dataclass(frozen=True)
class SweepLoopResult(Generic[_V]):
    """The albums visited, those dropped as linked, those remaining, and why it stopped."""

    visited: tuple[_V, ...]
    dropped: tuple[str, ...]
    remaining: int
    stop: StopReason


def _made_run_id(
    album: Path,
    before: frozenset[str],
    name: str,
    layout: ToolLayout,
    progress: Callable[[str], None],
) -> tuple[str | None, bool]:
    """Return ``(run_id, no_run)`` for the single new run on *album* since *before*.

    Multiple new runs indicate concurrent activity: none is read and *progress* reports
    the count. *no_run* is True only when no new run appeared at all.
    """
    new = new_run_ids(album, before, layout)
    if len(new) > 1:
        progress(
            spell_unsafe(
                f"{name}: {len(new)} new runs appeared while the album tool ran on it; "
                "none is read, so the album has no record"
            )
        )
    if len(new) != 1:
        return None, not new
    (run_id,) = new
    return run_id, False


def tally_made_run(
    album: Path,
    name: str,
    before: frozenset[str],
    result: ChildResult,
    *,
    layout: ToolLayout,
    read_tally: Callable[[Path, str], _T | None],
    progress: Callable[[str], None],
) -> MadeRun[_T]:
    """Find and tally the single run created on *album* since *before*.

    Skips reading when the child was left unreaped (``exit_code is None``) or exited
    `EXIT_CANNOT_RUN`. An `OSError` while listing runs is reported through *progress*
    and yields no record. Ctrl-C during reading drops the tally, marks *result*
    interrupted, and keeps *run_id* if it was already known.
    """
    if result.exit_code in (None, EXIT_CANNOT_RUN):
        return MadeRun(None, None, result)
    run_id: str | None = None
    try:
        try:
            run_id, no_run = _made_run_id(album, before, name, layout, progress)
        except OSError as error:
            progress(
                spell_unsafe(
                    f"{name}: the run folder cannot be listed after the album tool ran: "
                    f"{error}"
                )
            )
            return MadeRun(None, None, result)
        if run_id is None:
            return MadeRun(None, None, result, no_run=no_run)
        tally = read_tally(album, run_id)
        if tally is None:
            return MadeRun(None, None, result)
    except KeyboardInterrupt:
        return MadeRun(run_id, None, dataclasses.replace(result, interrupted=True))
    return MadeRun(run_id, tally, result)


def linked_now(album: Path, library: Path) -> bool:
    """Return True when *album* or any parent up to *library* is a link or escapes *library*.

    Checks every path segment below *library* (or its resolved root) with
    `is_link_or_junction` and verifies via `os.path.realpath` that the resolved
    *album* still lies inside the resolved *library* without raising on symlink loops.
    """
    root = Path(os.path.realpath(library))
    if album.is_relative_to(library):
        current = library
        parts = album.relative_to(library).parts
    elif album.is_relative_to(root):
        current = root
        parts = album.relative_to(root).parts
    else:
        return True
    for part in parts:
        current = current / part
        if is_link_or_junction(current):
            return True
    real_album = Path(os.path.realpath(album))
    return not real_album.is_relative_to(root) or is_link_or_junction(real_album)


def _relinked_notice(name: str) -> str:
    """Notice for album *name* found linked or outside the library just before its visit."""
    return spell_unsafe(
        f"skipped album {name}: since the survey, "
        "its artist or album folder became a link, or it moved outside the library; "
        "not run"
    )


def _made_nothing(
    album: Path,
    before: frozenset[str],
    result: ChildResult,
    layout: ToolLayout,
) -> bool:
    """Return True when *album*'s child exited 0 and created no new run since *before*."""
    if result.exit_code != EXIT_OK:
        return False
    try:
        return not new_run_ids(album, before, layout)
    except OSError:
        return False


def _absorb(
    album: Path,
    unions: Sequence[ChangedUnion],
    *,
    started: bool,
    made_nothing: Callable[[], bool] = made_something,
) -> bool:
    """Absorb each pending child list for *album*; return True if Ctrl-C arrived meanwhile."""
    late = False
    for union in unions:
        _, cut = finished_despite_ctrl_c(
            functools.partial(
                union.absorb, album, started=started, made_nothing=made_nothing
            )
        )
        late = late or cut
    return late


def _run_album_visit(
    album: Path,
    name: str,
    *,
    layout: ToolLayout,
    run_child: ChildRunner,
    progress: Callable[[str], None],
    unions: Sequence[ChangedUnion],
    plan_visit: Callable[[Path, str, tuple[Path, ...]], VisitPlan],
    read_tally: Callable[[Path, str], _T | None],
    build_visit: Callable[[Path, str, MadeRun[_T]], _V],
    build_error_visit: Callable[[Path, str, OSError], _V],
) -> tuple[_V, bool]:
    """Run one album visit and return ``(visit, interrupted)``.

    Raises `InterruptedBeforeStartError` if Ctrl-C arrives before the child starts,
    absorbing any handed-out child lists as not started. Converts pre-start `OSError`
    into an error visit via *build_error_visit*.
    """
    try:
        try:
            before = run_ids(album, layout)
            child_lists = tuple(union.child_list(album, name) for union in unions)
            plan = plan_visit(album, name, child_lists)
        except (KeyboardInterrupt, InterruptedBeforeStartError):
            _absorb(album, unions, started=False)
            raise InterruptedBeforeStartError from None
        result = run_child(plan.argv, plan.timeout_s, env=plan.env)
    except OSError as error:
        progress(spell_unsafe(f"{name}: could not run: {error}"))
        late = _absorb(album, unions, started=False)
        visit, build_cut = finished_despite_ctrl_c(
            functools.partial(build_error_visit, album, name, error)
        )
        return visit, late or build_cut
    made_nothing = functools.partial(_made_nothing, album, before, result, layout)
    if _absorb(album, unions, started=True, made_nothing=made_nothing):
        result = dataclasses.replace(result, interrupted=True)
    if result.exit_code is None:
        progress(
            spell_unsafe(
                f"the album tool on {name} (pid {result.pid}) did not stop even when "
                "killed and may still be running"
            )
        )
    made = tally_made_run(
        album,
        name,
        before,
        result,
        layout=layout,
        read_tally=read_tally,
        progress=progress,
    )
    visit, build_cut = finished_despite_ctrl_c(
        functools.partial(build_visit, album, name, made)
    )
    return visit, made.result.interrupted or build_cut


def _loop_result(
    visited: Sequence[_V],
    dropped: Sequence[str],
    pending: Sequence[Path],
    passed_over: int,
    stop: StopReason,
) -> SweepLoopResult[_V]:
    """Construct a `SweepLoopResult` with the remaining album count."""
    return SweepLoopResult(
        visited=tuple(visited),
        dropped=tuple(dropped),
        remaining=len(pending) - len(visited) - len(dropped) - passed_over,
        stop=stop,
    )


def visit_all(
    library: Path,
    pending: Sequence[Path],
    *,
    layout: ToolLayout,
    run_child: ChildRunner,
    sleep: Callable[[float], None],
    progress: Callable[[str], None],
    plan_visit: Callable[[Path, str, tuple[Path, ...]], VisitPlan],
    read_tally: Callable[[Path, str], _T | None],
    build_visit: Callable[[Path, str, MadeRun[_T]], _V],
    build_error_visit: Callable[[Path, str, OSError], _V],
    limit: int | None = None,
    pause_s: float = 0.0,
    stop_after: int | None = None,
    unions: Sequence[ChangedUnion] = (),
    record_visit: Callable[[_V], None] | None = None,
    is_interrupted: Callable[[_V], bool] | None = None,
    next_streak: Callable[[int, _V], int] | None = None,
    should_pass_over: Callable[[Path, str, str], bool] | None = None,
    on_visit_recorded: Callable[[Sequence[_V]], None] | None = None,
    on_ledger_error: Callable[[Exception], None] | None = None,
    ledger_errors: tuple[type[Exception], ...] = LEDGER_ERRORS,
    clock: Callable[[], float] = time.monotonic,
) -> SweepLoopResult[_V]:
    """Visit *pending* albums in order until exhausted or a stop condition fires.

    Only visited albums consume *limit* slots and owe a *pause_s* delay before the next
    visited album; dropped (`linked_now`) and passed-over (*should_pass_over*) albums
    take neither. Ctrl-C before a child starts stops cleanly without recording that
    album; Ctrl-C during absorb, visit construction, or *record_visit* finishes the
    current album first and then stops with `StopReason.INTERRUPTED`.

    The printed progress line is the album's label plus a `SweepTimer` suffix timed by
    *clock*; *should_pass_over* gets the bare label.
    """
    timer = SweepTimer(clock)
    visited: list[_V] = []
    dropped: list[str] = []
    passed_over = 0
    streak = 0
    pause_owed = False
    for index, album in enumerate(pending):
        if limit is not None and len(visited) >= limit:
            return _loop_result(
                visited, dropped, pending, passed_over, StopReason.LIMIT
            )
        name = album.relative_to(library).as_posix()
        label = f"[{index + 1}/{len(pending)}] {name}"
        try:
            if should_pass_over is not None and should_pass_over(album, name, label):
                passed_over += 1
                continue
            try:
                linked = linked_now(album, library)
            except OSError as error:
                progress(
                    spell_unsafe(
                        f"skipped album {name}: could not check link status: {error}"
                    )
                )
                dropped.append(name)
                continue
            if linked:
                progress(_relinked_notice(name))
                dropped.append(name)
                continue
            if pause_owed:
                sleep(pause_s)
                pause_owed = False
            left = len(pending) - index
            if limit is not None:
                left = min(left, limit - len(visited))
            progress(spell_unsafe(label) + timer.suffix(left))
        except KeyboardInterrupt:
            return _loop_result(
                visited, dropped, pending, passed_over, StopReason.INTERRUPTED
            )
        try:
            visit, interrupted = _run_album_visit(
                album,
                name,
                layout=layout,
                run_child=run_child,
                progress=progress,
                unions=unions,
                plan_visit=plan_visit,
                read_tally=read_tally,
                build_visit=build_visit,
                build_error_visit=build_error_visit,
            )
        except InterruptedBeforeStartError:
            return _loop_result(
                visited, dropped, pending, passed_over, StopReason.INTERRUPTED
            )
        visited.append(visit)
        timer.count_visit()
        pause_owed = True
        late = False
        if record_visit is not None:
            try:
                _, late = finished_despite_ctrl_c(
                    functools.partial(record_visit, visit)
                )
            except ledger_errors as error:
                if on_ledger_error is not None:
                    on_ledger_error(error)
                else:
                    progress(
                        spell_unsafe(f"the ledger cannot be read or written: {error}")
                    )
                return _loop_result(
                    visited, dropped, pending, passed_over, StopReason.LEDGER
                )
        if on_visit_recorded is not None:
            on_visit_recorded(visited)
        if (
            late
            or interrupted
            or (is_interrupted is not None and is_interrupted(visit))
        ):
            return _loop_result(
                visited, dropped, pending, passed_over, StopReason.INTERRUPTED
            )
        if stop_after is not None and next_streak is not None:
            streak = next_streak(streak, visit)
            if streak >= stop_after:
                return _loop_result(
                    visited, dropped, pending, passed_over, StopReason.REFUSALS
                )
    return _loop_result(visited, dropped, pending, passed_over, StopReason.FINISHED)
