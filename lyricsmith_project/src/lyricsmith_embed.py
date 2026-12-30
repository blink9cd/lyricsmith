"""Shared --embed step: run ``album --offline`` on each album that gained a sidecar.

Both `sync` and `transcribe` call this module so unit grouping, bounded child execution,
changed-list collection, and summary formatting stay in one place. Imports only the
standard library and `album_kit` (via `lyricsmith_project.add_shared_libraries`).
"""

from __future__ import annotations

import enum
import subprocess
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

_HERE = str(Path(__file__).resolve().parents[1])
sys.path[:] = [_HERE, *(entry for entry in sys.path if entry != _HERE)]
import lyricsmith_project  # noqa: E402 - import follows sys.path bootstrap above

lyricsmith_project.add_shared_libraries()

import album_kit  # noqa: E402 - import follows add_shared_libraries above
from ak_changed import ChangedUnion  # noqa: E402 - import follows album_kit above
from ak_layout import ToolLayout  # noqa: E402 - import follows album_kit above
from ak_summary import quote_command  # noqa: E402 - import follows album_kit above
from ak_sweep_child import ChildResult, Spawn  # noqa: E402 - follows album_kit above

#: Exit code 0 when an album child finished cleanly.
EXIT_OK: Final = 0
#: One album folder, offline: backed up, embedded, and checked. Minutes at most.
ALBUM_TIMEOUT_S: Final = 1800.0
#: Runs album's argv with a bound; how the run ended.
AlbumRunner = Callable[[Sequence[str], float], ChildResult]
#: Builds album's offline argv for one folder, with an optional child changed-list path.
ArgvBuilder = Callable[[Path, Path, Path | None], list[str]]
#: How many folders below a library's root its albums lie: an artist's, then an album's.
LIBRARY_DEPTH: Final = 2
#: The album options that embed a folder's new .lrc files, after the album tool's words.
EMBED_OPTIONS: Final = ("--offline", "--album")
#: Audio suffixes album embeds into (matches album/src/lyrics_run_folders.py).
TRACK_SUFFIXES: Final = frozenset({".mp3", ".flac", ".m4a", ".ogg", ".opus"})
#: Human-readable suffix label for sidecar-only tracks.
SUPPORTED_FORMATS_LABEL: Final = "MP3, FLAC, M4A, OGG, and OPUS"


def is_track_name(name: str) -> bool:
    """True when *name* ends with a supported track suffix, compared case-insensitively."""
    return PurePosixPath(name).suffix.casefold() in TRACK_SUFFIXES


#: Tool layout passed to `album_kit.ak_changed.changed_union` during --embed.
EMBED_LAYOUT: Final = ToolLayout(
    tool_name="lyricsmith",
    run_folder_name=".lyricsmith",
    is_track_name=is_track_name,
    lock_name="lock",
    ignored_entries=frozenset({"sync"}),
)


class EmbedStop(enum.Enum):
    """Why an --embed folder has no album exit code to go by; its line prints the value."""

    NOT_STARTED = "did not start"
    TIMED_OUT = "timed out"
    INTERRUPTED = "interrupted"
    NOT_REAPED = "would not stop when killed, and may still be running"
    NOT_RUN = "not run: an earlier album run was interrupted"
    LOOSE = "in a library but not in an Artist/Album folder"


@dataclass(frozen=True)
class EmbedResult:
    """One folder's album run under --embed: its exit code, or why it has none to trust."""

    folder: Path
    code: int | EmbedStop
    #: The one track to embed, when the folder holds others no run here may take.
    track: Path | None = None

    @property
    def ok(self) -> bool:
        """True when the album run finished by itself and exited 0."""
        return self.code == EXIT_OK


@dataclass(frozen=True)
class EmbedUnits:
    """The folders album runs on, and the written tracks it cannot embed."""

    units: tuple[Path, ...]
    loose: tuple[Path, ...] = ()
    #: Written tracks whose format album cannot embed: their sidecars stay as-is.
    sidecars: tuple[Path, ...] = ()


def _parts(track: Path, root: Path) -> tuple[str, ...]:
    """*track*'s path below *root*: the folders between, then its own name."""
    return track.relative_to(root).parts


def _sorted_unique(folders: Iterable[Path]) -> tuple[Path, ...]:
    """*folders* once each, sorted, so the runs and the summary keep one order."""
    return tuple(sorted(set(folders)))


