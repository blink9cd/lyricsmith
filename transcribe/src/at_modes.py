"""The two modes: transcribe (setup check, then each file in turn) and fetch-models.

The entry point parses and validates the options, then hands them here. A transcribe
run checks its setup before touching any file (exit 2 on a problem); after that one
file's failure is that file's row and the run goes on (the bulk rule). Every line
that quotes a path or an argument value is printed through `say`, so a hostile file
name cannot put a raw control or direction character on the terminal.
"""

from __future__ import annotations

import contextlib
import importlib.util
import os
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

import at_located  # noqa: F401 - puts the shared libraries on sys.path
import at_discover
import at_embed
import at_engine
import at_label
import at_models
import at_place
import at_plan
import at_summary
import at_tracks
import at_vocals
import lyricsmith_embed
import stdio_utf8
from at_types import (
    EXIT_FILE_FAILED,
    EXIT_INTERRUPTED,
    EXIT_OK,
    EXIT_SETUP,
    SIDECAR_SUFFIXES,
    Action,
    FileResult,
    Label,
    Options,
    Outcome,
    Planned,
    SetupError,
)
from lyricsmith_word_times import TTML_SUFFIX
from stdio_utf8 import spell_unsafe

WHISPER_CLI = "whisper-cli"
#: One file's planned action, or the failed row of a file or folder planning could
#: not judge (an unreadable folder or output location): reported, never dropped.
Item = Planned | FileResult
#: The failed row's reason for a found name that is not a regular file.
NOT_REGULAR_DETAIL = "not a regular file (a FIFO, socket, or device): never opened"


def terminal_safe(text: str) -> str:
    """*text* with each control or direction character spelled, then stdio_utf8's own."""
    return stdio_utf8.printable(spell_unsafe(text))


def say(line: str, stream: IO[str] | None = None) -> None:
    """Print one human-facing line, escaped, to *stream* (stdout when None), flushed."""
    print(terminal_safe(line), file=stream or sys.stdout, flush=True)


def _which(name: str) -> Path | None:
    """shutil.which as a Path."""
    found = shutil.which(name)
    return Path(found) if found else None


@dataclass(frozen=True)
class Seams:
    """External probes and runners swapped in tests for --vocals and --embed."""

    find_spec: Callable[[str], object | None]
    which: Callable[[str], str | None]
    embed: lyricsmith_embed.AlbumRunner
    album_entry: Path


def real_seams() -> Seams:
    """The seams a real run uses."""
    return Seams(
        find_spec=importlib.util.find_spec,
        which=shutil.which,
        embed=lyricsmith_embed.run_album,
        album_entry=at_embed.DEFAULT_ALBUM_ENTRY,
    )


@dataclass(frozen=True)
class SetupCheck:
    """What the setup check found: its printed lines, any problems, the program, its version."""

    lines: tuple[str, ...]  # what --dry-run prints
    problems: tuple[str, ...]  # empty when the run may start
    cli: Path | None
    engine_version: str | None


def _engine_line(found: Path | None, version: str | None, read_version: bool) -> str:
    """The setup check's whisper-cli line."""
    if found is None:
        return f"{WHISPER_CLI:<12} not found"
    if not read_version:
        return f"{WHISPER_CLI:<12} {found} (version not read in a dry run)"
    shown = f" (whisper.cpp {version})" if version else ""
    return f"{WHISPER_CLI:<12} {found}{shown}"


def _executable_problem(path: Path) -> str | None:
    """Why path is not a file this process may run, or None when it is."""
    try:
        runnable = path.is_file() and os.access(path, os.X_OK)
    except OSError as error:  # 3.12 raises where a folder above is unsearchable
        return f"{path} cannot be read: {error}"
    return None if runnable else f"{path} is not an executable file"


def _model_check(label: str, path: Path) -> tuple[str, str | None]:
    """A model's setup line, and its problem when it is missing or unreadable."""
    try:
        present = path.is_file()
    except OSError as error:  # 3.12 raises where a folder above is unsearchable
        return f"{label:<12} {path} (unreadable)", f"{path} cannot be read: {error}"
    if present and not os.access(path, os.R_OK):
        # Without this a mode-000 model passes setup and then fails every file.
        return f"{label:<12} {path} (unreadable)", f"{path} cannot be read"
    if present:
        return f"{label:<12} {path} (present)", None
    return (
        f"{label:<12} {path} (missing)",
        f"{path} is missing: run --mode fetch-models first",
    )


