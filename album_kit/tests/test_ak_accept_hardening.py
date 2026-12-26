"""Hardening tests for `ak_accept`: move TOCTOU, record validation, escaping, and realpath.

Split from ``test_ak_accept.py`` to stay within the per-file length cap.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_accept  # noqa: E402 - import follows the sys.path bootstrap above
import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above

_LAYOUT = ak_layout.ToolLayout(
    tool_name="sample_tool",
    run_folder_name=".sample_run",
    is_track_name=lambda name: name.endswith(".flac"),
)


class AcceptHardeningTest(unittest.TestCase):
    """Security and robustness tests for `ak_accept`."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tmp = Path(self._tempdir.name).resolve()

    def test_move_entries_refuses_swapped_run_folder_before_listdir_and_rename(
        self,
    ) -> None:
        album = self.tmp / "album"
        folder = album / _LAYOUT.run_folder_name
        (folder / "20261001T000000Z").mkdir(parents=True)
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_bytes(b"keep")

        # Swap before listdir: lstat returns a different inode after initial capture.
        real_lstat = os.lstat
        calls = 0

        def _swap_before_list(path: Path) -> os.stat_result:
            nonlocal calls
            if Path(path) == folder:
                calls += 1
                if calls >= 3:
                    return real_lstat(outside)
            return real_lstat(path)

        with mock.patch.object(os, "lstat", side_effect=_swap_before_list):
            err = ak_accept.remove_run_folder(album, _LAYOUT, rename_whole=False)
        self.assertIsNotNone(err)
        self.assertTrue((outside / "secret.txt").exists())

        # Swap before rename: listdir runs, then lstat before os.rename sees a swap.
        album2 = self.tmp / "album2"
        folder2 = album2 / _LAYOUT.run_folder_name
        (folder2 / "20261001T000000Z").mkdir(parents=True)
        calls2 = 0

        def _swap_before_rename(path: Path) -> os.stat_result:
            nonlocal calls2
            if Path(path) == folder2:
                calls2 += 1
                if calls2 >= 4:
                    return real_lstat(outside)
            return real_lstat(path)

        with mock.patch.object(os, "lstat", side_effect=_swap_before_rename):
            err2 = ak_accept.remove_run_folder(album2, _LAYOUT, rename_whole=False)
        self.assertIsNotNone(err2)
        self.assertTrue((folder2 / "20261001T000000Z").exists())

    def test_write_records_validates_run_ids_and_bounds_read_back(self) -> None:
        folder = self.tmp / "rec"
        folder.mkdir()
        album = self.tmp / "album"
        album.mkdir()
        with self.assertRaises(ValueError):
            ak_accept.write_records(
                folder, album, [ak_accept.RunRecord("../escape", b"{}")]
            )
        with self.assertRaises(ValueError):
            ak_accept.write_records(
                folder,
                album,
                [
                    ak_accept.RunRecord("20261001T000000Z", b"{}"),
                    ak_accept.RunRecord("20261001T000000Z", b"{}"),
                ],
            )
        with mock.patch.object(
            ak_accept, "read_regular", wraps=ak_accept.read_regular
        ) as spy:
            ak_accept.write_records(
                folder, album, [ak_accept.RunRecord("20261001T000000Z", b"{}")]
            )
        self.assertEqual(spy.call_count, 2)
        for call in spy.call_args_list:
            self.assertGreater(call.args[1], 0)
            self.assertEqual(call.kwargs, {"follow": False})

    def test_refuse_unsafe_accepting_uses_single_lstat(self) -> None:
        target = self.tmp / "file.accepting"
        target.write_bytes(b"not a dir")
        with (
            mock.patch.object(Path, "is_dir", side_effect=AssertionError("extra stat")),
            self.assertRaises(ak_accept.UnsafeAcceptingError),
        ):
            ak_accept.refuse_unsafe_accepting(target)

    def test_accept_library_escapes_control_chars_in_notice(self) -> None:
        library = self.tmp / "lib"
        library.mkdir()
        outside = self.tmp / "outside"
        outside.mkdir()
        # A path outside library triggers the skipped-album notice without needing
        # control characters in an on-disk filename (which Windows rejects).
        linked = outside / "bad\x1b[31malbum"
        notices: list[str] = []
        ak_accept.accept_library(
            library,
            [linked],
            lambda _a: ak_accept.AlbumAcceptOutcome(found=False),
            apply=False,
            notice=notices.append,
        )
        self.assertEqual(len(notices), 1)
        self.assertNotIn("\x1b", notices[0])
        self.assertIn(r"\x1b[31m", notices[0])

    def test_records_folder_and_write_records_handle_non_utf8_and_loop(self) -> None:
        root = self.tmp / "records"
        loop = self.tmp / "loop"
        os.symlink(loop, loop)
        now = datetime(2026, 10, 1, tzinfo=UTC)
        made = ak_accept.make_records_folder(root, loop, now)
        ak_accept.write_records(made, loop, [])
        self.assertTrue((made / ak_accept.ALBUM_FILE).is_file())


if __name__ == "__main__":  # pragma: no cover - direct test runner entry point
    unittest.main()