def embed_units(
    written: Sequence[Path],
    discovered: Sequence[Path],
    root: Path | None,
    *,
    is_embeddable: Callable[[str], bool] = is_track_name,
) -> EmbedUnits:
    """The folders that embed *written*, given every track *discovered* under *root*.

    When *root* is None (for example an unrooted track list), each embeddable track's own
    parent folder is embedded once, sorted. Otherwise, tracks two or more folders below
    *root* make *root* a library whose units are ``Artist/Album`` folders, with shallower
    tracks returned as ``loose``; flat trees embed *root* once as a single album.
    """
    embeddable: list[Path] = []
    others: list[Path] = []
    for track in written:
        (embeddable if is_embeddable(track.name) else others).append(track)
    sidecars = _sorted_unique(others)
    if not embeddable:
        return EmbedUnits((), sidecars=sidecars)
    if root is None:
        return EmbedUnits(
            _sorted_unique(track.parent for track in embeddable), sidecars=sidecars
        )
    if all(len(_parts(track, root)) <= LIBRARY_DEPTH for track in discovered):
        return EmbedUnits((root,), sidecars=sidecars)
    deep = {track for track in embeddable if len(_parts(track, root)) > LIBRARY_DEPTH}
    units = (root.joinpath(*_parts(track, root)[:LIBRARY_DEPTH]) for track in deep)
    loose = (track for track in embeddable if track not in deep)
    return EmbedUnits(_sorted_unique(units), _sorted_unique(loose), sidecars)


def offline_album_argv(
    entry: Path,
    folder: Path,
    *,
    changed_list: Path | None = None,
    interpreter: str = sys.executable,
) -> list[str]:
    """The command line running ``album --mode run --offline`` on *folder*."""
    argv = [
        interpreter,
        str(entry),
        "--album",
        str(folder),
        "--mode",
        "run",
        "--offline",
    ]
    if changed_list is not None:
        argv += ["--changed-list", str(changed_list)]
    return argv


def run_album(
    argv: Sequence[str], timeout: float, *, popen: Spawn = subprocess.Popen
) -> ChildResult:
    """Run *argv* bounded by *timeout*; how it ended."""
    try:
        return album_kit.ak_sweep_child.run_child(argv, timeout, popen=popen)
    except OSError:
        return ChildResult(None)


def embed_result(folder: Path, child: ChildResult) -> EmbedResult:
    """*folder*'s result from how its album run ended."""
    if child.exit_code is None:
        stop = EmbedStop.NOT_STARTED if child.pid is None else EmbedStop.NOT_REAPED
    elif child.interrupted:
        stop = EmbedStop.INTERRUPTED
    elif child.timed_out:
        stop = EmbedStop.TIMED_OUT
    else:
        return EmbedResult(folder, child.exit_code)
    return EmbedResult(folder, stop)


def embed_folders(
    folders: EmbedUnits,
    entry: Path,
    run: AlbumRunner = run_album,
    *,
    union: ChangedUnion | None = None,
    build_argv: ArgvBuilder | None = None,
) -> list[EmbedResult]:
    """Run album on each unit in turn until one is interrupted; each result, loose last.

    When *union* is provided, each unit receives a fresh child ``--changed-list`` path
    that is absorbed as soon as the album run ends.
    """
    results: list[EmbedResult] = []
    try:
        for folder in folders.units:
            child_list = union.child_list(folder, folder.name) if union else None
            if build_argv is None:
                argv = offline_album_argv(entry, folder, changed_list=child_list)
            else:
                argv = build_argv(entry, folder, child_list)
            child = run(argv, ALBUM_TIMEOUT_S)
            if union is not None:
                started = not (child.exit_code is None and child.pid is None)
                union.absorb(folder, started=started)
            results.append(embed_result(folder, child))
            if child.interrupted:
                break
    except KeyboardInterrupt:
        # Stop the loop so every unit left is reported not run below.
        pass
    rest = folders.units[len(results) :]
    results += [EmbedResult(folder, EmbedStop.NOT_RUN) for folder in rest]
    loose = folders.loose
    return results + [EmbedResult(t.parent, EmbedStop.LOOSE, track=t) for t in loose]


def album_command(album: Sequence[str], folder: Path, track: Path | None = None) -> str:
    """The album command for *folder*, or for one *track* in it, quoted for a shell."""
    words = [*album, *EMBED_OPTIONS, str(folder.absolute())]
    if track is not None:
        words.extend(["--track", str(track.absolute())])
    return quote_command(words)


def embed_lines(embeds: Sequence[EmbedResult], album: Sequence[str]) -> list[str]:
    """One line per --embed album run: done, or not done with the command to run."""
    lines = []
    for embed in embeds:
        if embed.ok:
            lines.append(f"embedded: {embed.folder}")
            continue
        why = (
            embed.code.value
            if isinstance(embed.code, EmbedStop)
            else f"album exit {embed.code}"
        )
        named = embed.folder if embed.track is None else embed.track
        command = album_command(album, embed.folder, embed.track)
        lines.append(f"embed not done ({why}): {named}; run: {command}")
    return lines
