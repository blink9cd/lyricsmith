"""Generic undo loop for album tools: selection, refusal guards, and incremental records.

`run_undo_loop` owns the shared album-level undo mechanics: validating ``--track``
selection against the run's manifest (`TrackNotInRunError`), skipping already-undone
tracks, enforcing per-track filesystem refusal guards (missing file, symbolic link or
Windows junction, non-regular file, or path resolving outside the album ->
`TrackRefusedError`), wrapping each track's restore and incremental manifest write in
`deferred_interrupt()`, marking the run undone once every track in the manifest is undone,
and returning a typed `UndoLoopReport`.

The caller holds the album lock and supplies tool-specific manifest/restore hooks via
`UndoHooks`. Nothing here prints.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Generic, TypeVar

from ak_album import deferred_interrupt
from ak_errors import AlbumKitError, TrackNotInRunError
from ak_files import RECORD_ERRORS, is_link_entry
from ak_pinned import FileIdentity, pinned
from ak_summary import spell_unsafe

#: The run folder's subfolder holding files an undo displaced.
UNDO_DIR = "undo"

_M = TypeVar("_M")
_T = TypeVar("_T")
_R = TypeVar("_R")


class TrackRefusedError(AlbumKitError):
    """A track undo will not touch in place: gone, a link, or reached through one.

    Raised inside the per-track boundary, so it is that track's error, never the run's.
    """


def _check_track(
    album: Path, target: Path, relpath: str
) -> tuple[str | None, FileIdentity | None]:
    """Inspect *target* without following links; return ``(refusal, identity)``."""
    safe = spell_unsafe(relpath)
    try:
        status = os.lstat(target)
    except FileNotFoundError:
        return f"{safe} is missing from the album", None
    if is_link_entry(status):
        return f"{safe} is a symbolic link; left as it is", None
    if not stat.S_ISREG(status.st_mode):
        return f"{safe} is not a regular file; left as it is", None
    if status.st_nlink > 1:
        return f"{safe} has multiple hard links; left as it is", None
    real_album = Path(os.path.realpath(album))
    real_target = Path(os.path.realpath(target))
    if not real_target.is_relative_to(real_album):
        return f"{safe} resolves outside the album; left as it is", None
    return None, (status.st_dev, status.st_ino)


def track_refusal(album: Path, target: Path, relpath: str) -> str | None:
    """Why the track at *target* cannot be undone in place, or None when it can.

    A track gone since the run is refused, and so is one that has become a link (or
    Windows junction), a non-regular file, a multiply hard-linked file, or a path that
    resolves outside *album* through a linked folder: undo writes only to a single
    regular file inside the album.
    """
    refusal, _identity = _check_track(album, target, relpath)
    return refusal


def select_tracks(
    tracks: Sequence[_T],
    track_path: Callable[[_T], str],
    track: str | None,
    run_id: str,
) -> frozenset[str]:
    """Album-relative paths to undo: all *tracks*, or the single *track* requested.

    Raise `TrackNotInRunError` when *track* is not recorded in run *run_id*.
    """
    if track is None:
        return frozenset(track_path(entry) for entry in tracks)
    chosen = frozenset(
        track_path(entry) for entry in tracks if track_path(entry) == track
    )
    if not chosen:
        raise TrackNotInRunError(
            f"{spell_unsafe(track)} is not a track of run {spell_unsafe(run_id)}"
        )
    return chosen


@dataclass(frozen=True)
class UndoHooks(Generic[_M, _T, _R]):
    """Tool-specific manifest, track, and restore callbacks for `run_undo_loop`."""

    tracks: Callable[[_M], Sequence[_T]]
    track_path: Callable[[_T], str]
    is_track_undone: Callable[[_T], bool]
    restore_track: Callable[[Path, Path, _T], _R]
    already_undone_result: Callable[[_T], _R]
    error_result: Callable[[_T, Exception], _R]
    is_error_result: Callable[[_R], bool]
    record_result: Callable[[_M, int, _R], _M]
    mark_run_undone: Callable[[_M], _M]
    write_manifest: Callable[[Path, _M], None]
    skip_restore: Callable[[_T], bool] | None = None
    changes_record: Callable[[_T, _R], bool] | None = None


@dataclass(frozen=True)
class UndoLoopReport(Generic[_M, _R]):
    """Outcome of `run_undo_loop` over the selected tracks of a run."""

    manifest: _M
    results: tuple[_R, ...]
    record_error: str | None = None
    interrupted: bool = False
    has_errors: bool = False
    all_undone: bool = False
    not_reached: tuple[str, ...] = ()


def _should_skip(hooks: UndoHooks[_M, _T, _R], entry: _T) -> bool:
    """True when *entry* is already undone or has nothing to restore."""
    if hooks.is_track_undone(entry):
        return True
    return hooks.skip_restore is not None and hooks.skip_restore(entry)


def _should_record(hooks: UndoHooks[_M, _T, _R], entry: _T, result: _R) -> bool:
    """True when *result* adds information *entry*'s manifest record does not hold yet."""
    if hooks.changes_record is not None:
        return hooks.changes_record(entry, result)
    return not hooks.is_error_result(result) and not hooks.is_track_undone(entry)


