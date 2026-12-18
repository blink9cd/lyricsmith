"""The repeat survey: list each machine-timed track sung more often than its text writes it.

`repeat_survey_mode` is ``sweep --mode repeat-survey``. It reads every record in the
hearing log sync's hearing mode wrote (``--hearing-log``,
`lyrics_hearing_log.list_hearings`) and lists into ``--out`` each machine-timed track
whose transcript holds at least ``--multiple`` times its current text's words. sync
places each text line once, so such a track, sung twice but written once, was timed
badly, and the list is where to look again. It plays no audio, asks no provider, and
writes nothing but ``--out``.

**Considered** (`ignored_reason`): a record whose kind is machine-timed, whose model is
``--model``, whose verdict is ``sung``, and whose transcript was kept (one over the
log's bound is stored empty). Every other record is counted by why, never read further.

**Located** (`locate`): the record's path must be lexically normal, as sync writes it,
or it is passed over unread: the OS follows a link before it applies a ``..``, so the
normalized form could name another file than the one read. sync makes ``--path``
absolute with its links kept and walks it, so a hearing over a library reached through
a link logs the link's spelling: the path must lie under ``--library`` resolved, or
under ``--library`` as given (`LibrarySpellings`), and is then re-rooted onto the
resolved one, the spelling the draw lists and sync's ``--tracks-from`` takes. Below
the resolved library neither the track nor a folder between them may be a link or a
junction (`sweep_hear_report.linked_below`, the rule the report holds a strata row to),
the list must be able to hold the path (`lyrics_changed.refusal`), and the track must
be a file.

**Measured** (`measure`): the located track's text is read as sync's hearing reads a
machine-timed track's: album's own
sidecar plan (`lyrics_sidecar.plan_sidecars`, beside the track), whose timed ``.lrc``
must still carry sync's machine-timed label, its lines' words joined as sync joins them.
That text's `lyrics_heard.text_fingerprint` must be the record's, or the text changed
since it was heard. The ratio is the transcript's words (`lyrics_heard.heard_words`)
over the text's (`lyrics_heard.words_of_text`). Each way a record fails is a
`PassedOver` reason, counted and never listed.

**The list** is the ``--changed-list`` format, written atomically through album's own
writer (`lyrics_changed.save_changed_list`), each track once, in path order; it names
the tracks below the resolved library. A path the list would refuse was passed over
before, so the writer never names one on stderr. An ``--out`` inside ``--library`` is refused
as the draw and the Genius check refuse theirs (`sweep_draw.out_inside_library`).

Exit 0 once the list is written; 2 for an ``--out`` inside the library, a hearing log
that is not a folder or cannot be listed, or a list that cannot be written. A library
that is not a folder, and an option refused, the entry point answers with 2 itself.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
from pathlib import Path
from typing import Final, NamedTuple

import sweep_located  # noqa: F401 - puts album and the libraries on sys.path
from lyrics_changed import refusal, save_changed_list
from lyrics_heard import heard_words, text_fingerprint, words_of_text
from lyrics_hearing_log import HeardKind, HeardVerdict, HearingRecord, list_hearings
from lyrics_model import Source, SyncedLyrics
from lyrics_sidecar import UNREADABLE, plan_sidecars
from stdio_utf8 import spell_unsafe
from sweep_draw import out_inside_library
from sweep_hear_report import linked_below
from sweep_repeat_tally import Ignored, PassedOver, RepeatTally, format_summary
from sweep_run import EXIT_OK, EXIT_USAGE

#: The multiple a transcript's words must reach of its text's for the track to be
#: listed: a starting value, calibrated on a track known to sing its short lyric twice
#: before the library's hearing runs.
REPEAT_MULTIPLE: Final = 1.6
#: The lowest multiple taken: under it, a track heard with fewer words than its text
#: writes would be listed as sung more often.
MIN_MULTIPLE: Final = 1.0
#: How album's list writer names the list in a notice.
_OUT_FLAG: Final = "--out"


def _notice(text: str) -> None:
    """One line of notice, on stderr, its control characters made visible."""
    print(spell_unsafe(text), file=sys.stderr)


def multiple_value(text: str) -> float:
    """``--multiple``'s value: a finite number of at least `MIN_MULTIPLE`.

    Raises `argparse.ArgumentTypeError`, which the parser reports as a usage error.
    """
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(value) or value < MIN_MULTIPLE:
        raise argparse.ArgumentTypeError(
            f"must be a number of at least {MIN_MULTIPLE}: {text!r}"
        )
    return value


def ignored_reason(record: HearingRecord, model: str) -> Ignored | None:
    """Why *record* is not considered under *model*; None when it is."""
    if record.kind is not HeardKind.MACHINE_TIMED:
        return Ignored.OTHER_KIND
    if record.model != model:
        return Ignored.OTHER_MODEL
    if record.verdict is not HeardVerdict.SUNG:
        return Ignored.NOT_SUNG
    if not record.transcript:
        return Ignored.NO_TRANSCRIPT
    return None


class LibrarySpellings(NamedTuple):
    """``--library`` resolved, and as sync's walk spells it: absolute, links kept."""

    resolved: Path
    spelled: Path


