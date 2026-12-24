"""Tests for shared album locks: `ToolLayout.lock_folder_name` and its accept behavior.

Two layouts naming one lock folder take one album lock; these tests prove the layout
fields and how `ak_accept` treats a sharing layout's run folder. Every path is created
inside a temporary directory.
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

import ak_accept  # noqa: E402 - import follows the sys.path bootstrap above
import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above

_SHARING = ak_layout.ToolLayout(
    tool_name="sample_art",
    run_folder_name=".sample_art",
    is_track_name=lambda name: name.lower().endswith(".flac"),
    lock_name="album.lock",
    lock_folder_name=".sample_tool",
)


class LockFolderLayoutTest(unittest.TestCase):
    """`lock_folder_name`, `lock_folder`, and `shares_lock` on `ToolLayout`."""

    def test_lock_folder_defaults_to_run_folder(self) -> None:
        layout = ak_layout.ToolLayout(
            tool_name="t", run_folder_name=".t", is_track_name=lambda _n: True
        )
        self.assertIsNone(layout.lock_folder_name)
        self.assertEqual(layout.lock_folder, ".t")
        self.assertFalse(layout.shares_lock)

    def test_lock_folder_name_shares_another_folder(self) -> None:
        layout = ak_layout.ToolLayout(
            tool_name="t-art",
            run_folder_name=".t-art",
            is_track_name=lambda _n: True,
            lock_folder_name=".t",
        )
        self.assertEqual(layout.lock_folder, ".t")
        self.assertTrue(layout.shares_lock)

    def test_lock_folder_name_equal_to_run_folder_does_not_share(self) -> None:
        layout = ak_layout.ToolLayout(
            tool_name="t",
            run_folder_name=".t",
            is_track_name=lambda _n: True,
            lock_folder_name=".t",
        )
        self.assertFalse(layout.shares_lock)

    def test_lock_folder_name_must_be_one_segment(self) -> None:
        for bad in ("", ".", "..", "a/b", "a\\b"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ak_layout.ToolLayout(
                    tool_name="t",
                    run_folder_name=".t",
                    is_track_name=lambda _n: True,
                    lock_folder_name=bad,
                )


#: The layout that owns the lock `_SHARING` shares, knowing who shares it.
_OWNER = ak_layout.ToolLayout(
    tool_name="sample_tool",
    run_folder_name=".sample_tool",
    is_track_name=lambda name: name.lower().endswith(".flac"),
    lock_name="album.lock",
    lock_sharers=frozenset({".sample_art"}),
)


class SharingAcceptTest(unittest.TestCase):
    """A sharing layout's run folder is removed without touching the lock folder."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tmp = Path(self._tempdir.name).resolve()

    def test_sharing_layout_moves_every_entry_and_drops_only_its_empty_run_folder(
        self,
    ) -> None:
        album = self.tmp / "album"
        run_folder = album / ".sample_art"
        (run_folder / "20261214T000000Z").mkdir(parents=True)
        # A file that happens to carry the lock's name is moved like any entry, because
        # a sharing layout's lock never lives in its own run folder.
        (run_folder / "album.lock").write_text("", encoding="utf-8", newline="\n")
        lock_folder = album / ".sample_tool"
        lock_folder.mkdir()
        (lock_folder / "album.lock").write_text("", encoding="utf-8", newline="\n")
        decided = os.lstat(run_folder)
        self.assertIsNone(
            ak_accept.remove_run_folder(album, _SHARING, rename_whole=False)
        )
        self.assertEqual(os.listdir(run_folder), [])
        self.assertIsNone(ak_accept.drop_lock_folder(album, _SHARING, decided))
        self.assertFalse(run_folder.exists())
        self.assertTrue((lock_folder / "album.lock").exists())

    def _owner_holding_only_its_lock(self) -> tuple[Path, os.stat_result]:
        album = self.tmp / "album"
        lock_folder = album / ".sample_tool"
        lock_folder.mkdir(parents=True)
        (lock_folder / "album.lock").write_text("", encoding="utf-8", newline="\n")
        return album, os.lstat(lock_folder)

    def test_the_owner_keeps_its_lock_while_a_sharer_has_runs(self) -> None:
        album, decided = self._owner_holding_only_its_lock()
        (album / ".sample_art").mkdir()
        with mock.patch.object(ak_accept, "_KEEP_SHARED_LOCK", False):
            self.assertIsNone(ak_accept.drop_lock_folder(album, _OWNER, decided))
        self.assertTrue((album / ".sample_tool" / "album.lock").exists())

    def test_the_owner_keeps_shared_lock_on_posix_and_drops_off_posix(self) -> None:
        album, decided = self._owner_holding_only_its_lock()
        with mock.patch.object(ak_accept, "_KEEP_SHARED_LOCK", True):
            self.assertIsNone(ak_accept.drop_lock_folder(album, _OWNER, decided))
        self.assertTrue((album / ".sample_tool" / "album.lock").exists())
        with mock.patch.object(ak_accept, "_KEEP_SHARED_LOCK", False):
            self.assertIsNone(ak_accept.drop_lock_folder(album, _OWNER, decided))
        self.assertFalse((album / ".sample_tool").exists())

    def test_lock_sharers_must_be_single_segments(self) -> None:
        with self.assertRaises(ValueError):
            ak_layout.ToolLayout(
                tool_name="t",
                run_folder_name=".t",
                is_track_name=lambda _n: True,
                lock_sharers=frozenset({"a/b"}),
            )

    def test_sharing_layout_keeps_a_refilled_run_folder(self) -> None:
        album = self.tmp / "album"
        run_folder = album / ".sample_art"
        run_folder.mkdir(parents=True)
        decided = os.lstat(run_folder)
        (run_folder / "20261214T000001Z").mkdir()
        self.assertEqual(
            ak_accept.drop_lock_folder(album, _SHARING, decided), ak_accept.KEPT_FILLED
        )
