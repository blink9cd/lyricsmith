"""A run's record as it stands: the manifest rewritten after each track, and why it stopped.

Delegates to `ak_recorder.RunRecorder` and `ak_recorder.record_line` with
`LYRICSMITH_LAYOUT` bound while preserving lyricsmith's `RunRecorder` interface,
`[n/total] <path>: <verdict>` progress lines, and provider/retry finalization.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
import ak_recorder
from lyrics_outcomes import describe_outcome
from lyrics_provider_states import CoolingState
from lyrics_records import Manifest, RunState, TrackOutcome
from lyrics_retried import RetriedCounts
from lyrics_run_folders import LYRICSMITH_LAYOUT
from lyrics_stages import Stages
from stdio_utf8 import spell_unsafe as spell_unsafe


def record_line(run_id: str) -> str:
    """The line naming run *run_id*'s record folder, as the summary's backup line opens."""
    return ak_recorder.record_line(LYRICSMITH_LAYOUT, run_id)


def _record_outcome(manifest: Manifest, index: int, outcome: TrackOutcome) -> Manifest:
    """Return *manifest* with track *index*'s outcome recorded."""
    tracks = list(manifest.tracks)
    tracks[index] = dataclasses.replace(tracks[index], after=outcome)
    return dataclasses.replace(manifest, tracks=tuple(tracks))


def _mark_complete(manifest: Manifest) -> Manifest:
    """Return *manifest* marked complete."""
    return dataclasses.replace(manifest, state=RunState.COMPLETE)


def _track_path(manifest: Manifest, index: int) -> str:
    """Return track *index*'s album-relative path."""
    return manifest.tracks[index].path


def _is_recorded(manifest: Manifest, index: int, outcome: TrackOutcome) -> bool:
    """True when track *index*'s record already holds *outcome*."""
    return manifest.tracks[index].after == outcome


def _describe(outcome: TrackOutcome) -> str:
    """Look up `describe_outcome` dynamically so tests may patch it on this module."""
    return describe_outcome(outcome)


class RunRecorder:
    """The run's manifest as it stands, written after each track, and why it stopped.

    *youtube_music*, *tekstowo*, and *retried*, when given, are read before every write
    so run-level provider stops and retries are always recorded even if a run stops
    part-way. *progress_out*, when given, receives `backup: .lyricsmith/<run-id>/` and
    each track's count line.
    """

    def __init__(
        self,
        run_dir: Path,
        manifest: Manifest,
        stages: Stages,
        progress: Callable[[str], None],
        interrupted: bool = False,
        record_error: str | None = None,
        youtube_music: Callable[[], CoolingState] | None = None,
        tekstowo: Callable[[], CoolingState] | None = None,
        retried: Callable[[], RetriedCounts] | None = None,
        progress_out: Callable[[str], None] | None = None,
    ) -> None:
        """Bind the underlying `ak_recorder.RunRecorder`."""
        self.run_dir = run_dir
        self.stages = stages
        self.progress = progress
        self.youtube_music = youtube_music
        self.tekstowo = tekstowo
        self.retried = retried
        self.progress_out = progress_out
        self._inner: ak_recorder.RunRecorder[Manifest, TrackOutcome] = (
            ak_recorder.RunRecorder(
                run_dir=run_dir,
                layout=LYRICSMITH_LAYOUT,
                manifest=manifest,
                write_manifest=stages.write_manifest,
                record_outcome=_record_outcome,
                mark_complete=_mark_complete,
                describe_outcome=_describe,
                track_count=len(manifest.tracks),
                run_id=manifest.run_id,
                progress=progress,
                interrupted=interrupted,
                record_error=record_error,
                finalize_manifest=self._finalize_manifest,
                progress_out=progress_out,
                track_path=_track_path,
                is_recorded=_is_recorded,
            )
        )

    @property
    def manifest(self) -> Manifest:
        """The latest manifest held by the recorder."""
        return self._inner.manifest

    @property
    def interrupted(self) -> bool:
        """Whether Ctrl-C stopped the run."""
        return self._inner.interrupted

    @interrupted.setter
    def interrupted(self, value: bool) -> None:
        self._inner.interrupted = value

    @property
    def record_error(self) -> str | None:
        """Why the manifest could not be written, or None."""
        return self._inner.record_error

    def _finalize_manifest(self, manifest: Manifest) -> Manifest:
        """Attach current provider cooling states and retry counts before writing."""
        if self.youtube_music is not None:
            manifest = dataclasses.replace(manifest, youtube_music=self.youtube_music())
        if self.tekstowo is not None:
            manifest = dataclasses.replace(manifest, tekstowo=self.tekstowo())
        if self.retried is not None:
            manifest = dataclasses.replace(manifest, retried=self.retried())
        return manifest

    def announce_record(self) -> None:
        """Send the record's line to *progress_out*, when given; call it before any track."""
        self._inner.announce_record()

    def record(self, index: int, outcome: TrackOutcome) -> bool:
        """Record track *index*'s *outcome* and report it; True when the run must stop."""
        return self._inner.record(index, outcome)

    def complete(self) -> None:
        """Mark the run complete, every track recorded."""
        self._inner.complete()

    def recorded(self, index: int, outcome: TrackOutcome) -> bool:
        """True when track *index*'s record already holds *outcome*."""
        return self._inner.recorded(index, outcome)
