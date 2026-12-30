"""``sweep --mode expand``: expand each listed text by its transcript, re-time it, hand it on.

sync places each text line once, so a machine-timed track whose text writes a line once
but sings it again is timed only at its first place. For each track of ``--tracks-from``
(the repeat survey's list, in the ``--changed-list`` format) the mode:

1. **Pairs it with its hearing**, as the repeat survey does (`sweep_repeat_survey`): the
   hearing log's record of the track by ``--model``, considered by `ignored_reason`, its
   path located below the library by `locate`, the track's text read now by
   `machine_text`, whose fingerprint must still be the record's. A track failing any of
   these is passed over, its reason said and counted; so is one with no such record.
2. **Expands its text** (`sweep_expand_text.expand_text`, at ``--match``). A track with
   no line heard again is unchanged, and so is one whose transcript loops on a line
   (`LOOPS`): a track whisper looped on is left as it is.
3. **Stages it** in a folder of its own under ``--out``: its expanded text as the
   ``.txt`` of its file name. ``--preview`` stops there, so nothing else is written.
4. **Times the staged copy**: the track is copied beside the ``.txt`` and sync times it
   (``sync.py --mode run --path <copy>``, no ``--embed``), a child under this
   interpreter (`sync_argv`). sync exits 0 on a low-confidence or not-sung track too,
   writing no ``.lrc``: that track is left untimed.
5. **Hands it to the album tool**: ``album.py --mode expand`` on the library's track,
   with the staged ``.lrc`` (`album_argv`), which writes it under the album's lock and
   backup, refusing a ``.lrc`` that does more than add copies of the track's own lines.

Both children run through the wiring's child runner (`sweep_child.run_child`: their
output on stderr, bounded, Ctrl-C reaching them too), on an environment without the
Genius key. The library is never written here: only the album tool's run writes it, so
undo is that run's. Each track's end is a line on stdout, then a counts line, then the
tracks left unchanged and passed over counted by reason (`reason_counts`); the tracks
the album tool expanded are listed in ``--out``'s `CHANGED_NAME`, as ``--changed-list``
writes, for a library app to reread.

Exit 0 once every listed track ended; 1 when any failed (a staging, a child or the album
tool's refusal); 2 for an ``--out`` inside the library or not writable, a hearing log
that is not a folder or cannot be listed, a ``--tracks-from`` that cannot be read, or a
changed list that cannot be written; 130 after Ctrl-C.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Final, cast

import sweep_located  # noqa: F401 - puts album and the libraries on sys.path
from lyrics_changed import save_changed_list
from lyrics_files import open_regular
from lyrics_heard import text_fingerprint
from lyrics_hearing_log import HearingRecord, list_hearings
from lyrics_options import MODE_EXPAND
from lyrics_sidecar import UNREADABLE
from lyricsmith_project import PROJECT_ROOT
from stdio_utf8 import ENCODING, spell_unsafe
from sweep_child import ChildResult, ChildRunner
from sweep_expand_text import Expansion, expand_text
from sweep_genius_check import CheckSetupError, prepare_out, read_tracks
from sweep_paste import ALBUM_ENTRY, album_of
from sweep_paste_seams import keyless_env
from sweep_repeat_survey import (
    LibrarySpellings,
    ignored_reason,
    library_spellings,
    locate,
    machine_text,
)
from sweep_repeat_tally import PassedOver
from sweep_run import EXIT_ALBUM_ERRORS, EXIT_INTERRUPTED, EXIT_OK, EXIT_USAGE
from sweep_draw import out_inside_library
from sweep_wiring import Wiring

#: sync's entry point, a fixed folder under the project root as the album tool's is.
SYNC_ENTRY: Final = PROJECT_ROOT / "sync" / "sync.py"
#: sync's mode that times a track's untimed text into a labeled ``.lrc``.
SYNC_MODE: Final = "run"
#: The longest sync may take on one staged track: up to an hour of audio, separated,
#: heard and aligned on the CPU, with room for a loaded machine.
SYNC_TIMEOUT_S: Final = 3 * 3600.0
#: The longest the album tool may take on one track: it asks no provider.
ALBUM_TIMEOUT_S: Final = 600.0
#: The list, in ``--out``, of the tracks the album tool expanded.
CHANGED_NAME: Final = "changed.txt"
#: Why a track listed has no hearing to expand it by.
NO_HEARING: Final = "no hearing by the model"
#: Why a track heard as written is left alone.
NO_REPEAT: Final = "no line heard again"
#: Why a track whose transcript loops on one line is left alone, as a looping track is.
LOOPS: Final = "transcript loops"
#: Why a track whose text or transcript exceeds alignment bounds is passed over.
TOO_LARGE: Final = "text or transcript too large"
#: How the mode's own lines open.
_PREFIX: Final = "expand"


class End(StrEnum):
    """How a track ended; the values are the summary's words."""

    EXPANDED = "expanded"
    PREVIEWED = "previewed"
    UNCHANGED = "unchanged"
    UNTIMED = "left untimed"
    PASSED = "passed over"
    FAILED = "failed"