def _engine_problems(
    found: Path | None, version: str | None, read_version: bool
) -> list[str]:
    """Why whisper-cli cannot run, if it cannot."""
    if found is None:
        return [
            "whisper-cli was not found on PATH: brew install whisper.cpp, "
            "or pass --whisper-cli"
        ]
    problem = _executable_problem(found)
    if problem is not None:
        return [problem]
    if read_version and version is None:
        return [
            f"{found} --version printed no version; is it whisper.cpp's whisper-cli?"
        ]
    return []


def check_setup(
    options: Options,
    run: at_engine.Runner,
    *,
    read_version: bool,
    seams: Seams | None = None,
    prog: Sequence[str] = (),
) -> SetupCheck:
    """Find whisper-cli, read its version when asked, and look for required models.

    When `--vocals` is enabled, also checks the sync PyTorch/demucs stack, ffmpeg, and
    the pinned htdemucs models under `<model-dir>/sync`.
    """
    named = options.whisper_cli or _which(WHISPER_CLI)
    found = None if named is None else named.absolute()
    version: str | None = None
    if read_version and found is not None and _executable_problem(found) is None:
        version = at_engine.read_engine_version(found, run=run)
    lines = [_engine_line(found, version, read_version)]
    problems = _engine_problems(found, version, read_version)
    for label, path in (("model", options.model), ("vad model", options.vad_model)):
        line, problem = _model_check(label, path)
        lines.append(line)
        if problem is not None:
            problems.append(problem)
    if options.vocals:
        active = real_seams() if seams is None else seams
        v_lines, v_problems = at_vocals.vocals_setup(
            options.model_dir.absolute() / at_vocals.SYNC_SUBFOLDER,
            prog=prog,
            find_spec=active.find_spec,
            which=active.which,
        )
        lines.extend(v_lines)
        problems.extend(v_problems)
    return SetupCheck(tuple(lines), tuple(problems), found, version)


@dataclass(frozen=True)
class _Tools:
    """What every file of a run is transcribed with."""

    cli: Path
    label: Label
    run: at_engine.Runner


def _transcribe_file(
    planned: Planned, options: Options, tools: _Tools, held: at_place.Held
) -> FileResult:
    """Engine, label and place for one file; any failure is this file's row.

    A failed file removes the destination folders it created, while they are empty.
    """
    created = at_place.missing_folders(planned.lrc.parent)
    try:
        workdir = at_place.make_workdir(planned.lrc.parent)
    except OSError as error:
        result = at_place.write_failed(planned, error)
    else:
        result = _run_in_workdir(planned, options, tools, held, workdir)
    if result.outcome in (Outcome.FAILED, Outcome.UNDER_FLOOR):
        at_place.prune_folders(created)
    return result


def _run_in_workdir(
    planned: Planned,
    options: Options,
    tools: _Tools,
    held: at_place.Held,
    workdir: Path,
) -> FileResult:
    """Engine, label and place inside the file's temporary folder, then remove it."""
    try:
        audio_input = planned.audio
        if options.vocals:
            sync_models = options.model_dir.absolute() / at_vocals.SYNC_SUBFOLDER
            separated = at_vocals.separate_one(
                planned.audio, sync_models, workdir, run=tools.run
            )
            if not separated.ok:
                return FileResult(planned.audio, Outcome.FAILED, separated.detail)
            audio_input = separated.wav
        argv = at_engine.build_argv(
            tools.cli,
            options.model,
            options.vad_model,
            options.language,
            audio_input,
            workdir,
        )
        engine = at_engine.transcribe_one(argv, workdir, run_bounded=tools.run)
        if options.vocals and options.min_words > 0:
            words = at_vocals.txt_word_count(workdir)
            untimed_only = engine.detail == ("the .lrc has no timestamped line",)
            if (engine.ok or untimed_only) and words < options.min_words:
                return FileResult(planned.audio, Outcome.UNDER_FLOOR)
        if not engine.ok:
            return FileResult(planned.audio, Outcome.FAILED, engine.detail)
        labeled = at_label.relabel(engine.lrc_text, tools.label)
        notes = at_place.place_pair(workdir, labeled, planned, held)
    except at_place.TxtNotPlacedError as error:
        # The .lrc landed and is ours, so --overwrite repairs the pair.
        return at_place.write_failed(planned, error, error.notes)
    except OSError as error:
        return at_place.write_failed(planned, error)
    finally:
        # A leftover dot-folder is harmless: the walk skips it, and the failure
        # to remove it must not turn a placed file into a failed one.
        with contextlib.suppress(OSError):
            at_place.remove_workdir(workdir)
    done = (
        Outcome.OVERWRITTEN
        if planned.action is Action.OVERWRITE
        else Outcome.TRANSCRIBED
    )
    return FileResult(planned.audio, done, notes)


