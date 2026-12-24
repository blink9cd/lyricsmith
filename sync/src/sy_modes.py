"""The two modes: a run over a path, and the model fetch.

A run checks its setup first and touches no track when anything is missing: the child's
packages, ffmpeg, a model, whisper-cli or a whisper model, the path. Every outside call
the modes make comes through `Seams`, so the black-box tests fake each one. A folder the
walk cannot read, a found name that is not a regular file, and a track whose .lrc an
earlier track already claims, are each a failed row, never dropped; a walked link is a
skipped one.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import shlex
import shutil
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

import sy_located  # noqa: F401 - puts the other tools and libraries on sys.path
import at_discover
import at_engine
import at_models
import sy_by_hand
import sy_embed
import sy_heard_dir
import sy_in_hand
import sy_models
import sy_plan
import sy_record
import sy_summary
import sweep_report
from lyrics_album import deferred_interrupt
from at_modes import NOT_REGULAR_DETAIL, say
from lyrics_heard_store import HeardRecord
from lyricsmith_stems import REQUIRED_STEM_MODULES as REQUIRED_MODULES
from lyricsmith_word_times import WordFile, word_file
from sy_track import time_or_skip
from sy_types import (
    FAILED,
    UNTIMED_OUTCOMES,
    EXIT_FAILED,
    EXIT_INTERRUPTED,
    EXIT_OK,
    EXIT_SETUP,
    Action,
    Label,
    Options,
    Planned,
    SetupError,
    TrackResult,
    Whisper,
)

FFMPEG: Final = "ffmpeg"
#: The program the child hears the vocals with, found on PATH as the transcribe tool
#: finds it.
WHISPER_CLI: Final = "whisper-cli"
#: The transcribe tool's folder, whose name is its dispatcher command and, with
#: ``.py``, its entry file's: the setup check names its model fetch by them.
TRANSCRIBE_DIR: Final = Path(at_engine.__file__).resolve().parents[1]
REQUIREMENTS: Final = Path(__file__).resolve().parent.parent / "requirements-sync.txt"


@dataclass(frozen=True)
class Seams:
    """Every outside call a run makes, so a test can fake each."""

    run: at_engine.Runner
    embed: sy_embed.AlbumRunner
    album_entry: Path
    find_spec: Callable[[str], object | None]
    which: Callable[[str], str | None]
    version: Callable[[str], str]


def real_seams(album_entry: Path) -> Seams:
    """The seams a real run uses."""
    return Seams(
        run=at_engine.run_bounded,
        embed=sy_embed.run_album,
        album_entry=album_entry,
        find_spec=importlib.util.find_spec,
        which=shutil.which,
        version=importlib.metadata.version,
    )


def find_whisper_cli(seams: Seams) -> Path | None:
    """whisper-cli as PATH finds it, absolute, so the program checked is the one run."""
    found = seams.which(WHISPER_CLI)
    return None if found is None else Path(found).absolute()


def transcribe_prog(prog: Sequence[str]) -> tuple[str, ...]:
    """The transcribe tool's words: ``<dispatcher> transcribe``, else its entry file's name.

    Only a dispatched run's *prog* is more than one word.
    """
    name = TRANSCRIBE_DIR.name
    return (f"{name}.py",) if len(prog) < 2 else (*prog[:-1], name)


def _whisper_problems(
    options: Options, whisper_cli: Path | None, prog: Sequence[str]
) -> list[str]:
    """Why the child could not hear the vocals: no whisper-cli, or a whisper model."""
    problems = []
    if whisper_cli is None:
        problems.append(f"{WHISPER_CLI} is not on PATH: brew install whisper.cpp")
    # Only the models this run hears with; read at call time, so a stand-in counts.
    hears_with = options.whisper_model or at_models.WHISPER_MODEL_NAME
    models = sy_models.model_problems(
        options.whisper_model_dir, at_models.run_models(hears_with)
    )
    if models:
        words = [*transcribe_prog(prog), "--mode", "fetch-models", "--model-dir"]
        words.append(str(options.whisper_model_dir))
        if hears_with != at_models.WHISPER_MODEL_NAME:  # fetched only when named
            words += ["--whisper-model", hears_with]
        problems += [*models, f"fetch them: {shlex.join(words)}"]
    return problems


def setup_problems(
    path: Path,
    options: Options,
    seams: Seams,
    prog: Sequence[str],
    whisper_cli: Path | None,
) -> list[str]:
    """Each reason the run cannot start, in the order a person would fix them.

    *prog* is this tool's words as it was run, which each model fetch's command names;
    *whisper_cli* is the program `find_whisper_cli` found, if any.
    """
    problems = []
    if not path.exists():
        problems.append(f"--path does not exist: {path}")
    missing = [name for name in REQUIRED_MODULES if seams.find_spec(name) is None]
    if missing:
        install = f"pip install -r {shlex.quote(str(REQUIREMENTS))}"
        problems.append(f"the sync install is missing {', '.join(missing)}: {install}")
    if seams.which(FFMPEG) is None:
        problems.append("ffmpeg is not on PATH")
    # Read at call time, not bound as a default, so the tests' stand-in manifest counts.
    models = sy_models.model_problems(options.model_dir, sy_models.MANIFEST)
    if models:
        fetch = shlex.join(
            [*prog, "--mode", "fetch-models", "--model-dir", str(options.model_dir)]
        )
        problems += [*models, f"fetch them: {fetch}"]
    return problems + _whisper_problems(options, whisper_cli, prog)


def unreadable_folder(error: OSError, root: Path) -> Planned:
    """The row of a folder the walk could not read; it names the root when unnamed."""
    folder = root if error.filename is None else Path(str(error.filename))
    reason = error.strerror or str(error)
    detail = f"could not read the folder: {reason}"
    return Planned(folder, Action.ERROR_TEXT, detail=detail, names_track=False)


def entry_row(track: Path, named: bool) -> Planned | None:
    """The row of a found name that is no track to time; None when it is one.

    Judged exactly as the transcribe tool judges it (`at_discover.classify`), before
    any sidecar is read: a link the walk found is skipped, as album skips a linked MP3,
    and a FIFO, socket or device is refused, since ffmpeg would block on a FIFO for its
    whole bound. A --path naming a link is the operator's choice, so it is followed.
    """
    try:
        entry = at_discover.classify(track, named=named)
    except OSError as error:
        detail = f"could not read it: {error}"
        return Planned(track, Action.ERROR_AUDIO, detail=detail, names_track=False)
    if entry is at_discover.Entry.LINKED:
        return Planned(track, Action.SKIP_LINKED, names_track=False)
    if entry is at_discover.Entry.NOT_REGULAR:
        return Planned(
            track, Action.ERROR_AUDIO, detail=NOT_REGULAR_DETAIL, names_track=False
        )
    return None


def _plan_one(
    track: Path,
    path: Path,
    options: Options,
    listed: Mapping[str, Action],
    heard: Mapping[str, HeardRecord],
    unfilled: Collection[str],
) -> Planned:
    """*track*'s row when it is no track to time, else its plan from its sidecars.

    A plan to time a track *listed* to be skipped becomes its listed skip, and a plan
    to time a track whose transcript is kept (*heard*) carries it, unless its ``not
    sung`` row holds for its unchanged text (`sy_plan.listed_by_hand`).
    """
    row = entry_row(track, named=track == path)
    planned = row or sy_plan.plan_track(
        track, overwrite=options.overwrite, word_times=options.word_times
    )
    return sy_plan.listed_by_hand(planned, listed, heard, unfilled)


def plan_all(
    path: Path,
    options: Options,
    root: Path,
    listed: Mapping[str, Action] = MappingProxyType({}),
    heard: Mapping[str, HeardRecord] = MappingProxyType({}),
    unfilled: Collection[str] = (),
) -> tuple[list[Planned], list[Path]]:
    """Each unreadable folder's row and each track's plan, claims settled; every track.

    Every track found, planned or not, decides the folders --embed runs album on; a
    name that is no track (a link, a FIFO, one that could not be read) decides nothing.
    A track *listed* to be skipped is a track: it claims its .lrc and counts.
    """
    errors: list[OSError] = []
    audio = at_discover.find_audio(path, options.extensions, errors)
    plans = [
        _plan_one(track, path, options, listed, heard, unfilled) for track in audio
    ]
    folders = [unreadable_folder(error, root) for error in errors]
    tracks = [plan.audio for plan in plans if plan.action not in sy_plan.UNCLAIMED]
    return folders + sy_plan.claim_lrcs(plans), tracks


def run_mode(
    options: Options, seams: Seams, *, tool_version: str, prog: Sequence[str]
) -> int:
    """Plan every track under --path, then time each (or print the plan); the exit code.

    *prog* is this tool's words as it was run (``lyricsmith sync`` dispatched, its
    entry file's name alone); every command printed names the tools the same way.
    """
    path = options.path
    if path is None:
        raise SetupError("--path is required in run mode")
    listed, unread = _read_listed(options.by_hand_list)
    store, unread_store = sy_heard_dir.read_store(options.heard_dir)
    whisper_cli = find_whisper_cli(seams)
    problems = [
        *setup_problems(path, options, seams, prog, whisper_cli),
        *unread,
        *unread_store,
        *sy_embed.check_changed_list(options.changed_list),
    ]
    album = sweep_report.album_prog(tuple(prog), seams.album_entry.name)
    if problems and not options.dry_run:
        raise SetupError("; ".join(problems))
    keeper, store, said = sy_heard_dir.open_store(
        options.heard_dir,
        store,
        path,
        sy_by_hand.not_sung_paths(listed),
        dry_run=options.dry_run,
    )
    for line in said:
        say(line)
    root = at_discover.walk_root(path)
    skipped = sy_by_hand.skipped_paths(listed)
    unfilled = sy_by_hand.unfilled_paths(listed)
    heard = sy_heard_dir.by_path(store)
    plans, discovered = (
        plan_all(path, options, root, skipped, heard, unfilled)
        if path.exists()
        else ([], [])
    )
    if options.dry_run or whisper_cli is None:
        # Without whisper-cli the setup check failed, and only a dry run gets past it.
        return _dry_run(plans, problems, root)
    label = Label(tool_version, seams.version("demucs"), seams.version("torchaudio"))
    recorder = sy_by_hand.Recorder(options.by_hand_list, listed)
    log = sy_record.open_log(root, plans) if options.record and plans else None
    kept = sy_heard_dir.Kept(recorder, keeper, log)
    whisper = Whisper(whisper_cli, options.whisper_model_dir)
    results, interrupted = _time_each(plans, options, label, seams, root, kept, whisper)
    if interrupted:
        with sy_in_hand.absorbed_interrupt():
            _interrupted(plans, results, discovered, root, album)
            _say_listed(kept)
        return EXIT_INTERRUPTED
    written = sy_summary.written_tracks(results)
    units = sy_embed.embed_units(written, discovered, root)
    code = _finish(results, units, options, seams, album)
    _say_listed(kept)
    return EXIT_FAILED if kept.recorder.failed or keeper.failed else code


def _read_listed(
    target: Path | None,
) -> tuple[tuple[sy_by_hand.Row, ...], list[str]]:
    """The --by-hand-list rows, and the setup problem when it cannot be read.

    Read whole before any track is touched; with no option, or no file yet, no rows.
    """
    if target is None:
        return (), []
    try:
        return sy_by_hand.read_by_hand_list(target), []
    except sy_by_hand.ByHandListError as error:
        return (), [f"{sy_by_hand.OPTION} {error}"]


def _say_listed(kept: sy_heard_dir.Kept) -> None:
    """Print the footer's lines naming the list and the store, when this run added to them.

    First, a list that could not be saved, when a Ctrl-C kept its track's row from saying so.
    """
    recorder = kept.recorder
    if recorder.unsaid is not None:
        say(recorder.unsaid)
    for line in sy_summary.by_hand_lines(
        recorder.added, recorder.target, recorder.added_no_words
    ):
        say(line)
    for line in sy_heard_dir.kept_lines(kept.keeper):
        say(line)


def _time_each(
    plans: Sequence[Planned],
    options: Options,
    label: Label,
    seams: Seams,
    root: Path,
    kept: sy_heard_dir.Kept,
    whisper: Whisper,
) -> tuple[list[TrackResult], bool]:
    """Each plan's result, its rows printed as it ends; whether a Ctrl-C stopped it.

    *options* gives the model folder, and whether each finished track's rows are
    followed by its progress line (`sy_summary.progress_line`), as album counts them.

    The child shares the terminal, so a Ctrl-C reaches it too, and the interrupted
    track's temporary folder is removed on the way out; its .lrc is written atomically
    or not at all. A result is kept before its rows print, so a Ctrl-C while they print
    cannot cost a written track its album command. The track a Ctrl-C stopped in hand
    is kept as any other when its file was already in place. The child
    hears each track's vocals with *whisper* before it aligns. Each
    result is then put in the --heard-dir store and the --by-hand-list (*kept*) before
    its rows print, any note either adds printed beneath them; keeping it and recording
    it are done with Ctrl-C held, so an interrupt between them cannot cost the track
    its row or its record. A stale .ttml removed for a track is named even when the
    run stops before that track's rows print (`sy_summary.stopped_lines`).
    """
    results: list[TrackResult] = []
    in_hand: sy_in_hand.InHand | None = None
    notes: list[str] = []  # the track in hand's, until its rows have printed
    try:
        for index, planned in enumerate(plans):
            before = sy_in_hand.lrc_identity(sy_in_hand.written_file(planned))
            in_hand = sy_in_hand.InHand(index, planned, before, notes)
            result = time_or_skip(
                planned,
                options.model_dir,
                label,
                seams.run,
                whisper=whisper,
                word_times=options.word_times,
                notes=notes,
                intended=in_hand.intended,
            )
            # Held, so a Ctrl-C can never fall between keeping the result and
            # recording its row: it is raised once both are done.
            with deferred_interrupt():
                results.append(result)
                result = results[-1] = kept.record(planned, result)
            for line in sy_summary.result_lines(result, root):
                say(line)
                kept.recorder.said(line)
            notes.clear()
            if options.progress_lines:
                say(sy_summary.progress_line(index, len(plans)))
    except KeyboardInterrupt:
        # Not swallowed: the caller prints the footer with the album commands for
        # what was written, embeds nothing, and exits 130.
        with sy_in_hand.absorbed_interrupt():
            for landed in sy_in_hand.written_in_hand(in_hand, len(results)):
                # Kept first: the list's save raises a Ctrl-C it held, once saved.
                results.append(landed)
                results[-1] = kept.record(plans[len(results) - 1], landed)
                notes[:] = results[-1].detail
        with sy_in_hand.absorbed_interrupt():
            _say_stopped(in_hand, root, kept.recorder)
        return results, True
    except Exception:
        _say_stopped(
            in_hand, root, kept.recorder
        )  # what was removed is named before the traceback
        raise
    return results, False


def _say_stopped(
    in_hand: sy_in_hand.InHand | None, root: Path, recorder: sy_by_hand.Recorder
) -> None:
    """Say the notes of the track in hand whose rows never printed, once."""
    if in_hand is None:
        return
    stopped = in_hand.planned.audio
    for line in sy_summary.stopped_lines(stopped, in_hand.notes, root):
        say(line)
        recorder.said(line)
    in_hand.notes.clear()


def _interrupted(
    plans: Sequence[Planned],
    results: Sequence[TrackResult],
    discovered: Sequence[Path],
    root: Path,
    album: Sequence[str],
) -> None:
    """After a Ctrl-C while timing: the footer with the album commands, and no embed.

    *album* names the album tool in each command. *results* counts the track in hand
    when its new file was already in place (`_time_each`).
    """
    units = sy_embed.embed_units(sy_summary.written_tracks(results), discovered, root)
    footer = sy_summary.footer_lines(
        results,
        album=album,
        units=units.units,
        loose=units.loose,
        sidecars=units.sidecars,
    )
    left = len(plans) - len(results)
    for line in [sy_summary.interrupted_line(left), *footer]:
        say(line)


def _finish(
    results: Sequence[TrackResult],
    units: sy_embed.EmbedUnits,
    options: Options,
    seams: Seams,
    album: Sequence[str],
) -> int:
    """Embed *units* when asked, else name their commands; print the footer; the exit."""
    union_ok = True
    if options.embed:
        embeds, union_ok = sy_embed.embed_with_changed_list(
            units,
            seams.album_entry,
            seams.embed,
            changed_list=options.changed_list,
        )
        footer = sy_summary.footer_lines(results, album=album, sidecars=units.sidecars)
    else:
        embeds = []
        footer = sy_summary.footer_lines(
            results,
            album=album,
            units=units.units,
            loose=units.loose,
            sidecars=units.sidecars,
        )
    for line in sy_summary.embed_lines(embeds, album) + footer:
        say(line)
    return EXIT_FAILED if not union_ok else sy_summary.exit_code(results, embeds)


def _stale_lines(planned: Planned) -> list[str]:
    """What a run would first do to *planned*'s .ttml: remove it, or warn; else nothing."""
    if not planned.names_track:
        return []
    try:
        stale = word_file(planned.audio) is WordFile.STALE
    except OSError as error:
        return [sy_summary.unchecked_line(planned, error)]
    return [sy_summary.stale_line(planned)] if stale else []


def _dry_run(plans: Sequence[Planned], problems: Sequence[str], root: Path) -> int:
    """Print the setup check and each plan row; exit 2 on a setup problem, 1 on a refusal."""
    for problem in problems or ["ok"]:
        say(f"setup: {problem}")
    for planned in plans:
        for line in [*sy_summary.plan_lines(planned, root), *_stale_lines(planned)]:
            say(line)
    if problems:
        return EXIT_SETUP
    refused = any(UNTIMED_OUTCOMES.get(planned.action) in FAILED for planned in plans)
    return EXIT_FAILED if refused else EXIT_OK


def fetch_mode(options: Options, opener: at_models.Opener) -> int:
    """Download each missing or mismatched model into the model folder; the exit code."""
    options.model_dir.mkdir(parents=True, exist_ok=True)
    results = at_models.fetch_models(options.model_dir, opener, sy_models.MANIFEST)
    for line in at_models.fetch_lines(results):
        say(line)
    return at_models.fetch_exit_code(results)