#: The ends the summary also counts by reason, in the order it prints them.
_BY_REASON: Final = (End.UNCHANGED, End.PASSED)


@dataclass(frozen=True)
class TrackEnd:
    """One listed track's end, and what it says."""

    track: str
    end: End
    detail: str


def sync_argv(staged: Path, *, interpreter: str = sys.executable) -> list[str]:
    """The command timing the *staged* copy alone, writing its ``.lrc`` beside it."""
    return [interpreter, str(SYNC_ENTRY), "--mode", SYNC_MODE, "--path", str(staged)]


def album_argv(
    album: Path,
    track: Path,
    lrc: Path,
    *,
    lang: str | None = None,
    interpreter: str = sys.executable,
) -> list[str]:
    """The command writing the staged *lrc* into the library's *track*."""
    argv = [
        interpreter,
        str(ALBUM_ENTRY),
        "--album",
        str(album),
        "--mode",
        MODE_EXPAND,
        "--track",
        str(track),
        "--lrc-from",
        str(lrc),
    ]
    if lang is not None:
        argv += ["--lang", lang]
    return argv


def child_failure(tool: str, result: ChildResult) -> str:
    """Why *tool*'s child, which did not exit 0, failed its track."""
    if result.timed_out:
        return f"{tool} ran past its bound"
    if result.exit_code is None:
        return f"{tool} would not stop"
    return f"{tool} exited {result.exit_code}"


def _copied(count: int) -> str:
    """How many lines an expansion copied, in words."""
    return f"{count} line{'' if count == 1 else 's'} copied"