def library_spellings(given: str, resolved: Path) -> LibrarySpellings:
    """The two spellings of ``--library`` *given*, whose resolved form is *resolved*.

    The given spelling is made absolute, a leading ``~`` expanded, and lexically normal.
    When that normal form does not resolve to *resolved* (a ``..`` after a link), it
    names another folder, so only the resolved spelling is taken.
    """
    spelled = Path(os.path.normpath(Path(given).expanduser().absolute()))
    if spelled.resolve() != resolved:
        spelled = resolved
    return LibrarySpellings(resolved, spelled)


def _rooted(track: Path, library: LibrarySpellings) -> Path | None:
    """*track* below the resolved library, re-rooted from the given spelling; None if neither."""
    if track.is_relative_to(library.resolved):
        return track
    if track.is_relative_to(library.spelled):
        return library.resolved / track.relative_to(library.spelled)
    return None


def locate(path: str, library: LibrarySpellings) -> PassedOver | Path:
    """The track the record's *path* names, below the resolved library; or why not."""
    if os.path.normpath(path) != path:
        return PassedOver.NOT_NORMAL
    track = _rooted(Path(path), library)
    if track is None:
        return PassedOver.OUTSIDE
    if linked_below(library.resolved, track):
        return PassedOver.LINKED
    if refusal(str(track)) is not None:
        return PassedOver.UNLISTABLE
    if not track.is_file():
        return PassedOver.MISSING
    return track


def machine_text(track: Path) -> str | None:
    """*track*'s machine-timed text, its lines joined as sync joins them; None if none.

    Raises as `plan_sidecars` raises for a sidecar that cannot be read: one of
    `lyrics_sidecar.UNREADABLE`, or an `OSError`.
    """
    state = plan_sidecars(track, track.parent)
    lyrics = state.lyrics
    if not isinstance(lyrics, SyncedLyrics) or state.label is not Source.MACHINE_TIMED:
        return None
    return "\n".join(line.text for line in lyrics.lines)


def measure(record: HearingRecord, track: Path) -> PassedOver | float:
    """*record*'s transcript words over its located *track*'s current text words, or why not."""
    try:
        text = machine_text(track)
    except (*UNREADABLE, OSError):
        return PassedOver.UNREADABLE
    if text is None:
        return PassedOver.NOT_MACHINE_TIMED
    if text_fingerprint(text) != record.fingerprint:
        return PassedOver.CHANGED
    written = words_of_text(text)
    if not written:
        return PassedOver.NO_WORDS
    return len(heard_words(record.transcript)) / len(written)


def _fate(
    record: HearingRecord, library: LibrarySpellings
) -> PassedOver | tuple[Path, float]:
    """*record*'s located track and ratio, or why it is passed over."""
    track = locate(record.path, library)
    if isinstance(track, PassedOver):
        return track
    measured = measure(record, track)
    if isinstance(measured, PassedOver):
        return measured
    return track, measured


def survey(
    log: Path, library: LibrarySpellings, model: str, multiple: float
) -> RepeatTally:
    """Every record in the hearing *log* tallied, and the tracks to list.

    Each unreadable file in the log is said on stderr and counted. Raises the `OSError`
    listing *log* raises.
    """
    listing = list_hearings(log)
    tally = RepeatTally(model, multiple, read=len(listing.records))
    tally.unread_files = len(listing.problems)
    for problem in listing.problems:
        _notice(f"--hearing-log: {problem}")
    for record in listing.records:
        ignored = ignored_reason(record, model)
        if ignored is not None:
            tally.ignored[ignored] += 1
            continue
        fate = _fate(record, library)
        if isinstance(fate, PassedOver):
            tally.passed[fate] += 1
            continue
        tally.add_ratio(str(fate[0]), fate[1])
    return tally


def _usable_inputs(args: argparse.Namespace, library: Path) -> bool:
    """True when ``--out`` is outside *library* and the log is a folder; else said."""
    if out_inside_library(args.out, library):
        _notice(
            f"--out is inside the library, which the survey never writes: {args.out}"
        )
        return False
    if not args.hearing_log.is_dir():
        _notice(f"--hearing-log is not a folder: {args.hearing_log}")
        return False
    return True


def repeat_survey_mode(
    args: argparse.Namespace, library: Path, _wiring: object, _words: object
) -> int:
    """``--mode repeat-survey`` over *library*, resolved: read, list, print; the exit code."""
    if not _usable_inputs(args, library):
        return EXIT_USAGE
    try:
        spellings = library_spellings(args.library, library)
        tally = survey(args.hearing_log, spellings, args.model, args.multiple)
    except OSError as error:
        _notice(f"--hearing-log {args.hearing_log}: cannot be read ({error})")
        return EXIT_USAGE
    failure = save_changed_list(args.out, tally.listed, _notice, flag=_OUT_FLAG)
    if failure is not None:
        _notice(failure)
        return EXIT_USAGE
    print(format_summary(tally), end="", file=sys.stdout)
    return EXIT_OK
