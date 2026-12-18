"""``--mode expand``: one track's machine-timed text replaced by its staged, expanded one.

``sweep --mode expand`` copies into a machine-timed text each line its transcript sings
again, has sync time the expanded text on a staged copy, and runs this mode with the
staged ``.lrc`` (``--lrc-from``) and the one library track (``--track``). In order:

1. **The staged file.** `lyrics_expand.read_staged` reads it as any sidecar is read: one
   that cannot be read is `ExpandUnreadableError`, a could-not-run (exit 2).
2. **The guard.** `lyrics_expand.judge_staged`, against the track's machine-timed text
   now: the track must hold one, and the staged file must be timed, labeled machine
   timed, and hold only the track's own lines with copies added. A track refused, or
   whose sidecars cannot be read, is `EXIT_REFUSED`, nothing written and no run made.
3. **The write.** One run (`lyrics_run.run_album`) of the one track with the expansion's
   step (`lyrics_expand_step.expand_step`), its frames under ``--lang``: the album lock,
   the backup, the manifest, a run id, the guard read again under the lock, the timed
   and untimed frames written afresh from the staged lyrics, the ``.lrc`` written as
   staged, its label kept, and the check; undo with ``--mode undo --run-id`` puts the
   frames and the ``.lrc`` back. A run whose track errored is `EXIT_ERROR`.

This is the one place the untimed frame takes a machine-timed text in place of the
provider's (for expanded tracks alone); the provider's stays in the run's
backup. Nothing asks a provider or touches the network. ``--changed-list`` is written
whatever the end once the guard is read, empty when nothing was written; a could-not-run
writes none. Every notice goes to *notice*; only the summary of a write goes to stdout.
"""

from __future__ import annotations

import argparse
import sys
from functools import partial
from pathlib import Path
from typing import Final

from mutagen import MutagenError

import lyrics_album
import lyrics_changed
import lyrics_exit
import lyrics_run
import lyrics_summary
from lyrics_exit import (
    EXIT_INTERRUPTED,
    EXIT_OK,
    EXIT_PASTE_ERROR,
    EXIT_PASTE_REFUSED,
    EXIT_TRACK_ERRORS,
)
from lyrics_expand import (
    NOT_MACHINE_TIMED as NOT_MACHINE_TIMED,
)
from lyrics_expand import (
    NOT_ONLY_COPIES as NOT_ONLY_COPIES,
)
from lyrics_expand import (
    STAGED_NOT_LABELED as STAGED_NOT_LABELED,
)
from lyrics_expand import (
    STAGED_NOT_TIMED as STAGED_NOT_TIMED,
)
from lyrics_expand import (
    StagedLrc,
    judge_staged,
    machine_timed_text,
    read_staged,
)
from lyrics_expand_step import ExpandPlan, expand_step
from lyrics_fetch import PROVIDER_DEADLINE_S
from lyrics_model import LyricsError
from lyrics_options import DEFAULT_LANG
from lyrics_provider_modes import Notice, discover
from lyrics_records import GeniusState
from lyrics_sidecar import UNREADABLE
from lyrics_wiring import Wiring

#: The exit codes the mode gives, by what each means here: written; the track refused
#: by its guard; a run whose one track errored. Each is `lyrics_exit`'s, shared with
#: the paste, where every code of the tool is kept.
EXIT_WRITTEN: Final = EXIT_OK
EXIT_REFUSED: Final = EXIT_PASTE_REFUSED
EXIT_ERROR: Final = EXIT_PASTE_ERROR
#: What the summary's Genius label says: no provider was asked.
GENIUS_LABEL: Final = "not asked (expanded)"
#: Why a track whose sidecars cannot be read is refused, before what was raised.
UNREADABLE_TRACK: Final = "its sidecars cannot be read"
#: What reading a track's sidecars raises when it cannot: a refusal, not a crash.
_UNREADABLE: Final = (*UNREADABLE, OSError, ValueError, MutagenError, LyricsError)
#: The option the staged file comes from, as every notice names it.
LRC_FROM_FLAG: Final = "--lrc-from"
#: The help of ``--lrc-from``, which the entry point declares.
LRC_FROM_HELP: Final = (
    "expand only, and required there: the staged .lrc sync timed from the track's "
    "expanded text, which must hold only the track's own lines with copies added; "
    "only read."
)


