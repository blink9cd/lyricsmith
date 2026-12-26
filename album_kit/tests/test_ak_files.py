"""Tests for `ak_files` and `ak_state.write_state_file`.

Every test operates inside a temporary directory and never modifies files outside it.
"""

from __future__ import annotations

import errno
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_errors  # noqa: E402 - import follows the sys.path bootstrap above
import ak_files  # noqa: E402 - import follows the sys.path bootstrap above
import ak_pinned  # noqa: E402 - import follows the sys.path bootstrap above
import ak_state  # noqa: E402 - import follows the sys.path bootstrap above


class _TempCase(unittest.TestCase):
    """Base test case providing a resolved temporary directory."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tmp = Path(self._tempdir.name).resolve()


class ReadFlagsAndLinkEntryTest(_TempCase):
    """`read_flags` and `is_link_entry` handle POSIX and Windows-shaped attributes."""

    def test_constants_and_exception_hierarchy(self) -> None:
        self.assertEqual(ak_files.NAME_MAX, 255)
        self.assertEqual(ak_files.RECORD_ERRORS, (OSError, ak_errors.ReadBackError))
        self.assertTrue(
            issubclass(ak_files.OutsideRunFolderError, ak_errors.AlbumKitError)
        )
        self.assertTrue(issubclass(ak_files.NotRegularFileError, OSError))
        self.assertTrue(issubclass(ak_files.SwappedFileError, OSError))
        self.assertIsInstance(ak_files.LINK_REFUSED, str)
        self.assertIsInstance(ak_files.FOLDERS_SYNC, bool)
        self.assertIsInstance(ak_files.LINKS_READ_EXTENDED, bool)

    def test_read_flags_reads_o_binary_dynamically(self) -> None:
        base = ak_files.read_flags()
        self.assertEqual(base & os.O_RDONLY, os.O_RDONLY)
        sentinel = 0x8000
        with mock.patch.object(os, "O_BINARY", sentinel, create=True):
            self.assertEqual(ak_files.read_flags() & sentinel, sentinel)

    def test_is_link_entry_regular_symlink_and_reparse_tags(self) -> None:
        regular = self.tmp / "a.txt"
        regular.write_bytes(b"ok")
        link = self.tmp / "link.txt"
        os.symlink(regular, link)
        self.assertFalse(ak_files.is_link_entry(os.lstat(regular)))
        self.assertTrue(ak_files.is_link_entry(os.lstat(link)))
        surrogate = SimpleNamespace(st_mode=stat.S_IFDIR, st_reparse_tag=0xA0000003)
        self.assertTrue(ak_files.is_link_entry(surrogate))  # type: ignore[arg-type]
        cloud = SimpleNamespace(st_mode=stat.S_IFREG, st_reparse_tag=0x9000001A)
        self.assertFalse(ak_files.is_link_entry(cloud))  # type: ignore[arg-type]


class ReadAndOpenRegularTest(_TempCase):
    """`read_regular` and `open_regular` refuse non-regular files, links, and swaps."""

    def test_read_regular_reads_all_and_limit_and_follows_link(self) -> None:
        target = self.tmp / "song.bin"
        target.write_bytes(b"abcdef")
        link = self.tmp / "alias.bin"
        os.symlink(target, link)
        self.assertEqual(ak_files.read_regular(target), b"abcdef")
        self.assertEqual(ak_files.read_regular(target, 3), b"abc")
        self.assertEqual(ak_files.read_regular(link, follow=True), b"abcdef")

    def test_read_regular_without_follow_refuses_symlink(self) -> None:
        target = self.tmp / "song.bin"
        target.write_bytes(b"x")
        link = self.tmp / "alias.bin"
        os.symlink(target, link)
        with self.assertRaises(OSError) as ctx:
            ak_files.read_regular(link, follow=False)
        self.assertEqual(ctx.exception.errno, errno.ELOOP)
        self.assertEqual(ctx.exception.strerror, ak_files.LINK_REFUSED)

    def test_read_regular_refuses_directory(self) -> None:
        folder = self.tmp / "sub"
        folder.mkdir()
        with self.assertRaises(ak_files.NotRegularFileError) as ctx:
            ak_files.read_regular(folder)
        self.assertIn("sub", str(ctx.exception))

    def test_read_regular_refuses_non_regular_descriptor_after_open(self) -> None:
        target = self.tmp / "swap.bin"
        target.write_bytes(b"data")
        fifo_stat = SimpleNamespace(st_mode=stat.S_IFIFO | 0o600, st_dev=1, st_ino=2)
        with (
            mock.patch.object(os, "fstat", return_value=fifo_stat),
            self.assertRaises(ak_files.NotRegularFileError),
        ):
            ak_files.read_regular(target)

    def test_read_regular_refuses_swapped_file_when_not_following(self) -> None:
        target = self.tmp / "swap.bin"
        target.write_bytes(b"data")
        other = self.tmp / "other.bin"
        other.write_bytes(b"other")
        other_stat = os.lstat(other)
        with (
            mock.patch.object(os, "fstat", return_value=other_stat),
            self.assertRaises(ak_files.SwappedFileError) as ctx,
        ):
            ak_files.read_regular(target, follow=False)
        self.assertIn("swap.bin", str(ctx.exception))

    def test_read_regular_with_mode_and_stat_regular(self) -> None:
        target = self.tmp / "mode.bin"
        target.write_bytes(b"hello")
        real = os.lstat(target)
        reported = os.stat_result((stat.S_IFREG | 0o640, *real[1:]))
        with mock.patch.object(os, "fstat", return_value=reported):
            data, mode = ak_files.read_regular_with_mode(target, 4, follow=False)
            info = ak_files.stat_regular(target, follow=False)
        self.assertEqual(data, b"hell")
        self.assertEqual(mode, 0o640)
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o640)
        fifo = os.stat_result((stat.S_IFIFO | 0o600, *real[1:]))
        with (
            mock.patch.object(os, "fstat", return_value=fifo),
            self.assertRaises(ak_files.NotRegularFileError),
        ):
            ak_files.stat_regular(target, follow=False)

    def test_open_regular_read_and_update_and_missing(self) -> None:
        target = self.tmp / "track.bin"
        target.write_bytes(b"hello")
        with ak_files.open_regular(target, "rb") as handle:
            self.assertEqual(handle.read(), b"hello")
        with ak_files.open_regular(target, "r+b") as handle:
            handle.write(b"HELLO")
        self.assertEqual(target.read_bytes(), b"HELLO")
        with self.assertRaises(FileNotFoundError):
            ak_files.open_regular(self.tmp / "missing.bin", "r+b")

    def test_open_regular_refuses_directory_and_win32_blocking_noop(self) -> None:
        folder = self.tmp / "dir"
        folder.mkdir()
        with self.assertRaises(ak_files.NotRegularFileError):
            ak_files.open_regular(folder, "rb")
        target = self.tmp / "ok.bin"
        target.write_bytes(b"ok")
        with (
            mock.patch.object(sys, "platform", "win32"),
            ak_files.open_regular(target, "rb") as handle,
        ):
            self.assertEqual(handle.read(), b"ok")

    def test_open_regular_honors_pinned_identity(self) -> None:
        target = self.tmp / "track.bin"
        target.write_bytes(b"v1")
        st = target.stat()
        ident = (st.st_dev, st.st_ino)
        with (
            ak_pinned.pinned(target, ident, "swapped"),
            ak_files.open_regular(target, "rb") as handle,
        ):
            self.assertEqual(handle.read(), b"v1")
        wrong_ident = (st.st_dev, st.st_ino + 999)
        with (
            ak_pinned.pinned(target, wrong_ident, "swapped"),
            self.assertRaises(ak_pinned.PinnedFileError),
        ):
            ak_files.open_regular(target, "rb")


class InsideRunFolderAndNamesTest(_TempCase):
    """`inside_run_folder`, `truncate_utf8`, and `fit_name` guard paths and lengths."""

    def test_inside_run_folder_accepts_inside_and_refuses_escape_and_loop(self) -> None:
        run_dir = self.tmp / "run"
        run_dir.mkdir()
        inside = run_dir / "item.bin"
        inside.write_bytes(b"ok")
        self.assertEqual(ak_files.inside_run_folder(run_dir, "item.bin"), inside)

        outside = self.tmp / "secret.bin"
        outside.write_bytes(b"nope")
        escape = run_dir / "escape.bin"
        os.symlink(outside, escape)
        with self.assertRaises(ak_files.OutsideRunFolderError):
            ak_files.inside_run_folder(run_dir, "escape.bin")

        loop = run_dir / "loop.bin"
        os.symlink(loop, loop)
        with self.assertRaises(ak_files.OutsideRunFolderError):
            ak_files.inside_run_folder(run_dir, "loop.bin")

    def test_truncate_utf8_never_splits_multibyte_character(self) -> None:
        # Each 'é' is 2 bytes in UTF-8.
        self.assertEqual(ak_files.truncate_utf8("ééé", 5), "éé")
        self.assertEqual(ak_files.truncate_utf8("abcdef", 3), "abc")

    def test_fit_name_keeps_short_and_hashes_long(self) -> None:
        self.assertEqual(ak_files.fit_name("track", ".bak"), "track.bak")
        stem_a = "a" * 260 + "1"
        stem_b = "a" * 260 + "2"
        fitted_a = ak_files.fit_name(stem_a, ".bak", reserve=10)
        fitted_b = ak_files.fit_name(stem_b, ".bak", reserve=10)
        self.assertLessEqual(len(fitted_a.encode("utf-8")), ak_files.NAME_MAX - 10)
        self.assertTrue(fitted_a.endswith(".bak"))
        self.assertIn("~", fitted_a)
        self.assertNotEqual(fitted_a, fitted_b)
        self.assertEqual(fitted_a, ak_files.fit_name(stem_a, ".bak", reserve=10))


class AtomicWritesAndLinksTest(_TempCase):
    """Atomic writes, folder sync, link replacement, and extended-target decoding."""

    def test_replace_atomically_creates_parents_and_replaces_symlink(self) -> None:
        outside = self.tmp / "outside.txt"
        outside.write_bytes(b"keep")
        nested = self.tmp / "a" / "b" / "target.txt"
        nested.parent.mkdir(parents=True)
        os.symlink(outside, nested)
        ak_files.replace_atomically(nested, b"fresh")
        self.assertFalse(nested.is_symlink())
        self.assertEqual(nested.read_bytes(), b"fresh")
        self.assertEqual(outside.read_bytes(), b"keep")

    def test_replace_atomically_cleans_temp_on_failure(self) -> None:
        target = self.tmp / "target.txt"
        target.write_bytes(b"old")
        with (
            mock.patch.object(os, "replace", side_effect=OSError(errno.EIO, "boom")),
            self.assertRaises(OSError),
        ):
            ak_files.replace_atomically(target, b"new")
        self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual(list(self.tmp.iterdir()), [target])

    def test_sync_folder_handles_disabled_open_fail_einval_and_eio(self) -> None:
        ak_files.sync_folder(self.tmp)
        with mock.patch.object(ak_files, "FOLDERS_SYNC", False):
            ak_files.sync_folder(self.tmp)
        with (
            mock.patch.object(ak_files, "FOLDERS_SYNC", True),
            mock.patch.object(os, "open", side_effect=PermissionError("no")),
        ):
            ak_files.sync_folder(self.tmp)
        with (
            mock.patch.object(ak_files, "FOLDERS_SYNC", True),
            mock.patch.object(os, "open", return_value=42),
            mock.patch.object(os, "close"),
            mock.patch.object(
                os, "fsync", side_effect=OSError(errno.EINVAL, "unsupported")
            ),
        ):
            ak_files.sync_folder(self.tmp)
        with (
            mock.patch.object(ak_files, "FOLDERS_SYNC", True),
            mock.patch.object(os, "open", return_value=42),
            mock.patch.object(os, "close"),
            mock.patch.object(os, "fsync", side_effect=OSError(errno.EIO, "io")),
            self.assertRaises(OSError),
        ):
            ak_files.sync_folder(self.tmp)

    def test_write_confirmed_succeeds_and_raises_on_mismatch(self) -> None:
        target = self.tmp / "confirmed.bin"
        ak_files.write_confirmed(target, b"payload")
        self.assertEqual(target.read_bytes(), b"payload")
        with (
            mock.patch.object(ak_files, "read_regular", return_value=b"corrupt"),
            self.assertRaises(ak_errors.ReadBackError),
        ):
            ak_files.write_confirmed(target, b"payload")

    def test_replace_with_link_succeeds_cleans_temp_and_checks_readback(self) -> None:
        target = self.tmp / "item"
        target.write_bytes(b"old")
        ak_files.replace_with_link(target, "somewhere/else")
        self.assertTrue(target.is_symlink())
        self.assertEqual(ak_files.read_link(target), "somewhere/else")

        with (
            mock.patch.object(os, "replace", side_effect=OSError(errno.EIO, "fail")),
            self.assertRaises(OSError),
        ):
            ak_files.replace_with_link(target, "other")
        self.assertEqual(list(self.tmp.iterdir()), [target])

        with (
            mock.patch.object(ak_files, "read_link", return_value="wrong"),
            self.assertRaises(ak_errors.ReadBackError),
        ):
            ak_files.replace_with_link(target, "expected")

    def test_plain_target_off_and_on_windows_extended_paths(self) -> None:
        with mock.patch.object(ak_files, "LINKS_READ_EXTENDED", False):
            self.assertEqual(ak_files.plain_target(r"\\?\C:\a"), r"\\?\C:\a")
        with mock.patch.object(ak_files, "LINKS_READ_EXTENDED", True):
            self.assertEqual(ak_files.plain_target("relative/path"), "relative/path")
            self.assertEqual(
                ak_files.plain_target(r"\\?\C:\dir\a.mp3"), r"C:\dir\a.mp3"
            )
            self.assertEqual(
                ak_files.plain_target(r"\\?\UNC\srv\share\a.mp3"),
                r"\\srv\share\a.mp3",
            )
            self.assertEqual(
                ak_files.plain_target(r"\\?\unc\srv\share"), r"\\srv\share"
            )
            volume = r"\\?\Volume{1234}\file"
            self.assertEqual(ak_files.plain_target(volume), volume)


class WriteStateFileTest(_TempCase):
    """`ak_state.write_state_file` creates private parents and writes 0o600 files."""

    def test_write_state_file_creates_folder_and_writes_with_private_mode(self) -> None:
        path = self.tmp / "state" / "nested" / "record.json"
        ak_state.write_state_file(path, b'{"ok": true}\n')
        self.assertEqual(path.read_bytes(), b'{"ok": true}\n')
        if os.name == "posix":
            self.assertEqual(
                stat.S_IMODE(path.stat().st_mode), ak_state.STATE_FILE_MODE
            )
            self.assertEqual(
                stat.S_IMODE(path.parent.stat().st_mode), ak_state.STATE_FOLDER_MODE
            )

    def test_write_state_file_propagates_readback_error(self) -> None:
        path = self.tmp / "state" / "record.json"
        with (
            mock.patch.object(
                ak_files,
                "write_confirmed",
                side_effect=ak_errors.ReadBackError("mismatch"),
            ),
            self.assertRaises(ak_errors.ReadBackError),
        ):
            ak_state.write_state_file(path, b"x")


class FilesHardeningTest(_TempCase):
    """Hardening checks for read-back bounds, name truncation, containment, and temp cleanup."""

    def test_write_confirmed_bounds_read_back_to_data_plus_one(self) -> None:
        target = self.tmp / "bounded.bin"
        payload = b"hello"
        with mock.patch.object(
            ak_files, "read_regular", wraps=ak_files.read_regular
        ) as spy:
            ak_files.write_confirmed(target, payload)
        spy.assert_called_once_with(target, len(payload) + 1, follow=False)

    def test_truncate_utf8_non_positive_limit_and_fit_name_too_small_room(self) -> None:
        self.assertEqual(ak_files.truncate_utf8("abcdef", 0), "")
        self.assertEqual(ak_files.truncate_utf8("abcdef", -5), "")
        with self.assertRaises(ValueError):
            ak_files.fit_name("x" * 300, ".mp3", reserve=ak_files.NAME_MAX - 8)

    def test_inside_run_folder_rejects_absolute_and_dot(self) -> None:
        run_dir = self.tmp / "run"
        run_dir.mkdir()
        inside = run_dir / "file.bin"
        inside.write_bytes(b"ok")
        with self.assertRaises(ak_files.OutsideRunFolderError):
            ak_files.inside_run_folder(run_dir, str(inside))
        with self.assertRaises(ak_files.OutsideRunFolderError):
            ak_files.inside_run_folder(run_dir, ".")
        with self.assertRaises(ak_files.OutsideRunFolderError):
            ak_files.inside_run_folder(run_dir, "./")

    def test_sync_folder_passes_directory_and_nonblock_flags(self) -> None:
        opened_flags: list[int] = []
        real_open = os.open

        def _spy_open(path: object, flags: int, *args: int) -> int:
            opened_flags.append(flags)
            return real_open(path, flags, *args)  # type: ignore[arg-type]

        with (
            mock.patch.object(ak_files, "FOLDERS_SYNC", True),
            mock.patch.object(os, "open", side_effect=_spy_open),
        ):
            ak_files.sync_folder(self.tmp)
        self.assertEqual(len(opened_flags), 1)
        expected = getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NONBLOCK", 0)
        self.assertEqual(opened_flags[0] & expected, expected)

    def test_replace_atomically_and_link_do_not_unlink_uncreated_temp(self) -> None:
        target = self.tmp / "item.bin"
        with (
            mock.patch.object(os, "open", side_effect=FileExistsError("exists")),
            mock.patch.object(Path, "unlink") as unlink_spy,
            self.assertRaises(FileExistsError),
        ):
            ak_files.replace_atomically(target, b"data")
        unlink_spy.assert_not_called()

        with (
            mock.patch.object(os, "symlink", side_effect=FileExistsError("exists")),
            mock.patch.object(Path, "unlink") as unlink_spy,
            self.assertRaises(FileExistsError),
        ):
            ak_files.replace_with_link(target, "other")
        unlink_spy.assert_not_called()


if __name__ == "__main__":  # pragma: no cover - standard unittest entry point
    unittest.main()