@dataclass
class Walk:
    """One walk's inputs, and each listed track's end."""

    run_child: ChildRunner
    library: LibrarySpellings
    records: Mapping[Path, HearingRecord]
    out: Path
    threshold: float
    preview: bool
    env: Mapping[str, str]
    lang: str | None = None
    ends: list[TrackEnd] = field(default_factory=list)

    def visit(self, number: int, listed: str) -> None:
        """Take one listed track to its end; Ctrl-C in a child is raised."""
        planned = self._plan(listed)
        if isinstance(planned, TrackEnd):
            self.ends.append(planned)
            return
        track, expansion = planned
        self.ends.append(self._stage(number, track, expansion))

    def _plan(self, listed: str) -> TrackEnd | tuple[Path, Expansion]:
        """*listed*'s track and its expansion, or the end that stops it."""
        located = locate(listed, self.library)
        if isinstance(located, PassedOver):
            return TrackEnd(listed, End.PASSED, located)
        record = self.records.get(located)
        if record is None:
            return TrackEnd(listed, End.PASSED, NO_HEARING)
        try:
            text = machine_text(located)
        except (*UNREADABLE, OSError):
            return TrackEnd(listed, End.PASSED, PassedOver.UNREADABLE)
        if text is None:
            return TrackEnd(listed, End.PASSED, PassedOver.NOT_MACHINE_TIMED)
        if text_fingerprint(text) != record.fingerprint:
            return TrackEnd(listed, End.PASSED, PassedOver.CHANGED)
        expansion = expand_text(text.split("\n"), record.transcript, self.threshold)
        if expansion.too_large:
            return TrackEnd(listed, End.PASSED, TOO_LARGE)
        if expansion.looped:
            return TrackEnd(listed, End.UNCHANGED, LOOPS)
        if not expansion.copies:
            return TrackEnd(listed, End.UNCHANGED, NO_REPEAT)
        return located, expansion

    def _stage(self, number: int, track: Path, expansion: Expansion) -> TrackEnd:
        """Stage *track*'s *expansion*, then time it and hand it on unless previewing."""
        listed, copied = str(track), _copied(expansion.copies)
        text = "".join(f"{line}\n" for line in expansion.lines)
        try:
            folder = Path(tempfile.mkdtemp(prefix=f"{number:04d}-", dir=self.out))
            staged = folder / track.name
            staged.with_suffix(".txt").write_text(text, ENCODING, newline="")
            if self.preview:
                return TrackEnd(listed, End.PREVIEWED, f"{copied}: {folder}")
            with open_regular(track, "rb") as src, open(staged, "wb") as dst:
                shutil.copyfileobj(src, dst)
        except OSError as error:
            return TrackEnd(listed, End.FAILED, f"it could not be staged ({error})")
        return self._time_and_hand_on(track, staged, copied)

    def _time_and_hand_on(self, track: Path, staged: Path, copied: str) -> TrackEnd:
        """Time the *staged* copy with sync, then hand *track* to the album tool: the end."""
        listed = str(track)
        result = self._child(sync_argv(staged), SYNC_TIMEOUT_S)
        if result.exit_code != 0:
            return TrackEnd(listed, End.FAILED, child_failure("sync", result))
        lrc = staged.with_suffix(".lrc")
        if not lrc.is_file():
            why = "sync wrote no .lrc (low confidence or not sung)"
            return TrackEnd(listed, End.UNTIMED, why)
        album = album_of(self.library.resolved, track) or track.parent
        result = self._child(
            album_argv(album, track, lrc, lang=self.lang), ALBUM_TIMEOUT_S
        )
        if result.exit_code != 0:
            return TrackEnd(listed, End.FAILED, child_failure("the album tool", result))
        return TrackEnd(listed, End.EXPANDED, copied)

    def _child(self, argv: Sequence[str], timeout_s: float) -> ChildResult:
        """*argv* run as a child; `KeyboardInterrupt` when Ctrl-C reached it."""
        result = self.run_child(argv, timeout_s, env=self.env)
        if result.interrupted:
            raise KeyboardInterrupt
        return result

    def expanded(self) -> list[str]:
        """The tracks the album tool expanded, in the order listed."""
        return [end.track for end in self.ends if end.end is End.EXPANDED]


def hearings_by_track(
    records: Sequence[HearingRecord], library: LibrarySpellings, model: str
) -> dict[Path, HearingRecord]:
    """Each considered record by *model*, by the track it locates below the library.

    When multiple records locate to the same track, emit a notice and keep the first
    deterministically instead of silently overwriting.
    """
    found: dict[Path, HearingRecord] = {}
    for record in records:
        if ignored_reason(record, model) is not None:
            continue
        located = locate(record.path, library)
        if isinstance(located, Path):
            if located in found:
                _notice(
                    f"--hearing-log: duplicate hearing for {located}; keeping first"
                )
                continue
            found[located] = record
    return found


