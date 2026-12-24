"""Tests for `ak_prune`: pure classification/judgment rules, folder scanning, and pruning.

Every test operates inside a temporary directory with an explicit `ToolLayout` so nothing
depends on hardcoded tool names or lock filenames.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_errors  # noqa: E402 - import follows the sys.path bootstrap above
import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above
import ak_prune  # noqa: E402 - import follows the sys.path bootstrap above
import ak_run_folders  # noqa: E402 - import follows the sys.path bootstrap above

_LAYOUT = ak_layout.ToolLayout(
    tool_name="sample_tool",
    run_folder_name=".sample_tool",
    is_track_name=lambda name: name.lower().endswith(".flac"),
    lock_name="album.lock",
    ignored_entries=frozenset({"sync", "20260101T000000Z"}),
)


class _FakeLock:
    """In-memory `HeldLock` stand-in recording release calls."""

    def __init__(self) -> None:
        self.released = 0

    def release(self) -> None:
        self.released += 1


class _TempCase(unittest.TestCase):
    """Base test case providing a resolved temporary directory."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tmp = Path(self._tempdir.name).resolve()


def _found(
    name: str,
    kind: ak_prune.Kind,
    *,
    state: ak_prune.RunState | None = None,
    displaced: bool = False,
    detail: str | None = None,
    parent: Path | None = None,
) -> ak_prune.Found:
    """Build a `Found` entry deriving its sort order from *name*."""
    base = name.removesuffix(ak_prune.PRUNING_SUFFIX)
    order = ak_run_folders.run_order(base)
    assert order is not None
    return ak_prune.Found(
        name,
        order,
        kind,
        state=state,
        displaced=displaced,
        detail=detail,
        parent=parent or Path("/virtual/.sample_tool"),
    )


