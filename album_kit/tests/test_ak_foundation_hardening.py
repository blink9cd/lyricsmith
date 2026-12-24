"""Hardening tests for album_kit foundation modules: layout, pinned, and state.

Split from ``test_ak_foundation.py`` to stay within the per-file length cap.
"""

from __future__ import annotations

import errno
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above
import ak_pinned  # noqa: E402 - import follows the sys.path bootstrap above
import ak_state  # noqa: E402 - import follows the sys.path bootstrap above


class _TempDirCase(unittest.TestCase):
    """Base test case providing a resolved temporary directory cleaned up after each test."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tmp = Path(self._tempdir.name).resolve()


class LayoutSegmentHardeningTest(unittest.TestCase):
    """ToolLayout rejects NUL, control characters, and Windows drive prefixes."""

    def test_control_chars_nul_and_drive_prefixes_rejected(self) -> None:
        bad_values = ("a\x00b", "a\nb", "a\rb", "a\x7fb", "C:", "C:foo")
        for bad in bad_values:
            with self.subTest(value=bad):
                with self.assertRaisesRegex(ValueError, "single path segment"):
                    ak_layout.ToolLayout(
                        tool_name=bad,
                        run_folder_name=".run",
                        is_track_name=lambda _: True,
                    )


class PinnedNestingHardeningTest(_TempDirCase):
    """Nested pins and alternate path spellings stay enforced independently."""

    def setUp(self) -> None:
        super().setUp()
        self.first = self.tmp / "first.mp3"
        self.first.write_bytes(b"first")
        self.second = self.tmp / "second.mp3"
        self.second.write_bytes(b"second")
        self.other = self.tmp / "other.mp3"
        self.other.write_bytes(b"other")

    def _ident(self, path: Path) -> ak_pinned.FileIdentity:
        st = path.stat()
        return (st.st_dev, st.st_ino)

    def test_nested_pins_keep_outer_pin_active(self) -> None:
        first_id = self._ident(self.first)
        second_id = self._ident(self.second)
        with (
            ak_pinned.pinned(self.first, first_id, "first swapped"),
            ak_pinned.pinned(self.second, second_id, "second swapped"),
        ):
            os.replace(self.other, self.first)
            fd = os.open(self.first, os.O_RDONLY)
            with self.assertRaisesRegex(ak_pinned.PinnedFileError, "first swapped"):
                ak_pinned.refuse_unless_pinned(fd, self.first)

    def test_alternate_path_spelling_matches_pin(self) -> None:
        first_id = self._ident(self.first)
        alt = self.tmp / "." / "first.mp3"
        with ak_pinned.pinned(self.first, first_id, "first swapped"):
            os.replace(self.other, self.first)
            fd = os.open(alt, os.O_RDONLY)
            with self.assertRaisesRegex(ak_pinned.PinnedFileError, "first swapped"):
                ak_pinned.refuse_unless_pinned(fd, alt)


class StateFolderHardeningTest(_TempDirCase):
    """make_state_folder refuses symlinks, wide raced dirs, wrong owners, and missing roots."""

    def test_symlink_at_target_is_refused(self) -> None:
        real_dir = self.tmp / "real"
        real_dir.mkdir(mode=0o700)
        link = self.tmp / "link"
        link.symlink_to(real_dir, target_is_directory=True)
        with self.assertRaises(OSError) as caught:
            ak_state.make_state_folder(link)
        self.assertEqual(caught.exception.errno, errno.ELOOP)

    def test_missing_root_raises_instead_of_recursing(self) -> None:
        fake_root = Path("/")
        with (
            mock.patch.object(os, "lstat", side_effect=FileNotFoundError("no root")),
            self.assertRaises(FileNotFoundError),
        ):
            ak_state.make_state_folder(fake_root / "missing")

    def test_raced_wide_mode_or_non_dir_or_wrong_owner_refused(self) -> None:
        target = self.tmp / "raced"
        real_mkdir = Path.mkdir

        def _race_wide(self_path: Path, mode: int = 0o777, **_kwargs: object) -> None:
            real_mkdir(self_path, mode=0o755)
            os.chmod(self_path, 0o755)
            raise FileExistsError(errno.EEXIST, "exists", str(self_path))

        if os.name == "posix":
            with (
                mock.patch.object(Path, "mkdir", _race_wide),
                self.assertRaises(PermissionError),
            ):
                ak_state.make_state_folder(target)

        target_link = self.tmp / "raced_link"
        real_dir = self.tmp / "outside"
        real_dir.mkdir(mode=0o700)

        def _race_link(self_path: Path, mode: int = 0o777, **_kwargs: object) -> None:
            self_path.symlink_to(real_dir, target_is_directory=True)
            raise FileExistsError(errno.EEXIST, "exists", str(self_path))

        with (
            mock.patch.object(Path, "mkdir", _race_link),
            self.assertRaises(OSError),
        ):
            ak_state.make_state_folder(target_link)

        if sys.platform != "win32":
            target_uid = self.tmp / "raced_uid"
            fake_stat = os.stat_result(
                (stat.S_IFDIR | 0o700, 1, 1, 1, os.geteuid() + 1, 0, 0, 0, 0, 0)
            )
            real_lstat = os.lstat

            def _wrong_uid_lstat(path: Path) -> os.stat_result:
                if Path(path) == target_uid and target_uid.exists():
                    return fake_stat
                return real_lstat(path)

            with (
                mock.patch.object(os, "lstat", side_effect=_wrong_uid_lstat),
                self.assertRaises(PermissionError),
            ):
                ak_state.make_state_folder(target_uid)


if __name__ == "__main__":  # pragma: no cover - run directly, outside the gate
    unittest.main()
