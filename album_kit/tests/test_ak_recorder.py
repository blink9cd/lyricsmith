"""Tests for `ak_recorder`: per-track manifest recording, progress, and interrupts.

Exercises `record_line` and `RunRecorder` across normal runs, `finalize_manifest`,
`track_path` formatting, `is_recorded` / default `recorded`, `RECORD_ERRORS`,
deferred `KeyboardInterrupt` (both standalone and paired with a write failure), and
lost-report `OSError` translation to `ReportNotWrittenError`.
"""

from __future__ import annotations

import os
import signal
import sys
import tempfile
import unittest
from dataclasses import dataclass, replace
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_errors  # noqa: E402 - import follows the sys.path bootstrap above
import ak_exit  # noqa: E402 - import follows the sys.path bootstrap above
import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above
import ak_recorder  # noqa: E402 - import follows the sys.path bootstrap above

_LAYOUT = ak_layout.ToolLayout(
    tool_name="sample_tool",
    run_folder_name=".sample_tool",
    is_track_name=lambda name: name.lower().endswith(".flac"),
)


@dataclass(frozen=True)
class _FakeTrack:
    """Minimal manifest track entry for recorder tests."""

    path: str
    after: str | None = None


@dataclass(frozen=True)
class _FakeManifest:
    """Minimal manifest record for recorder tests."""

    run_id: str
    tracks: tuple[_FakeTrack, ...]
    state: str = "backed_up"
    stamped: int = 0


def _record_outcome(manifest: _FakeManifest, index: int, outcome: str) -> _FakeManifest:
    """Return *manifest* with track *index*'s outcome set to *outcome*."""
    tracks = list(manifest.tracks)
    tracks[index] = replace(tracks[index], after=outcome)
    return replace(manifest, tracks=tuple(tracks))


def _mark_complete(manifest: _FakeManifest) -> _FakeManifest:
    """Return *manifest* marked complete."""
    return replace(manifest, state="complete")


class RecordLineTest(unittest.TestCase):
    """`record_line` uses `ToolLayout.run_folder_name` and the run id."""

    def test_record_line_formats_layout_folder_and_run_id(self) -> None:
        self.assertEqual(
            ak_recorder.record_line(_LAYOUT, "20260101-120000"),
            "backup: .sample_tool/20260101-120000/",
        )