class ClassifyAndJudgeTest(unittest.TestCase):
    """`classify` and `judge` implement pure prune decision rules."""

    def test_classify_every_kind_and_run_state(self) -> None:
        parent = Path("/virtual/.sample_tool")
        cases = [
            (
                _found("20261001T000000Z", ak_prune.Kind.NOT_FOLDER, parent=parent),
                ak_prune.Outcome.KEEP_NOT_FOLDER,
                False,
                False,
            ),
            (
                _found(
                    "20261001T000000Z.pruning", ak_prune.Kind.LEFTOVER, parent=parent
                ),
                ak_prune.Outcome.REMOVE_LEFTOVER,
                True,
                True,
            ),
            (
                _found("20261001T000000Z", ak_prune.Kind.NO_MANIFEST, parent=parent),
                ak_prune.Outcome.REMOVE_UNFINISHED,
                True,
                False,
            ),
            (
                _found(
                    "20261001T000000Z",
                    ak_prune.Kind.UNREADABLE,
                    detail="bad json",
                    parent=parent,
                ),
                ak_prune.Outcome.KEEP_UNREADABLE,
                False,
                False,
            ),
            (
                _found(
                    "20261001T000000Z",
                    ak_prune.Kind.RUN,
                    state=ak_prune.RunState.COMPLETE,
                    parent=parent,
                ),
                ak_prune.Outcome.KEEP_NOT_UNDONE,
                False,
                False,
            ),
            (
                _found(
                    "20261001T000000Z",
                    ak_prune.Kind.RUN,
                    state=ak_prune.RunState.BACKED_UP,
                    parent=parent,
                ),
                ak_prune.Outcome.KEEP_NOT_UNDONE,
                False,
                False,
            ),
            (
                _found(
                    "20261001T000000Z",
                    ak_prune.Kind.RUN,
                    state=ak_prune.RunState.UNDONE,
                    displaced=True,
                    parent=parent,
                ),
                ak_prune.Outcome.KEEP_DISPLACED,
                False,
                False,
            ),
            (
                _found(
                    "20261001T000000Z",
                    ak_prune.Kind.RUN,
                    state=ak_prune.RunState.UNDONE,
                    displaced=False,
                    parent=parent,
                ),
                ak_prune.Outcome.REMOVE_UNDONE,
                True,
                False,
            ),
        ]
        for entry, expected, removes, leftover in cases:
            with self.subTest(kind=entry.kind, state=entry.state, disp=entry.displaced):
                verdict = ak_prune.classify(entry)
                self.assertEqual(verdict.outcome, expected)
                self.assertEqual(verdict.removes, removes)
                self.assertEqual(verdict.leftover, leftover)
                self.assertEqual(verdict.path, parent / entry.name)
                self.assertEqual(verdict.detail, entry.detail)

    def test_judge_sorts_oldest_first_and_keeps_newest_when_older_not_undone(
        self,
    ) -> None:
        verdicts = ak_prune.judge(
            [
                _found(
                    "20261001T000000Z-10",
                    ak_prune.Kind.RUN,
                    state=ak_prune.RunState.UNDONE,
                ),
                _found(
                    "20261001T000000Z-2",
                    ak_prune.Kind.RUN,
                    state=ak_prune.RunState.COMPLETE,
                ),
                _found(
                    "20261001T000000Z",
                    ak_prune.Kind.RUN,
                    state=ak_prune.RunState.UNDONE,
                ),
            ]
        )
        self.assertEqual(
            [(v.name, v.outcome) for v in verdicts],
            [
                ("20261001T000000Z", ak_prune.Outcome.REMOVE_UNDONE),
                ("20261001T000000Z-2", ak_prune.Outcome.KEEP_NOT_UNDONE),
                ("20261001T000000Z-10", ak_prune.Outcome.KEEP_NEWEST),
            ],
        )

    def test_judge_keeps_newest_readable_when_unreadable_run_remains(self) -> None:
        verdicts = ak_prune.judge(
            [
                _found(
                    "20261001T000000Z",
                    ak_prune.Kind.RUN,
                    state=ak_prune.RunState.UNDONE,
                ),
                _found(
                    "20261002T000000Z",
                    ak_prune.Kind.UNREADABLE,
                    detail="corrupt",
                ),
            ]
        )
        self.assertEqual(
            [(v.name, v.outcome) for v in verdicts],
            [
                ("20261001T000000Z", ak_prune.Outcome.KEEP_NEWEST),
                ("20261002T000000Z", ak_prune.Outcome.KEEP_UNREADABLE),
            ],
        )

    def test_judge_removes_newest_when_only_undone_runs_remain(self) -> None:
        verdicts = ak_prune.judge(
            [
                _found(
                    "20261001T000000Z",
                    ak_prune.Kind.RUN,
                    state=ak_prune.RunState.UNDONE,
                    displaced=True,
                ),
                _found(
                    "20261002T000000Z",
                    ak_prune.Kind.RUN,
                    state=ak_prune.RunState.UNDONE,
                ),
            ]
        )
        self.assertEqual(
            [(v.name, v.outcome) for v in verdicts],
            [
                ("20261001T000000Z", ak_prune.Outcome.KEEP_DISPLACED),
                ("20261002T000000Z", ak_prune.Outcome.REMOVE_UNDONE),
            ],
        )

    def test_judge_handles_no_readable_runs(self) -> None:
        verdicts = ak_prune.judge(
            [
                _found("20261001T000000Z.pruning", ak_prune.Kind.LEFTOVER),
                _found("20261002T000000Z", ak_prune.Kind.NO_MANIFEST),
            ]
        )
        self.assertEqual(
            [(v.name, v.outcome) for v in verdicts],
            [
                ("20261001T000000Z.pruning", ak_prune.Outcome.REMOVE_LEFTOVER),
                ("20261002T000000Z", ak_prune.Outcome.REMOVE_UNFINISHED),
            ],
        )