def _result_for(
    item: Item, options: Options, tools: _Tools, held: at_place.Held
) -> FileResult:
    """A row already failed in planning, or a skipped or refused file's, as is."""
    if isinstance(item, FileResult):
        return item
    if item.action is Action.SKIPPED:
        return FileResult(item.audio, Outcome.SKIPPED)
    if item.action is Action.REFUSED:
        return FileResult(item.audio, Outcome.REFUSED)
    return _transcribe_file(item, options, tools, held)


def _unreadable_folder(error: OSError, root: Path) -> FileResult:
    """The row of a folder the walk could not read: counted, never dropped.

    An OSError need not carry a filename; the row then names the walk root.
    """
    reason = error.strerror or str(error)
    folder = root if error.filename is None else Path(str(error.filename))
    return FileResult(folder, Outcome.FAILED, (f"could not read the folder: {reason}",))


def _entry_row(audio: Path, named: bool) -> FileResult | None:
    """The row of a found name that is no audio to run; None when it is audio.

    A link the walk found is a skipped row; anything that is not a regular file, or
    cannot be stat'ed, is a failed one (`at_discover.classify`).
    """
    try:
        entry = at_discover.classify(audio, named=named)
    except OSError as error:
        return FileResult(audio, Outcome.FAILED, (f"could not read it: {error}",))
    if entry is at_discover.Entry.LINKED:
        return FileResult(audio, Outcome.LINKED)
    if entry is at_discover.Entry.NOT_REGULAR:
        return FileResult(audio, Outcome.FAILED, (NOT_REGULAR_DETAIL,))
    return None


def _plan_one(audio: Path, root: Path, options: Options, named: bool) -> Item:
    """One file's planned action, or its row when it is no audio or its output is unknown.

    *named* is whether --path named this file itself rather than a folder holding it.
    """
    row = _entry_row(audio, named)
    if row is not None:
        return row
    try:
        [planned] = at_plan.plan_files(
            [audio], root, options.output_dir, options.overwrite
        )
    except OSError as error:  # 3.12 raises where a folder above is unsearchable
        detail = (f"could not check the output: {error}",)
        return FileResult(audio, Outcome.FAILED, detail)
    return planned


def _plan(
    options: Options,
    path: Path | None,
    root: Path | None,
    listed: Sequence[Path] | None = None,
) -> list[Item]:
    """Discover, then plan each file; unreadable folders lead as failed rows.

    A file whose .lrc an earlier file already claims becomes a failed row too.
    """
    if listed is not None:
        items: list[Item] = []
        for audio in listed:
            item_root = audio.parent if root is None else root
            if audio.suffix.lower() in (*SIDECAR_SUFFIXES, TTML_SUFFIX):
                detail = ("is a .lrc, .txt, or .ttml sidecar, not audio",)
                items.append(FileResult(audio, Outcome.FAILED, detail))
            elif reason := at_tracks.listed_error(audio, root):
                items.append(FileResult(audio, Outcome.FAILED, (reason,)))
            else:
                items.append(_plan_one(audio, item_root, options, named=False))
        display_root = Path("/") if root is None else root
        return at_plan.claim_outputs(items, display_root)
    assert path is not None and root is not None  # guarded by resolve_options
    errors: list[OSError] = []
    found = at_discover.find_audio(path, options.extensions, errors)
    items = [_unreadable_folder(error, root) for error in errors]
    named = root != path  # walk_root is the file's folder when --path names a file
    items.extend(_plan_one(audio, root, options, named) for audio in found)
    return at_plan.claim_outputs(items, root)


