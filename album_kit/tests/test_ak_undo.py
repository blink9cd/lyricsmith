"""Tests for `ak_undo`: track selection, refusal guards, deferred interrupts, and reporting.

Exercises `UNDO_DIR`, `TrackRefusedError`, `track_refusal`, `select_tracks`,
`UndoHooks`, `UndoLoopReport`, and `run_undo_loop` across normal undo, `--track`
selection, already-undone and skipped tracks, missing/symlink/non-regular/outside-album
refusals, restore errors, custom `changes_record`, manifest write failures, and
deferred `KeyboardInterrupt`.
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
import ak_undo  # noqa: E402 - import follows the sys.path bootstrap above


@dataclass(frozen=True)
class _FakeTrack:
    """Minimal manifest track entry for undo tests."""

    path: str
    undone: bool = False
    has_backup: bool = True
    displaced: tuple[str, ...] = ()


@dataclass(frozen=True)
class _FakeManifest:
    """Minimal manifest record for undo tests."""

    run_id: str
    tracks: tuple[_FakeTrack, ...]
    state: str = "complete"


@dataclass(frozen=True)
class _FakeResult:
    """Minimal per-track undo result for undo tests."""

    path: str
    status: str
    error: str | None = None
    displaced: tuple[str, ...] = ()


class UndoConstantsAndRefusalTest(unittest.TestCase):
    """`UNDO_DIR`, `TrackRefusedError`, `track_refusal`, and `select_tracks`."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tmp = Path(self._tempdir.name).resolve()
        self.album = self.tmp / "album"
        self.album.mkdir()

    def test_constants_and_error_hierarchy(self) -> None:
        self.assertEqual(ak_undo.UNDO_DIR, "undo")
        self.assertTrue(issubclass(ak_undo.TrackRefusedError, ak_errors.AlbumKitError))

    def test_track_refusal_accepts_regular_file_and_refuses_hazards(self) -> None:
        good = self.album / "01.flac"
        good.write_bytes(b"audio")
        self.assertIsNone(ak_undo.track_refusal(self.album, good, "01.flac"))

        missing = self.album / "missing.flac"
        self.assertEqual(
            ak_undo.track_refusal(self.album, missing, "missing.flac"),
            "missing.flac is missing from the album",
        )

        folder = self.album / "dir.flac"
        folder.mkdir()
        self.assertEqual(
            ak_undo.track_refusal(self.album, folder, "dir.flac"),
            "dir.flac is not a regular file; left as it is",
        )

        hardlinked = self.album / "hard.flac"
        hardlinked.write_bytes(b"audio")
        os.link(hardlinked, self.tmp / "other_hard.flac")
        self.assertEqual(
            ak_undo.track_refusal(self.album, hardlinked, "hard.flac"),
            "hard.flac has multiple hard links; left as it is",
        )

        # Control characters in relpath are escaped in refusal messages.
        self.assertEqual(
            ak_undo.track_refusal(self.album, self.album / "absent.flac", "x\x1b[31m"),
            r"x\x1b[31m is missing from the album",
        )

        outside_file = self.tmp / "outside.flac"
        outside_file.write_bytes(b"ext")
        sym = self.album / "link.flac"
        os.symlink(outside_file, sym)
        self.assertEqual(
            ak_undo.track_refusal(self.album, sym, "link.flac"),
            "link.flac is a symbolic link; left as it is",
        )

        outside_dir = self.tmp / "outside_dir"
        outside_dir.mkdir()
        (outside_dir / "escaped.flac").write_bytes(b"ext")
        linked_dir = self.album / "sub"
        os.symlink(outside_dir, linked_dir)
        escaped = linked_dir / "escaped.flac"
        self.assertEqual(
            ak_undo.track_refusal(self.album, escaped, "sub/escaped.flac"),
            "sub/escaped.flac resolves outside the album; left as it is",
        )

    def test_select_tracks_all_single_and_missing(self) -> None:
        tracks = (_FakeTrack("01.flac"), _FakeTrack("02.flac"))
        self.assertEqual(
            ak_undo.select_tracks(tracks, lambda t: t.path, None, "r1"),
            frozenset({"01.flac", "02.flac"}),
        )
        self.assertEqual(
            ak_undo.select_tracks(tracks, lambda t: t.path, "02.flac", "r1"),
            frozenset({"02.flac"}),
        )
        with self.assertRaisesRegex(
            ak_errors.TrackNotInRunError, "99.flac is not a track of run r1"
        ):
            ak_undo.select_tracks(tracks, lambda t: t.path, "99.flac", "r1")

    def test_undo_loop_pins_target_identity_during_restore(self) -> None:
        track = self.album / "01.flac"
        track.write_bytes(b"original")
        stand_in = self.tmp / "stand_in.flac"
        stand_in.write_bytes(b"swapped")
        run_dir = self.tmp / "run"
        run_dir.mkdir()
        manifest = _FakeManifest("r1", (_FakeTrack("01.flac"),))

        import ak_files

        def _restore_after_swap(
            album: Path, _run_dir: Path, entry: _FakeTrack
        ) -> _FakeResult:
            os.replace(stand_in, album / entry.path)
            with ak_files.open_regular(album / entry.path, "rb"):
                pass  # pragma: no cover - pinned open must refuse before returning
            return _FakeResult(entry.path, "undone")  # pragma: no cover - unreachable

        hooks: ak_undo.UndoHooks[_FakeManifest, _FakeTrack, _FakeResult] = (
            ak_undo.UndoHooks(
                tracks=lambda m: m.tracks,
                track_path=lambda t: t.path,
                is_track_undone=lambda t: t.undone,
                restore_track=_restore_after_swap,
                already_undone_result=lambda t: _FakeResult(t.path, "already"),
                error_result=lambda t, err: _FakeResult(t.path, "error", str(err)),
                is_error_result=lambda r: r.error is not None,
                record_result=lambda m, i, _r: m,
                mark_run_undone=lambda m: m,
                write_manifest=lambda _d, _m: None,
            )
        )
        report = ak_undo.run_undo_loop(
            self.album, run_dir, manifest, run_id="r1", hooks=hooks
        )
        self.assertTrue(report.has_errors)
        self.assertEqual(len(report.results), 1)
        self.assertIn("changed before undo", report.results[0].error or "")