class ScanAndRemoveTest(_TempCase):
    """`scan`, `remove_folder`, and `prune_album` interact safely with the filesystem."""

    def test_scan_classifies_entries_and_skips_lock_and_ignored(self) -> None:
        parent = self.tmp / ".sample_tool"
        parent.mkdir()
        (parent / _LAYOUT.lock_name).write_bytes(b"")
        (parent / "sync").mkdir()
        (parent / "20260101T000000Z").mkdir()  # in layout.ignored_entries
        (parent / "random_note.txt").write_bytes(b"ignored")

        # Real run with manifest
        good = parent / "20261001T000000Z"
        good.mkdir()
        (good / ak_run_folders.MANIFEST_NAME).write_bytes(b"{}")

        # Unfinished backup (no manifest)
        unfinished = parent / "20261002T000000Z"
        unfinished.mkdir()

        # Leftover .pruning folder
        leftover = parent / "20261003T000000Z.pruning"
        leftover.mkdir()

        # Regular file under a run-id name
        (parent / "20261004T000000Z").write_bytes(b"not a dir")

        # Symlinked run folder
        outside = self.tmp / "outside"
        outside.mkdir()
        os.symlink(outside, parent / "20261005T000000Z")

        # Unreadable manifest (inspect raises AlbumKitError)
        bad = parent / "20261006T000000Z"
        bad.mkdir()
        (bad / ak_run_folders.MANIFEST_NAME).write_bytes(b"{")

        # Manifest presence check raises OSError
        cant_stat = parent / "20261007T000000Z"
        cant_stat.mkdir()

        def inspect(run_dir: Path) -> ak_prune.PruneRunInfo:
            if run_dir == bad:
                raise ak_errors.ManifestSchemaError("bad json")
            return ak_prune.PruneRunInfo(ak_prune.RunState.UNDONE, displaced=False)

        real_manifest_present = ak_run_folders.manifest_present

        def fake_manifest_present(run_dir: Path) -> bool:
            if run_dir == cant_stat:
                raise PermissionError("cannot stat")
            return real_manifest_present(run_dir)

        with mock.patch.object(ak_prune, "manifest_present", fake_manifest_present):
            entries = ak_prune.scan(parent, inspect, _LAYOUT)

        by_name = {entry.name: entry for entry in entries}
        self.assertEqual(
            set(by_name),
            {
                "20261001T000000Z",
                "20261002T000000Z",
                "20261003T000000Z.pruning",
                "20261004T000000Z",
                "20261005T000000Z",
                "20261006T000000Z",
                "20261007T000000Z",
            },
        )
        self.assertEqual(by_name["20261001T000000Z"].kind, ak_prune.Kind.RUN)
        self.assertEqual(by_name["20261001T000000Z"].state, ak_prune.RunState.UNDONE)
        self.assertEqual(by_name["20261002T000000Z"].kind, ak_prune.Kind.NO_MANIFEST)
        self.assertEqual(
            by_name["20261003T000000Z.pruning"].kind, ak_prune.Kind.LEFTOVER
        )
        self.assertEqual(by_name["20261004T000000Z"].kind, ak_prune.Kind.NOT_FOLDER)
        self.assertEqual(by_name["20261005T000000Z"].kind, ak_prune.Kind.NOT_FOLDER)
        self.assertEqual(by_name["20261006T000000Z"].kind, ak_prune.Kind.UNREADABLE)
        self.assertEqual(by_name["20261006T000000Z"].detail, "bad json")
        self.assertEqual(by_name["20261007T000000Z"].kind, ak_prune.Kind.UNREADABLE)
        self.assertIn("cannot stat", by_name["20261007T000000Z"].detail or "")

    def test_remove_folder_renames_normal_deletes_leftover_and_reports_oserror(
        self,
    ) -> None:
        parent = self.tmp / ".sample_tool"
        parent.mkdir()
        run_dir = parent / "20261001T000000Z"
        run_dir.mkdir()
        deleted: list[Path] = []

        verdict = ak_prune.Verdict(
            "20261001T000000Z",
            ak_prune.RunState.UNDONE,
            ak_prune.Outcome.REMOVE_UNDONE,
            parent=parent,
        )
        error = ak_prune.remove_folder(verdict, deleted.append)
        self.assertIsNone(error)
        self.assertEqual(deleted, [parent / "20261001T000000Z.pruning"])
        self.assertFalse(run_dir.exists())
        self.assertTrue((parent / "20261001T000000Z.pruning").exists())

        leftover_verdict = ak_prune.Verdict(
            "20261001T000000Z.pruning",
            None,
            ak_prune.Outcome.REMOVE_LEFTOVER,
            parent=parent,
        )
        deleted.clear()
        error = ak_prune.remove_folder(leftover_verdict, deleted.append)
        self.assertIsNone(error)
        self.assertEqual(deleted, [parent / "20261001T000000Z.pruning"])

        def fail_delete(_path: Path) -> None:
            raise OSError("busy")

        error = ak_prune.remove_folder(leftover_verdict, fail_delete)
        self.assertEqual(error, "busy")

    def test_prune_album_no_run_folder_and_linked_run_folder(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        acquired: list[Path] = []

        def acquire(path: Path) -> _FakeLock:
            acquired.append(path)
            return _FakeLock()

        report = ak_prune.prune_album(
            album,
            layout=_LAYOUT,
            dry_run=False,
            acquire_lock=acquire,
            inspect=lambda _p: ak_prune.PruneRunInfo(ak_prune.RunState.UNDONE, False),
        )
        self.assertEqual(report, ak_prune.PruneReport((), dry_run=False))
        self.assertEqual(acquired, [])

        outside = self.tmp / "outside"
        outside.mkdir()
        os.symlink(outside, album / _LAYOUT.run_folder_name)
        with self.assertRaises(ak_run_folders.RunFolderLinkError):
            ak_prune.prune_album(
                album,
                layout=_LAYOUT,
                dry_run=False,
                acquire_lock=acquire,
                inspect=lambda _p: ak_prune.PruneRunInfo(
                    ak_prune.RunState.UNDONE, False
                ),
            )

    def test_prune_album_dry_run_and_apply_orders_leftovers_first_and_tracks_errors(
        self,
    ) -> None:
        album = self.tmp / "album"
        parent = album / _LAYOUT.run_folder_name
        parent.mkdir(parents=True)

        # Both a run and a leftover with the exact same base name, plus a kept run.
        run_same = parent / "20261001T000000Z"
        run_same.mkdir()
        (run_same / ak_run_folders.MANIFEST_NAME).write_bytes(b"{}")
        leftover_same = parent / "20261001T000000Z.pruning"
        leftover_same.mkdir()
        kept_run = parent / "20261002T000000Z"
        kept_run.mkdir()
        (kept_run / ak_run_folders.MANIFEST_NAME).write_bytes(b"{}")
        fail_run = parent / "20261000T000000Z"
        fail_run.mkdir()

        def inspect(run_dir: Path) -> ak_prune.PruneRunInfo:
            if run_dir == kept_run:
                return ak_prune.PruneRunInfo(ak_prune.RunState.COMPLETE, False)
            return ak_prune.PruneRunInfo(ak_prune.RunState.UNDONE, False)

        locks: list[_FakeLock] = []

        def acquire(_path: Path) -> _FakeLock:
            lock = _FakeLock()
            locks.append(lock)
            return lock

        # Dry run touches nothing.
        dry = ak_prune.prune_album(
            album,
            layout=_LAYOUT,
            dry_run=True,
            acquire_lock=acquire,
            inspect=inspect,
        )
        self.assertTrue(dry.dry_run)
        self.assertEqual(dry.removed, 3)
        self.assertEqual(dry.kept, 1)
        self.assertEqual(dry.errors, 0)
        self.assertTrue(run_same.exists() and leftover_same.exists())
        self.assertEqual(locks[-1].released, 1)

        # Apply: leftover removed first so run_same can rename cleanly; fail_run fails delete.
        removed_paths: list[Path] = []

        def custom_delete(path: Path) -> None:
            removed_paths.append(path)
            if path.name.startswith("20261000T000000Z"):
                raise OSError("delete denied")
            manifest = path / ak_run_folders.MANIFEST_NAME
            if manifest.exists():
                manifest.unlink()
            path.rmdir()

        applied = ak_prune.prune_album(
            album,
            layout=_LAYOUT,
            dry_run=False,
            acquire_lock=acquire,
            inspect=inspect,
            delete=custom_delete,
        )
        self.assertFalse(applied.dry_run)
        self.assertEqual(applied.removed, 2)
        self.assertEqual(applied.kept, 1)
        self.assertEqual(applied.errors, 1)
        self.assertEqual(removed_paths[0], leftover_same)
        self.assertFalse(run_same.exists())
        self.assertTrue(kept_run.exists())
        gone = ak_prune._read_entry(
            self.tmp / "vanished", ("20261001T000000Z", 1), inspect, leftover=False
        )
        self.assertIs(gone.kind, ak_prune.Kind.NOT_FOLDER)


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