class ExpandUnreadableError(LyricsError):
    """The ``--lrc-from`` file could not be read: the expansion cannot run."""


def _staged(path: Path) -> StagedLrc:
    """The staged ``.lrc`` at *path*; `ExpandUnreadableError` when it cannot be read."""
    try:
        return read_staged(path)
    except (*UNREADABLE, OSError) as error:
        raise ExpandUnreadableError(
            f"{LRC_FROM_FLAG} cannot be read: {error}"
        ) from error


def plan_expansion(album: Path, path: Path, staged: StagedLrc) -> ExpandPlan | str:
    """The plan writing *staged* into the track at *path*, or why it is refused."""
    try:
        current = machine_timed_text(album, path)
    except _UNREADABLE as error:
        return f"{UNREADABLE_TRACK} ({type(error).__name__}: {error})"
    taken = judge_staged(current, staged)
    return taken if isinstance(taken, str) else ExpandPlan(staged)


def _refused(rel: str, why: str, args: argparse.Namespace, notice: Notice) -> int:
    """Say *rel* is not expanded, and why; write the empty list; `EXIT_REFUSED`."""
    notice(f"refused {rel}: {why}; nothing was written")
    failure, late = lyrics_changed.write_changed_list(
        args.changed_list, lambda: (), notice
    )
    if failure is not None:
        notice(failure)
        return lyrics_exit.EXIT_RECORD_NOT_WRITTEN
    return EXIT_INTERRUPTED if late else EXIT_REFUSED


def _run(
    wiring: Wiring, album: Path, path: Path, plan: ExpandPlan, lang: str, notice: Notice
) -> lyrics_run.RunReport:
    """One run of the one track, writing *plan*'s text under *lang*; its report."""
    options = lyrics_run.RunOptions(lang, PROVIDER_DEADLINE_S, GeniusState.ABSENT)
    return lyrics_run.run_album(
        album,
        (path,),
        {},
        options,
        wiring.stages,
        acquire_lock=wiring.acquire_lock,
        started=wiring.now(),
        progress=notice,
        step=partial(expand_step, plan),
    )


def _finish(
    args: argparse.Namespace,
    album: Path,
    report: lyrics_run.RunReport,
    prog: str,
    notice: Notice,
) -> int:
    """Write the changed list and the run's summary; the expansion's exit code."""
    with lyrics_exit.report_writes():
        written = lyrics_changed.write_changed_list(
            args.changed_list,
            lambda: lyrics_changed.run_changed(album, report.tracks),
            notice,
        )
        summary = lyrics_summary.format_run(
            report,
            album=album,
            prog=prog,
            command=args.command_prefix,
            genius=GENIUS_LABEL,
        )
        print(summary, end="", file=sys.stdout)
        code = lyrics_exit.report_exit(report, prog, written, notice)
    return EXIT_ERROR if code == EXIT_TRACK_ERRORS else code


def expand_mode(
    args: argparse.Namespace, wiring: Wiring, prog: str, notice: Notice
) -> int:
    """Write ``--lrc-from`` into ``--track`` when it only adds copies; the exit code."""
    album, found = discover(args, notice)
    lang = args.lang or DEFAULT_LANG
    (path,) = lyrics_album.track_selection(album, found, args.track)
    rel = path.relative_to(album).as_posix()
    staged = _staged(args.lrc_from)
    plan = plan_expansion(album, path, staged)
    if isinstance(plan, str):
        return _refused(rel, plan, args, notice)
    report = _run(wiring, album, path, plan, lang, notice)
    return _finish(args, album, report, prog, notice)