class RunUndoLoopTest(unittest.TestCase):
    """`run_undo_loop` restores tracks, records incrementally, and handles failures."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tmp = Path(self._tempdir.name).resolve()
        self.album = self.tmp / "album"
        self.album.mkdir()
        self.run_dir = self.album / ".sample_tool" / "r1"
        self.run_dir.mkdir(parents=True)
        for name in ("01.flac", "02.flac", "03.flac"):
            (self.album / name).write_bytes(b"data")
        self.written: list[_FakeManifest] = []
        self.restored: list[str] = []

    def _make_hooks(
        self,
        *,
        restore_track: object = None,
        write_manifest: object = None,
        skip_restore: object = None,
        changes_record: object = None,
    ) -> ak_undo.UndoHooks[_FakeManifest, _FakeTrack, _FakeResult]:
        def default_restore(
            _album: Path, _run_dir: Path, track: _FakeTrack
        ) -> _FakeResult:
            self.restored.append(track.path)
            return _FakeResult(track.path, "undone")

        def record_result(
            manifest: _FakeManifest, index: int, result: _FakeResult
        ) -> _FakeManifest:
            tracks = list(manifest.tracks)
            entry = tracks[index]
            tracks[index] = replace(
                entry,
                undone=result.status != "error",
                displaced=entry.displaced + result.displaced,
            )
            return replace(manifest, tracks=tuple(tracks))

        return ak_undo.UndoHooks(
            tracks=lambda m: m.tracks,
            track_path=lambda t: t.path,
            is_track_undone=lambda t: t.undone,
            restore_track=restore_track if callable(restore_track) else default_restore,
            already_undone_result=lambda t: _FakeResult(t.path, "already_undone"),
            error_result=lambda t, err: _FakeResult(t.path, "error", str(err)),
            is_error_result=lambda r: r.status == "error",
            record_result=record_result,
            mark_run_undone=lambda m: replace(m, state="undone"),
            write_manifest=(
                write_manifest
                if callable(write_manifest)
                else lambda _d, m: self.written.append(m)
            ),
            skip_restore=skip_restore if callable(skip_restore) else None,
            changes_record=changes_record if callable(changes_record) else None,
        )

    def test_full_undo_marks_all_tracks_and_run_undone(self) -> None:
        manifest = _FakeManifest("r1", (_FakeTrack("01.flac"), _FakeTrack("02.flac")))
        report = ak_undo.run_undo_loop(
            self.album, self.run_dir, manifest, run_id="r1", hooks=self._make_hooks()
        )
        self.assertEqual(self.restored, ["01.flac", "02.flac"])
        self.assertEqual(len(self.written), 2)
        self.assertEqual(self.written[0].state, "complete")
        self.assertEqual(self.written[1].state, "undone")
        self.assertEqual(report.manifest.state, "undone")
        self.assertTrue(report.all_undone)
        self.assertFalse(report.has_errors)
        self.assertFalse(report.interrupted)
        self.assertIsNone(report.record_error)
        self.assertEqual(report.not_reached, ())

    def test_single_track_selection_and_invalid_track(self) -> None:
        manifest = _FakeManifest("r1", (_FakeTrack("01.flac"), _FakeTrack("02.flac")))
        report = ak_undo.run_undo_loop(
            self.album,
            self.run_dir,
            manifest,
            run_id="r1",
            hooks=self._make_hooks(),
            track="02.flac",
        )
        self.assertEqual(self.restored, ["02.flac"])
        self.assertEqual([r.path for r in report.results], ["02.flac"])
        self.assertFalse(report.all_undone)
        self.assertEqual(report.manifest.state, "complete")

        with self.assertRaises(ak_errors.TrackNotInRunError):
            ak_undo.run_undo_loop(
                self.album,
                self.run_dir,
                manifest,
                run_id="r1",
                hooks=self._make_hooks(),
                track="nope.flac",
            )

    def test_already_undone_and_skip_restore_tracks(self) -> None:
        manifest = _FakeManifest(
            "r1",
            (
                _FakeTrack("01.flac", undone=True),
                _FakeTrack("02.flac", undone=False, has_backup=False),
            ),
        )
        hooks = self._make_hooks(skip_restore=lambda t: not t.has_backup)
        report = ak_undo.run_undo_loop(
            self.album, self.run_dir, manifest, run_id="r1", hooks=hooks
        )
        self.assertEqual(self.restored, [])
        self.assertEqual(
            [r.status for r in report.results], ["already_undone", "already_undone"]
        )
        # Only track 2 changed the manifest (newly marked undone); track 1 did not.
        self.assertEqual(len(self.written), 1)
        self.assertTrue(report.all_undone)
        self.assertEqual(report.manifest.state, "undone")

    def test_refusal_and_restore_error_stay_per_track(self) -> None:
        (self.album / "01.flac").unlink()

        def restore_with_failure(
            _album: Path, _run_dir: Path, track: _FakeTrack
        ) -> _FakeResult:
            if track.path == "02.flac":
                raise RuntimeError("corrupt tag")
            self.restored.append(track.path)
            return _FakeResult(track.path, "undone")

        manifest = _FakeManifest(
            "r1",
            (_FakeTrack("01.flac"), _FakeTrack("02.flac"), _FakeTrack("03.flac")),
        )
        report = ak_undo.run_undo_loop(
            self.album,
            self.run_dir,
            manifest,
            run_id="r1",
            hooks=self._make_hooks(restore_track=restore_with_failure),
        )
        self.assertEqual(
            [(r.path, r.status) for r in report.results],
            [("01.flac", "error"), ("02.flac", "error"), ("03.flac", "undone")],
        )
        self.assertIn("missing from the album", report.results[0].error or "")
        self.assertEqual(report.results[1].error, "corrupt tag")
        self.assertTrue(report.has_errors)
        self.assertFalse(report.all_undone)
        self.assertEqual(len(self.written), 1)

    def test_custom_changes_record_persists_displaced_on_error(self) -> None:
        def error_with_displaced(
            _album: Path, _run_dir: Path, track: _FakeTrack
        ) -> _FakeResult:
            return _FakeResult(
                track.path, "error", "later failure", displaced=("undo/01.lrc",)
            )

        manifest = _FakeManifest("r1", (_FakeTrack("01.flac"),))
        hooks = self._make_hooks(
            restore_track=error_with_displaced,
            changes_record=lambda e, r: (
                (r.status != "error" and not e.undone) or bool(r.displaced)
            ),
        )
        report = ak_undo.run_undo_loop(
            self.album, self.run_dir, manifest, run_id="r1", hooks=hooks
        )
        self.assertEqual(len(self.written), 1)
        self.assertEqual(report.manifest.tracks[0].displaced, ("undo/01.lrc",))
        self.assertFalse(report.manifest.tracks[0].undone)
        self.assertTrue(report.has_errors)
        self.assertFalse(report.all_undone)

    def test_record_error_stops_loop_immediately(self) -> None:
        def fail_write(_dir: Path, _manifest: _FakeManifest) -> None:
            raise ak_errors.ReadBackError("manifest mismatch")

        manifest = _FakeManifest("r1", (_FakeTrack("01.flac"), _FakeTrack("02.flac")))
        report = ak_undo.run_undo_loop(
            self.album,
            self.run_dir,
            manifest,
            run_id="r1",
            hooks=self._make_hooks(write_manifest=fail_write),
        )
        self.assertEqual([r.path for r in report.results], ["01.flac"])
        self.assertIsNotNone(report.record_error)
        assert report.record_error is not None
        self.assertIn("manifest mismatch", report.record_error)
        self.assertFalse(report.interrupted)
        self.assertEqual(report.not_reached, ())

    def test_deferred_interrupt_finishes_current_track_and_lists_not_reached(
        self,
    ) -> None:
        def restore_with_sigint(
            _album: Path, _run_dir: Path, track: _FakeTrack
        ) -> _FakeResult:
            self.restored.append(track.path)
            if track.path == "01.flac":
                signal.raise_signal(signal.SIGINT)
            return _FakeResult(track.path, "undone")

        manifest = _FakeManifest(
            "r1",
            (_FakeTrack("01.flac"), _FakeTrack("02.flac"), _FakeTrack("03.flac")),
        )
        report = ak_undo.run_undo_loop(
            self.album,
            self.run_dir,
            manifest,
            run_id="r1",
            hooks=self._make_hooks(restore_track=restore_with_sigint),
        )
        self.assertEqual(self.restored, ["01.flac"])
        self.assertEqual(len(self.written), 1)
        self.assertTrue(report.interrupted)
        self.assertFalse(report.all_undone)
        self.assertEqual(report.not_reached, ("02.flac", "03.flac"))


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
