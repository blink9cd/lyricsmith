"""Public facade tests, end-to-end lifecycle test, and grouped suite aggregator for album_kit.

A runner that runs only each folder's top-level test file reaches the suites in ``tests/``
only through this file, so `load_tests` folds every grouped suite there into this module's
run; without it the modules in ``src/`` would be measured with no tests at all.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType

_LIBRARY_ROOT = Path(__file__).resolve().parent
sys.path += [] if str(_LIBRARY_ROOT) in sys.path else [str(_LIBRARY_ROOT)]

import album_kit  # noqa: E402 - import follows the sys.path bootstrap above
import library_walk  # noqa: E402 - on sys.path once album_kit is imported
import run_lock  # noqa: E402 - on sys.path once album_kit is imported
import stdio_utf8  # noqa: E402 - on sys.path once album_kit is imported

#: Expected re-exported submodule names in `album_kit.__all__`.
_EXPECTED_SUBMODULES: tuple[str, ...] = (
    "ak_layout",
    "ak_errors",
    "ak_pinned",
    "ak_files",
    "ak_delete",
    "ak_state",
    "ak_run_folders",
    "ak_album",
    "ak_manifest_fields",
    "ak_exit",
    "ak_changed",
    "ak_summary",
    "ak_sweep_base",
    "ak_sweep_child",
    "ak_sweep_ledger",
    "ak_recorder",
    "ak_undo",
    "ak_prune",
    "ak_accept",
    "ak_sweep_run",
    "ak_progress",
)

#: Per-file test floors for the grouped suites under ``tests/``. Restated rather than
#: derived so a lost suite fails loudly.
_MIN_TESTS_BY_FILE: dict[str, int] = {
    "test_ak_accept.py": 11,
    "test_ak_accept_hardening.py": 5,
    "test_ak_album.py": 9,
    "test_ak_changed_summary.py": 12,
    "test_ak_files.py": 22,
    "test_ak_foundation.py": 37,
    "test_ak_foundation_hardening.py": 6,
    "test_ak_manifest_exit.py": 17,
    "test_ak_progress.py": 8,
    "test_ak_prune.py": 9,
    "test_ak_recorder.py": 9,
    "test_ak_run_folders.py": 12,
    "test_ak_shared_lock.py": 9,
    "test_ak_sweep_ledger.py": 15,
    "test_ak_sweep_primitives.py": 26,
    "test_ak_sweep_run.py": 12,
    "test_ak_sweep_run_hardening.py": 3,
    "test_ak_undo.py": 10,
}

#: Exact count of tests defined directly in this module.
_OWN_TESTS = 7


def _grouped_suite() -> unittest.TestSuite:
    """Every ``test_*.py`` suite under ``tests/``, discovered as top-level modules."""
    suite_dir = _LIBRARY_ROOT / "tests"
    return unittest.TestLoader().discover(
        str(suite_dir), pattern="test_*.py", top_level_dir=str(suite_dir)
    )


def _tests_by_file(suite: unittest.TestSuite) -> dict[str, int]:
    """Flatten a nested test suite into a per-file test count."""
    counts: dict[str, int] = {}
    for item in suite:
        found = (
            _tests_by_file(item)
            if isinstance(item, unittest.TestSuite)
            else {f"{type(item).__module__}.py": 1}
        )
        for name, count in found.items():
            counts[name] = counts.get(name, 0) + count
    return counts


class GroupedSuiteTest(unittest.TestCase):
    """Fail loudly when ``tests/`` discovery loses a file or falls below its floor."""

    def test_the_module_load_runs_the_grouped_suites(self) -> None:
        loaded = _tests_by_file(
            unittest.TestLoader().loadTestsFromModule(sys.modules[__name__])
        )
        self.assertEqual(loaded.pop(f"{__name__}.py", 0), _OWN_TESTS)
        self.assertGreaterEqual(
            sum(loaded.values()),
            sum(_MIN_TESTS_BY_FILE.values()),
            "load_tests may be gone: the tests/ suites did not run",
        )

    def test_each_grouped_file_meets_its_floor(self) -> None:
        found = _tests_by_file(_grouped_suite())
        self.assertEqual(found.keys(), _MIN_TESTS_BY_FILE.keys())
        for name, floor in _MIN_TESTS_BY_FILE.items():
            with self.subTest(file=name):
                self.assertGreaterEqual(found[name], floor)


class FacadeTest(unittest.TestCase):
    """Importing ``album_kit`` bootstraps paths and re-exports the public surface."""

    def test_src_dir_is_on_sys_path(self) -> None:
        self.assertEqual(album_kit.SRC_DIR, _LIBRARY_ROOT / "src")
        self.assertIn(str(album_kit.SRC_DIR), sys.path)

    def test_sibling_libraries_are_resolved_and_importable(self) -> None:
        self.assertTrue(callable(run_lock.acquire))
        self.assertTrue(callable(library_walk.album_dirs))
        self.assertTrue(callable(stdio_utf8.spell_unsafe))

    def test_all_exports_tool_layout_and_all_submodules(self) -> None:
        expected = ("ToolLayout", *_EXPECTED_SUBMODULES)
        self.assertEqual(tuple(album_kit.__all__), expected)
        self.assertIs(album_kit.ToolLayout, album_kit.ak_layout.ToolLayout)
        for name in _EXPECTED_SUBMODULES:
            with self.subTest(submodule=name):
                value = getattr(album_kit, name)
                self.assertIsInstance(value, ModuleType)
                self.assertEqual(value.__name__, name)

    def test_portable_sibling_resolution_supports_flattened_export_layout(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch).resolve()
            for lib in ("run_lock", "library_walk", "stdio_utf8"):
                folder = root / lib
                folder.mkdir()
                (folder / f"{lib}.py").write_text("", encoding="utf-8", newline="\n")
            fake_entry = root / "album_kit" / "album_kit.py"
            fake_entry.parent.mkdir()
            fake_entry.write_text("", encoding="utf-8", newline="\n")
            resolved = album_kit._sibling_library_dirs(fake_entry)
            self.assertEqual(
                resolved,
                [
                    str(root / "run_lock"),
                    str(root / "library_walk"),
                    str(root / "stdio_utf8"),
                ],
            )


@dataclass(frozen=True)
class _DemoTrack:
    path: str
    status: str = "pending"
    undone: bool = False


@dataclass(frozen=True)
class _DemoManifest:
    state: str
    tracks: tuple[_DemoTrack, ...]


def _write_demo_manifest(run_dir: Path, manifest: _DemoManifest) -> None:
    payload = {
        "state": manifest.state,
        "tracks": [
            {"path": t.path, "status": t.status, "undone": t.undone}
            for t in manifest.tracks
        ],
    }
    raw = json.dumps(payload, indent=2).encode("utf-8") + b"\n"
    album_kit.ak_files.replace_atomically(
        run_dir / album_kit.ak_run_folders.MANIFEST_NAME, raw
    )


def _inspect_demo_run(run_dir: Path) -> album_kit.ak_prune.PruneRunInfo:
    raw = (run_dir / album_kit.ak_run_folders.MANIFEST_NAME).read_text(encoding="utf-8")
    data = json.loads(raw)
    return album_kit.ak_prune.PruneRunInfo(
        state=album_kit.ak_prune.RunState(data["state"]),
        displaced=False,
    )


class EndToEndLifecycleTest(unittest.TestCase):
    """Walk, lock, record, undo, and prune an album using a custom ``ToolLayout``."""

    def test_walk_lock_record_undo_and_prune_cycle(self) -> None:
        layout = album_kit.ToolLayout(
            tool_name="demo",
            run_folder_name=".demo-runs",
            is_track_name=lambda name: name.lower().endswith(".flac"),
            lock_name="demo.lock",
        )
        with tempfile.TemporaryDirectory() as scratch:
            album = Path(scratch).resolve() / "Artist" / "Album"
            album.mkdir(parents=True)
            originals = {
                "01.flac": b"original-track-1",
                "02.flac": b"original-track-2",
            }
            for name, content in originals.items():
                (album / name).write_bytes(content)
            (album / "cover.jpg").write_bytes(b"artwork")

            # 1. Discover tracks
            found = album_kit.ak_album.discover_tracks(album, layout)
            relpaths = tuple(
                album_kit.ak_album.album_relative(album, track)
                for track in found.tracks
            )
            self.assertEqual(relpaths, ("01.flac", "02.flac"))

            progress_lines: list[str] = []
            progress_counts: list[str] = []
            run_id = "20261213T010203Z"

            # 2. Hold album lock, create run folder, record mutations, then undo
            with album_kit.ak_album.album_lock(album, layout, acquire=run_lock.acquire):
                parent = album / layout.run_folder_name
                run_dir = album_kit.ak_run_folders.make_exclusive_dir(parent, run_id)
                backups_dir = run_dir / "backups"
                backups_dir.mkdir()
                for rel in relpaths:
                    (backups_dir / rel).write_bytes((album / rel).read_bytes())

                initial = _DemoManifest(
                    state=album_kit.ak_prune.RunState.BACKED_UP,
                    tracks=tuple(_DemoTrack(path=rel) for rel in relpaths),
                )
                _write_demo_manifest(run_dir, initial)

                def record_outcome(
                    manifest: _DemoManifest, index: int, outcome: str
                ) -> _DemoManifest:
                    tracks = list(manifest.tracks)
                    tracks[index] = replace(tracks[index], status=outcome)
                    return replace(manifest, tracks=tuple(tracks))

                recorder = album_kit.ak_recorder.RunRecorder(
                    run_dir=run_dir,
                    layout=layout,
                    manifest=initial,
                    write_manifest=_write_demo_manifest,
                    record_outcome=record_outcome,
                    mark_complete=lambda m: replace(
                        m, state=album_kit.ak_prune.RunState.COMPLETE
                    ),
                    describe_outcome=lambda outcome: outcome,
                    track_count=len(relpaths),
                    run_id=run_id,
                    progress=progress_lines.append,
                    progress_out=progress_counts.append,
                )
                recorder.announce_record()
                for index, rel in enumerate(relpaths):
                    (album / rel).write_bytes(b"updated-" + originals[rel])
                    self.assertFalse(recorder.record(index, "updated"))
                recorder.complete()
                self.assertEqual(
                    recorder.manifest.state, album_kit.ak_prune.RunState.COMPLETE
                )
                self.assertEqual(progress_counts[0], f"backup: .demo-runs/{run_id}/")

                # 3. Undo both tracks via run_undo_loop
                def restore_track(
                    alb: Path, rdir: Path, entry: _DemoTrack
                ) -> tuple[str, str]:
                    backup_bytes = (rdir / "backups" / entry.path).read_bytes()
                    (alb / entry.path).write_bytes(backup_bytes)
                    return entry.path, "restored"

                def record_undo(
                    manifest: _DemoManifest, index: int, _res: tuple[str, str]
                ) -> _DemoManifest:
                    tracks = list(manifest.tracks)
                    tracks[index] = replace(tracks[index], undone=True)
                    return replace(manifest, tracks=tuple(tracks))

                hooks = album_kit.ak_undo.UndoHooks(
                    tracks=lambda m: m.tracks,
                    track_path=lambda t: t.path,
                    is_track_undone=lambda t: t.undone,
                    restore_track=restore_track,
                    already_undone_result=lambda t: (t.path, "already"),
                    error_result=lambda t, err: (t.path, f"error: {err}"),
                    is_error_result=lambda res: res[1].startswith("error:"),
                    record_result=record_undo,
                    mark_run_undone=lambda m: replace(
                        m, state=album_kit.ak_prune.RunState.UNDONE
                    ),
                    write_manifest=_write_demo_manifest,
                )
                undo_report = album_kit.ak_undo.run_undo_loop(
                    album,
                    run_dir,
                    recorder.manifest,
                    run_id=run_id,
                    hooks=hooks,
                )
                self.assertTrue(undo_report.all_undone)
                self.assertFalse(undo_report.has_errors)
                self.assertIsNone(undo_report.record_error)

            # Verify tracks were restored to original bytes
            for name, content in originals.items():
                self.assertEqual((album / name).read_bytes(), content)

            # 4. Prune dry-run, then apply
            dry_report = album_kit.ak_prune.prune_album(
                album,
                layout=layout,
                dry_run=True,
                acquire_lock=run_lock.acquire,
                inspect=_inspect_demo_run,
            )
            self.assertEqual(dry_report.removed, 1)
            self.assertEqual(dry_report.kept, 0)
            self.assertTrue(run_dir.exists())

            apply_report = album_kit.ak_prune.prune_album(
                album,
                layout=layout,
                dry_run=False,
                acquire_lock=run_lock.acquire,
                inspect=_inspect_demo_run,
            )
            self.assertEqual(apply_report.removed, 1)
            self.assertEqual(apply_report.errors, 0)
            self.assertFalse(run_dir.exists())


def load_tests(
    _loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """Unittest hook: fold every suite in ``tests/`` beside this file's own tests."""
    return unittest.TestSuite([tests, _grouped_suite()])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