def _dry_run(
    options: Options,
    path: Path | None,
    root: Path | None,
    setup: SetupCheck,
    listed: Sequence[Path] | None = None,
) -> int:
    """Print the setup check and each file's planned action; touch nothing."""
    for line in setup.lines:
        say(line)
    items = _plan(options, path, root, listed)
    display_root = Path("/") if root is None else root
    if not items:
        source = options.tracks_from if path is None else path
        say(f"no audio files found under {source}")
    failed = [item for item in items if isinstance(item, FileResult)]
    for item in items:
        for line in _dry_run_lines(item, display_root):
            say(line)
    return EXIT_SETUP if setup.problems else at_summary.exit_code(failed)


def _dry_run_lines(item: Item, root: Path) -> list[str]:
    """A planned file's row, or a failed row with its reasons."""
    if isinstance(item, FileResult):
        return at_summary.result_lines(item, root)
    return [at_summary.plan_line(item, root)]


def _run_files(
    planned: Sequence[Item],
    root: Path,
    options: Options,
    tools: _Tools,
) -> list[FileResult]:
    """Each file in turn, its rows printed as it finishes.

    A Ctrl-C once a file's .lrc is being placed stops the run after its rows print.
    """
    results = []
    for item in planned:
        with contextlib.ExitStack() as held:
            result = _result_for(item, options, tools, held)
            for line in at_summary.result_lines(result, root):
                say(line)
        results.append(result)
    return results


def transcribe_mode(
    options: Options,
    run: at_engine.Runner,
    *,
    tool_version: str,
    prog: str,
    words: Sequence[str],
    seams: Seams | None = None,
) -> int:
    """Setup check first; then each file in turn, optional embed, and the count line."""
    path = options.path
    listed = (
        at_tracks.read_tracks_from(options.tracks_from)
        if options.tracks_from is not None
        else None
    )
    if path is None and listed is None:  # pragma: no cover - resolve_options refused it
        raise SetupError("--mode transcribe needs --path or --tracks-from")
    if options.embed and options.changed_list is not None:
        at_embed.check_changed_list(options.changed_list)
    root = None if path is None else at_discover.walk_root(path)
    display_root = Path("/") if root is None else root
    active = real_seams() if seams is None else seams
    setup = check_setup(
        options, run, read_version=not options.dry_run, seams=active, prog=words
    )
    for problem in setup.problems:
        say(f"{prog}: {problem}", sys.stderr)
    if options.dry_run:
        return _dry_run(options, path, root, setup, listed)
    if setup.problems or setup.cli is None or setup.engine_version is None:
        return EXIT_SETUP
    model = at_label.model_name(options.model)
    label = Label(tool_version, setup.engine_version, model)
    planned = _plan(options, path, root, listed)
    if not planned:
        source = options.tracks_from if path is None else path
        say(f"no audio files found under {source}")
        return EXIT_OK
    tools = _Tools(setup.cli, label, run)
    try:
        results = _run_files(planned, display_root, options, tools)
        embed_ok = True
        if options.embed:
            discovered = [item.audio for item in planned if isinstance(item, Planned)]
            embed_lines, embed_ok = at_embed.embed_written(
                results,
                discovered,
                root,
                entry=active.album_entry,
                run=active.embed,
                changed_list=options.changed_list,
                prog=words,
                notice=lambda line: say(line, sys.stderr),
            )
            for line in embed_lines:
                say(line)
    except KeyboardInterrupt:
        say(f"{prog}: interrupted", sys.stderr)
        return EXIT_INTERRUPTED
    say(at_summary.count_line(results))
    code = at_summary.exit_code(results)
    return code if embed_ok else EXIT_FILE_FAILED


def fetch_mode(
    options: Options,
    opener: at_models.Opener,
    manifest: Sequence[at_models.ModelFile],
) -> int:
    """Download what is missing or mismatched of what `Options.whisper_model`'s run reads.

    One row per file; large-v3 is among them only when it is the model named.
    """
    wanted = at_models.run_models(options.whisper_model, manifest)
    results = at_models.fetch_models(options.model_dir, opener=opener, manifest=wanted)
    for line in at_models.fetch_lines(results):
        say(line)
    return at_models.fetch_exit_code(results)