def _undo_track(
    album: Path, run_dir: Path, entry: _T, hooks: UndoHooks[_M, _T, _R]
) -> _R:
    """Undo one track; any failure is this track's result, never the run's."""
    if _should_skip(hooks, entry):
        return hooks.already_undone_result(entry)
    relpath = hooks.track_path(entry)
    target = album / relpath
    try:
        # Inside the boundary: checking a link or resolving a path can raise too.
        refusal, identity = _check_track(album, target, relpath)
        if refusal is not None or identity is None:
            raise TrackRefusedError(refusal or f"{spell_unsafe(relpath)} refused")
        with pinned(
            target,
            identity,
            f"{spell_unsafe(relpath)} changed before undo could restore it",
        ):
            return hooks.restore_track(album, run_dir, entry)
    except Exception as error:
        return hooks.error_result(entry, error)


@dataclass
class _UndoProgress(Generic[_M, _T, _R]):
    """One undo so far: the manifest as last recorded, each result, and why it stopped."""

    album: Path
    run_dir: Path
    manifest: _M
    hooks: UndoHooks[_M, _T, _R]
    results: list[_R] = field(default_factory=list)
    reached: set[str] = field(default_factory=set)
    record_error: str | None = None

    def undo_one(self, index: int, entry: _T) -> None:
        """Undo track *index* and record it; a failed record is kept, never raised.

        Called with the interrupt deferred, so a record that fails behind a held Ctrl-C is
        caught here, where the interrupt raised as the hold ends cannot replace it.
        """
        result = _undo_track(self.album, self.run_dir, entry, self.hooks)
        self.results.append(result)
        self.reached.add(self.hooks.track_path(entry))
        if not _should_record(self.hooks, entry, result):
            return
        updated = self.hooks.record_result(self.manifest, index, result)
        if all(self.hooks.is_track_undone(t) for t in self.hooks.tracks(updated)):
            updated = self.hooks.mark_run_undone(updated)
        try:
            self.hooks.write_manifest(self.run_dir, updated)
        except RECORD_ERRORS as error:
            self.record_error = (
                f"could not record the undo in {spell_unsafe(str(self.run_dir))}: "
                f"{spell_unsafe(str(error))}"
            )
        else:
            self.manifest = updated


def _undo_selected(
    progress: _UndoProgress[_M, _T, _R], selected: frozenset[str]
) -> bool:
    """Undo each selected track in manifest order; True when a Ctrl-C stopped it.

    Each track's restore and its record run as one held write: a Ctrl-C waits for both,
    so no track is left half-saved and no displaced copy goes unrecorded. A record that
    cannot be written stops the undo at that track.
    """
    try:
        for index, entry in enumerate(progress.hooks.tracks(progress.manifest)):
            if progress.hooks.track_path(entry) not in selected:
                continue
            with deferred_interrupt():
                progress.undo_one(index, entry)
            if progress.record_error is not None:
                return False
    except KeyboardInterrupt:
        return True
    return False


def run_undo_loop(
    album: Path,
    run_dir: Path,
    manifest: _M,
    *,
    run_id: str,
    hooks: UndoHooks[_M, _T, _R],
    track: str | None = None,
) -> UndoLoopReport[_M, _R]:
    """Restore *album*, or its *track*, from the run in *run_dir*, whose *manifest* it is.

    Raise `TrackNotInRunError`, before any track changes, when *track* is not listed in
    *manifest*. Each track's restore and incremental manifest update run under
    `deferred_interrupt()`. When the manifest cannot be written (`RECORD_ERRORS`), undo
    stops at once and returns every track reached with *record_error* set. When every
    track in the manifest is undone, `hooks.mark_run_undone` is applied before writing the
    manifest and *all_undone* is True. The caller holds the album lock.
    """
    entries = hooks.tracks(manifest)
    selected = select_tracks(entries, hooks.track_path, track, run_id)
    progress = _UndoProgress(album, run_dir, manifest, hooks)
    interrupted = _undo_selected(progress, selected)
    not_reached = tuple(
        hooks.track_path(entry)
        for entry in entries
        if interrupted
        and hooks.track_path(entry) in selected
        and hooks.track_path(entry) not in progress.reached
    )
    results = tuple(progress.results)
    has_errors = any(hooks.is_error_result(result) for result in results)
    all_undone = progress.record_error is None and all(
        hooks.is_track_undone(entry) for entry in hooks.tracks(progress.manifest)
    )
    return UndoLoopReport(
        manifest=progress.manifest,
        results=results,
        record_error=progress.record_error,
        interrupted=interrupted,
        has_errors=has_errors,
        all_undone=all_undone,
        not_reached=not_reached,
    )
