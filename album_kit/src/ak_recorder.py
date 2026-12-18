"""A run's record as it stands: the manifest rewritten after each track, and why it stopped.

`RunRecorder` holds the manifest a run is filling in. Each finished track's outcome goes
into it and the whole manifest is written at once, with Ctrl-C held for the write, so a
run that stops part-way still records what it changed; the progress line for the track
follows the write, and then, when *progress_out* is given, the track's count,
``track <n> of <total>``. A write that fails, or does not read back as written, ends the
run: the manifest is undo's record, so no further track may change. With *progress_out*,
`announce_record` first sends ``backup: <run_folder_name>/<run_id>/`` once the backup has
written it and before any track, so a reader can follow the record as the run fills it in.
Nothing here prints: progress, the record's line and the count go to callbacks, and a line
either cannot send ends the run as a lost report.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Generic, TypeVar

from ak_album import deferred_interrupt
from ak_exit import report_not_written
from ak_files import RECORD_ERRORS
from ak_layout import ToolLayout

# Resolve sibling stdio_utf8 library relative to this module.
_STDIO_UTF8_DIR = str(Path(__file__).resolve().parents[2] / "stdio_utf8")
if _STDIO_UTF8_DIR not in sys.path:  # pragma: no cover - import-time path bootstrap
    sys.path.insert(0, _STDIO_UTF8_DIR)
from stdio_utf8 import spell_unsafe  # noqa: E402 - follows sibling stdio_utf8 bootstrap

_M = TypeVar("_M")
_O = TypeVar("_O")


def record_line(layout: ToolLayout, run_id: str) -> str:
    """The line naming run *run_id*'s record folder under *layout*."""
    return f"backup: {layout.run_folder_name}/{run_id}/"


@dataclass
class RunRecorder(Generic[_M, _O]):
    """The run's manifest as it stands, written after each track, and why it stopped.

    *finalize_manifest*, when given, transforms the manifest before every write (both
    `record` and `complete`), so run-level provider or retry state is always captured even
    when a run stops part-way. *progress_out*, when given, receives the record's line
    (`announce_record`) and then each recorded track's count once its progress line is
    sent. *track_path*, when given, switches the progress line to the
    ``[<n>/<total>] <path>: <description>`` form; otherwise it uses
    ``track <n> of <total>: <description>``. *is_recorded*, when given, checks whether the
    manifest already holds an outcome for a track index.
    """

    run_dir: Path
    layout: ToolLayout
    manifest: _M
    write_manifest: Callable[[Path, _M], None]
    record_outcome: Callable[[_M, int, _O], _M]
    mark_complete: Callable[[_M], _M]
    describe_outcome: Callable[[_O], str]
    track_count: int
    run_id: str
    progress: Callable[[str], None]
    interrupted: bool = False
    record_error: str | None = None
    finalize_manifest: Callable[[_M], _M] | None = None
    progress_out: Callable[[str], None] | None = None
    track_path: Callable[[_M, int], str] | None = None
    is_recorded: Callable[[_M, int, _O], bool] | None = None
    _outcomes: dict[int, _O] = field(default_factory=dict, init=False, repr=False)

    def announce_record(self) -> None:
        """Send the record's line to *progress_out*, when given; call it before any track.

        The backup has already written the record, so the line names a folder that
        exists. A line that cannot be sent ends the run as a lost report.
        """
        if self.progress_out is None:
            return
        try:
            self.progress_out(record_line(self.layout, self.run_id))
        except OSError as error:
            raise report_not_written(error) from error

    def record(self, index: int, outcome: _O) -> bool:
        """Record track *index*'s *outcome* and report it; True when the run must stop.

        The update and the write run with the interrupt deferred, so an interrupt
        honored as they end still finds the outcome on disk; the progress line follows.
        """
        updated = self.record_outcome(self.manifest, index, outcome)
        verdict = self.describe_outcome(outcome)
        count = f"track {index + 1} of {self.track_count}"
        if self.track_path is not None:
            path = self.track_path(updated, index)
            line = spell_unsafe(f"[{index + 1}/{self.track_count}] {path}: {verdict}")
        else:
            line = spell_unsafe(f"{count}: {verdict}")
        return self._write(updated, (line, count), (index, outcome))

    def complete(self) -> None:
        """Mark the run complete, every track recorded."""
        self._write(self.mark_complete(self.manifest), None, None)

    def recorded(self, index: int, outcome: _O) -> bool:
        """True when track *index*'s record already holds *outcome*."""
        if self.is_recorded is not None:
            return self.is_recorded(self.manifest, index, outcome)
        return index in self._outcomes and self._outcomes[index] == outcome

    def _write(
        self,
        manifest: _M,
        report: tuple[str, str] | None,
        recorded_entry: tuple[int, _O] | None,
    ) -> bool:
        """Write *manifest*, then send *report*; True when an interrupt or failed record hit.

        A failed record is an OS error, or a write that does not read back; its report is
        not sent. A line that cannot be sent raises `ak_exit.ReportNotWrittenError`. A
        write that fails while a Ctrl-C is held surfaces as the interrupt with the failure
        as its context: both are kept, the failure as the reason the run could not be
        recorded.
        """
        if self.finalize_manifest is not None:
            manifest = self.finalize_manifest(manifest)
        try:
            with deferred_interrupt():
                self.manifest = manifest
                if recorded_entry is not None:
                    self._outcomes[recorded_entry[0]] = recorded_entry[1]
                self.write_manifest(self.run_dir, manifest)
        except KeyboardInterrupt as interrupt:
            self.interrupted = True
            if isinstance(interrupt.__context__, RECORD_ERRORS):
                self._failed(interrupt.__context__)
        except RECORD_ERRORS as error:
            self._failed(error)
        if report is not None and self.record_error is None:
            self._send(*report)
        return self.interrupted or self.record_error is not None

    def _send(self, line: str, count: str) -> None:
        """Send *line*, then *count* when *progress_out* is given.

        Outside the record's error scope: the track is already recorded, so an `OSError`
        here is a lost report, never a manifest that could not be written.
        """
        try:
            self.progress(line)
            if self.progress_out is not None:
                self.progress_out(count)
        except OSError as error:
            raise report_not_written(error) from error

    def _failed(self, error: Exception) -> None:
        """Keep why the manifest could not be written."""
        self.record_error = f"could not record the run in {self.run_dir}: {error}"