def reason_counts(ends: Sequence[TrackEnd]) -> list[str]:
    """The tracks left unchanged, then those passed over, counted by reason.

    Each reason that occurred is a line, in the order first met; the reasons are fixed
    words (`NO_REPEAT`, `LOOPS`, `NO_HEARING`, `PassedOver`), never a path.
    """
    counted: Counter[tuple[End, str]] = Counter(
        (end.end, end.detail) for end in ends if end.end in _BY_REASON
    )
    ordered = sorted(counted, key=lambda key: _BY_REASON.index(key[0]))
    return [f"{_PREFIX}: {end}, {why}: {counted[end, why]}" for end, why in ordered]


def format_summary(ends: Sequence[TrackEnd], *, interrupted: bool) -> str:
    """Each track's line, then each end's count, each reason's count, then a stop."""
    lines = [spell_unsafe(f"{end.end} {end.track}: {end.detail}") for end in ends]
    counts = ", ".join(f"{sum(1 for e in ends if e.end is end)} {end}" for end in End)
    lines.append(f"{_PREFIX}: {counts}")
    lines += reason_counts(ends)
    lines += ["interrupted before the list's end"] if interrupted else []
    return "".join(f"{line}\n" for line in lines)


class ExpandSetupError(Exception):
    """What stops the mode before its first track; its message says why."""


def _set_up(args: argparse.Namespace, library: Path) -> tuple[str, ...]:
    """The listed tracks, once ``--out`` is made and the log is a folder; else why not."""
    if out_inside_library(args.out, library):
        raise ExpandSetupError(
            f"--out is inside the library, which the expansion never writes: {args.out}"
        )
    if not args.hearing_log.is_dir():
        raise ExpandSetupError(f"--hearing-log is not a folder: {args.hearing_log}")
    try:
        tracks = read_tracks(args.tracks_from)
        prepare_out(args.out)
    except CheckSetupError as error:
        raise ExpandSetupError(str(error)) from error
    return tracks


def _walk(
    args: argparse.Namespace, library: Path, wiring: Wiring
) -> tuple[Walk, tuple[str, ...]]:
    """The walk over *library* and its listed tracks; `ExpandSetupError` if it cannot start."""
    tracks = _set_up(args, library)
    spellings = library_spellings(args.library, library)
    try:
        listing = list_hearings(args.hearing_log)
    except OSError as error:
        raise ExpandSetupError(
            f"--hearing-log {args.hearing_log}: cannot be read ({error})"
        ) from error
    for problem in listing.problems:
        _notice(f"--hearing-log: {problem}")
    records = hearings_by_track(listing.records, spellings, args.model)
    walk = Walk(
        wiring.run_child,
        spellings,
        records,
        args.out,
        args.match,
        bool(args.preview),
        keyless_env(),
    )
    return walk, tracks


def expand_mode(
    args: argparse.Namespace, library: Path, wiring: object, _words: object
) -> int:
    """``--mode expand`` over *library*, resolved: each listed track's end; the exit code."""
    try:
        walk, tracks = _walk(args, library, cast(Wiring, wiring))
    except ExpandSetupError as error:
        _notice(str(error))
        return EXIT_USAGE
    interrupted = False
    try:
        for number, listed in enumerate(tracks, start=1):
            walk.visit(number, listed)
    except KeyboardInterrupt:
        interrupted = True
    print(format_summary(walk.ends, interrupted=interrupted), end="", file=sys.stdout)
    # A preview hands nothing on, so it writes no list.
    changed = None if walk.preview else args.out / CHANGED_NAME
    failure = save_changed_list(changed, walk.expanded(), _notice, flag=CHANGED_NAME)
    if interrupted:
        _notice("interrupted")
        return EXIT_INTERRUPTED
    if failure is not None:
        _notice(failure)
        return EXIT_USAGE
    failed = any(end.end is End.FAILED for end in walk.ends)
    return EXIT_ALBUM_ERRORS if failed else EXIT_OK


def _notice(text: str) -> None:
    """One notice line on stderr, its control characters made visible."""
    print(spell_unsafe(f"{_PREFIX}: {text}"), file=sys.stderr)
