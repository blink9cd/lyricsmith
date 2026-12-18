"""Undo: put an album, or one track, back as a run's backup found it.

Delegates the generic undo loop, track selection, refusal guards, deferred-interrupt
handling, and incremental manifest writes to `ak_undo.run_undo_loop`, while keeping
lyricsmith-specific frame/sidecar restoration (`lyrics_undo_restore._restore_track`)
and `UndoReport` construction. The caller holds the album lock, and nothing here prints.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path, PurePosixPath

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
import ak_undo
import lyrics_manifest
from ak_undo import UNDO_DIR as UNDO_DIR
from ak_undo import TrackRefusedError as TrackRefusedError
from lyrics_records import (
    ErrorStage,
    Manifest,
    ManifestTrack,
    RunState,
    StageError,
    UndoReport,
    UndoStatus,
    UndoTrackResult,
)
from lyrics_stages import UndoRun
from lyrics_undo_restore import _recorded_hashes, _restore_track, _SetAside

#: Refusal seam kept for tests that patch `_track_refusal` on this module.
_track_refusal = ak_undo.track_refusal


def _stage_error(error: Exception) -> StageError:
    """Format *error* as a `StageError` at `ErrorStage.UNDO`."""
    name = type(error).__name__
    return StageError(ErrorStage.UNDO, name, str(error) or name)


def _restore_one(album: Path, run_dir: Path, track: ManifestTrack) -> UndoTrackResult:
    """Restore one track's frames and sidecars, preserving any displaced copies on error."""
    assert track.before is not None  # guaranteed by UndoHooks.skip_restore
    mp3 = album / track.path
    undo_folder = (
        PurePosixPath(UNDO_DIR) / PurePosixPath(track.path).parent
    ).as_posix()
    aside = _SetAside(run_dir, undo_folder, _recorded_hashes(track))
    status, failure = UndoStatus.UNDONE, None
    try:
        if _track_refusal is not ak_undo.track_refusal:
            _track_refusal(album, mp3, track.path)
        if not _restore_track(mp3, run_dir, track, track.before, aside):
            status = UndoStatus.UNCHANGED
    except Exception as error:
        status = UndoStatus.ERROR
        failure = _stage_error(error)
    copies = tuple(path.relative_to(album).as_posix() for path in aside.copies)
    return UndoTrackResult(track.path, status, failure, copies, aside.mp3_saved)


def _already_undone(track: ManifestTrack) -> UndoTrackResult:
    """Build the no-op result for an already-undone or unbacked-up track."""
    return UndoTrackResult(track.path, UndoStatus.ALREADY_UNDONE)


def _error_result(track: ManifestTrack, error: Exception) -> UndoTrackResult:
    """Build an error result for a track refused before restoration began."""
    return UndoTrackResult(track.path, UndoStatus.ERROR, _stage_error(error))


def _is_error(result: UndoTrackResult) -> bool:
    """Whether *result* failed."""
    return result.status is UndoStatus.ERROR


def _recorded(manifest: Manifest, index: int, result: UndoTrackResult) -> Manifest:
    """*manifest* with track *index*'s undo recorded."""
    tracks = list(manifest.tracks)
    entry = tracks[index]
    tracks[index] = dataclasses.replace(
        entry,
        undone=result.status is not UndoStatus.ERROR,
        displaced=entry.displaced + result.displaced,
    )
    return dataclasses.replace(manifest, tracks=tuple(tracks))


def _mark_undone(manifest: Manifest) -> Manifest:
    """Return *manifest* marked `RunState.UNDONE`."""
    return dataclasses.replace(manifest, state=RunState.UNDONE)


def _changes_record(entry: ManifestTrack, result: UndoTrackResult) -> bool:
    """True when *result* is something *entry*'s record does not hold yet."""
    newly_undone = result.status is not UndoStatus.ERROR and not entry.undone
    return newly_undone or bool(result.displaced)


def _write_manifest(run_dir: Path, manifest: Manifest) -> None:
    """Write *manifest* through `lyrics_manifest` so test patches on it apply."""
    lyrics_manifest.write_manifest(run_dir, manifest)


_HOOKS: ak_undo.UndoHooks[Manifest, ManifestTrack, UndoTrackResult] = ak_undo.UndoHooks(
    tracks=lambda m: m.tracks,
    track_path=lambda t: t.path,
    is_track_undone=lambda t: t.undone,
    restore_track=_restore_one,
    already_undone_result=_already_undone,
    error_result=_error_result,
    is_error_result=_is_error,
    record_result=_recorded,
    mark_run_undone=_mark_undone,
    write_manifest=_write_manifest,
    skip_restore=lambda t: t.before is None,
    changes_record=_changes_record,
)


def undo_run(
    album: Path,
    run_dir: Path,
    manifest: Manifest,
    *,
    newest: bool,
    track: str | None,
) -> UndoReport:
    """Restore *album*, or its *track*, from the run in *run_dir*, whose *manifest* it is.

    Delegates to `ak_undo.run_undo_loop` and adapts its `UndoLoopReport` into a
    lyricsmith `UndoReport`. The caller holds the album lock.
    """
    report = ak_undo.run_undo_loop(
        album,
        run_dir,
        manifest,
        run_id=manifest.run_id,
        hooks=_HOOKS,
        track=track,
    )
    return UndoReport(
        manifest.run_id,
        newest,
        report.results,
        report.record_error,
        report.interrupted,
        report.not_reached,
    )


#: Bound to its protocol, so the type checker holds the signature.
STAGE: UndoRun = undo_run