class RunRecorderTest(unittest.TestCase):
    """`RunRecorder` writes manifests atomically, reports progress, and handles errors."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.run_dir = Path(self._tempdir.name).resolve() / ".sample_tool" / "r1"
        self.run_dir.mkdir(parents=True)
        self.manifest = _FakeManifest(
            run_id="r1",
            tracks=(_FakeTrack("01.flac"), _FakeTrack("02\x1b[31m.flac")),
        )
        self.written: list[tuple[Path, _FakeManifest]] = []
        self.progress_lines: list[str] = []
        self.stdout_lines: list[str] = []

    def _make_recorder(
        self,
        *,
        write_manifest: object = None,
        progress: object = None,
        progress_out: object = None,
        finalize_manifest: object = None,
        track_path: object = None,
        is_recorded: object = None,
    ) -> ak_recorder.RunRecorder[_FakeManifest, str]:
        writer = (
            write_manifest
            if callable(write_manifest)
            else lambda d, m: self.written.append((d, m))
        )
        prog = progress if callable(progress) else self.progress_lines.append
        return ak_recorder.RunRecorder(
            run_dir=self.run_dir,
            layout=_LAYOUT,
            manifest=self.manifest,
            write_manifest=writer,
            record_outcome=_record_outcome,
            mark_complete=_mark_complete,
            describe_outcome=lambda outcome: f"status={outcome}",
            track_count=len(self.manifest.tracks),
            run_id=self.manifest.run_id,
            progress=prog,
            finalize_manifest=finalize_manifest
            if callable(finalize_manifest)
            else None,
            progress_out=progress_out if callable(progress_out) else None,
            track_path=track_path if callable(track_path) else None,
            is_recorded=is_recorded if callable(is_recorded) else None,
        )

    def test_announce_record_noop_without_progress_out(self) -> None:
        recorder = self._make_recorder(progress_out=None)
        recorder.announce_record()
        self.assertEqual(self.stdout_lines, [])

    def test_announce_record_emits_record_line_and_wraps_oserror(self) -> None:
        recorder = self._make_recorder(progress_out=self.stdout_lines.append)
        recorder.announce_record()
        self.assertEqual(self.stdout_lines, ["backup: .sample_tool/r1/"])

        def broken(_line: str) -> None:
            raise BrokenPipeError("pipe closed")

        failing = self._make_recorder(progress_out=broken)
        with self.assertRaises(ak_exit.ReportNotWrittenError):
            failing.announce_record()

    def test_record_and_complete_default_format_and_recorded(self) -> None:
        recorder = self._make_recorder(progress_out=self.stdout_lines.append)
        self.assertFalse(recorder.recorded(0, "ok"))

        stop = recorder.record(0, "ok")
        self.assertFalse(stop)
        self.assertTrue(recorder.recorded(0, "ok"))
        self.assertFalse(recorder.recorded(0, "other"))
        self.assertEqual(self.progress_lines, ["track 1 of 2: status=ok"])
        self.assertEqual(self.stdout_lines, ["track 1 of 2"])

        stop = recorder.record(1, "done")
        self.assertFalse(stop)
        self.assertEqual(
            self.progress_lines,
            ["track 1 of 2: status=ok", "track 2 of 2: status=done"],
        )
        self.assertEqual(self.stdout_lines, ["track 1 of 2", "track 2 of 2"])

        recorder.complete()
        self.assertEqual(recorder.manifest.state, "complete")
        self.assertEqual(len(self.written), 3)
        self.assertEqual(self.written[-1][1].state, "complete")
        self.assertFalse(recorder.interrupted)
        self.assertIsNone(recorder.record_error)

    def test_record_with_track_path_and_is_recorded_and_finalize(self) -> None:
        stamps = 0

        def stamp(manifest: _FakeManifest) -> _FakeManifest:
            nonlocal stamps
            stamps += 1
            return replace(manifest, stamped=stamps)

        recorder = self._make_recorder(
            finalize_manifest=stamp,
            track_path=lambda m, i: m.tracks[i].path,
            is_recorded=lambda m, i, o: m.tracks[i].after == o,
        )
        self.assertFalse(recorder.recorded(1, "written"))
        self.assertFalse(recorder.record(1, "written"))
        self.assertTrue(recorder.recorded(1, "written"))
        # Control characters in track path are escaped via spell_unsafe.
        self.assertEqual(
            self.progress_lines,
            ["[2/2] 02\\x1b[31m.flac: status=written"],
        )
        self.assertEqual(recorder.manifest.stamped, 1)

        recorder.complete()
        self.assertEqual(recorder.manifest.state, "complete")
        self.assertEqual(recorder.manifest.stamped, 2)

    def test_record_captures_oserror_and_readback_error_and_skips_progress(
        self,
    ) -> None:
        for exc in (OSError("disk full"), ak_errors.ReadBackError("mismatch")):
            with self.subTest(exc=type(exc).__name__):
                self.progress_lines.clear()

                def fail_write(
                    _dir: Path, _manifest: _FakeManifest, err: Exception = exc
                ) -> None:
                    raise err

                recorder = self._make_recorder(write_manifest=fail_write)
                stop = recorder.record(0, "ok")
                self.assertTrue(stop)
                self.assertFalse(recorder.interrupted)
                self.assertIsNotNone(recorder.record_error)
                assert recorder.record_error is not None
                self.assertIn(str(self.run_dir), recorder.record_error)
                self.assertEqual(self.progress_lines, [])

    def test_record_defers_interrupt_and_sends_progress_after_write(self) -> None:
        def write_with_sigint(run_dir: Path, manifest: _FakeManifest) -> None:
            os.kill(os.getpid(), signal.SIGINT)
            self.written.append((run_dir, manifest))

        recorder = self._make_recorder(write_manifest=write_with_sigint)
        stop = recorder.record(0, "ok")
        self.assertTrue(stop)
        self.assertTrue(recorder.interrupted)
        self.assertIsNone(recorder.record_error)
        self.assertEqual(len(self.written), 1)
        self.assertEqual(self.progress_lines, ["track 1 of 2: status=ok"])

    def test_record_keeps_record_error_when_write_fails_during_deferred_sigint(
        self,
    ) -> None:
        def write_fail_with_sigint(_dir: Path, _manifest: _FakeManifest) -> None:
            os.kill(os.getpid(), signal.SIGINT)
            raise OSError("write failed under sigint")

        recorder = self._make_recorder(write_manifest=write_fail_with_sigint)
        stop = recorder.record(0, "ok")
        self.assertTrue(stop)
        self.assertTrue(recorder.interrupted)
        self.assertIsNotNone(recorder.record_error)
        assert recorder.record_error is not None
        self.assertIn("write failed under sigint", recorder.record_error)
        self.assertEqual(self.progress_lines, [])

    def test_progress_oserror_raises_report_not_written(self) -> None:
        def broken_progress(_line: str) -> None:
            raise BrokenPipeError("stderr closed")

        recorder = self._make_recorder(progress=broken_progress)
        with self.assertRaises(ak_exit.ReportNotWrittenError):
            recorder.record(0, "ok")
        self.assertIsNone(recorder.record_error)

        def broken_stdout(_line: str) -> None:
            raise BrokenPipeError("stdout closed")

        recorder2 = self._make_recorder(progress_out=broken_stdout)
        with self.assertRaises(ak_exit.ReportNotWrittenError):
            recorder2.record(0, "ok")
        self.assertIsNone(recorder2.record_error)

    def test_announce_record_escapes_control_chars(self) -> None:
        out: list[str] = []
        recorder = self._make_recorder(progress_out=out.append)
        recorder.run_id = "20261001T000000Z\x1b[31m"
        recorder.announce_record()
        self.assertEqual(len(out), 1)
        self.assertNotIn("\x1b", out[0])
        self.assertIn(r"\x1b[31m", out[0])


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
