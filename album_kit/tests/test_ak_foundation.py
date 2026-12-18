"""Tests for album_kit foundation modules: layout, errors, pinned, delete, and state.

Every path is created inside a temporary directory per test; no test touches real user
state folders or files outside its own temporary root.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import stat
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_delete  # noqa: E402 - import follows the sys.path bootstrap above
import ak_errors  # noqa: E402 - import follows the sys.path bootstrap above
import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above
import ak_pinned  # noqa: E402 - import follows the sys.path bootstrap above
import ak_state  # noqa: E402 - import follows the sys.path bootstrap above

#: Bytes written to files outside any deleted folder so tests can confirm they stay untouched.
_KEPT = b"outside folder bytes\n"
#: Windows reparse-point attribute bits for stand-in lstat tests.
_REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT
_FOLDER_REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_DIRECTORY
#: Why pinned tests refuse a swapped file.
_WHY = "not the file planned"
#: Invented home directory used in state_root tests.
_GIVEN_HOME = "/srv/someone"


@dataclasses.dataclass(frozen=True)
class _WindowsStat:
    """A stat result shaped like Windows' os.lstat, carrying st_file_attributes."""

    st_mode: int
    st_dev: int
    st_ino: int
    st_file_attributes: int


def _windows_lstat(
    marked: dict[Path, int],
    mode: dict[Path, int] | None = None,
) -> Callable[[Path], _WindowsStat]:
    """Return an os.lstat stand-in adding *marked* attributes and optional *mode* file types."""
    modes = mode or {}

    def lstat(path: Path) -> _WindowsStat:
        real = os.lstat(path)
        kind = modes.get(path, stat.S_IFMT(real.st_mode))
        return _WindowsStat(
            kind | stat.S_IMODE(real.st_mode),
            real.st_dev,
            real.st_ino,
            marked.get(path, 0),
        )

    return lstat


def _swapped_after(
    folder: Path,
    calls: int,
) -> Callable[[Path], os.stat_result | _WindowsStat]:
    """Return an os.lstat stand-in where *folder* changes inode after *calls* reads."""
    seen = [0]

    def lstat(path: Path) -> os.stat_result | _WindowsStat:
        real = os.lstat(path)
        if path != folder:
            return real
        seen[0] += 1
        if seen[0] <= calls:
            return real
        return _WindowsStat(real.st_mode, real.st_dev, real.st_ino + 1, 0)

    return lstat


def _identity(path: Path) -> ak_pinned.FileIdentity:
    """Return *path*'s (st_dev, st_ino) identity."""
    status = path.stat()
    return (status.st_dev, status.st_ino)


class _TempDirCase(unittest.TestCase):
    """Base test case providing a resolved temporary directory cleaned up after each test."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tmp = Path(self._tempdir.name).resolve()


class ToolLayoutTest(unittest.TestCase):
    """ToolLayout holds validated single-segment path names and a track predicate."""

    def test_valid_layout_with_defaults(self) -> None:
        layout = ak_layout.ToolLayout(
            tool_name="sample_tool",
            run_folder_name=".sample_run",
            is_track_name=lambda name: name.endswith(".flac"),
        )
        self.assertEqual(layout.tool_name, "sample_tool")
        self.assertEqual(layout.run_folder_name, ".sample_run")
        self.assertEqual(layout.lock_name, "lock")
        self.assertEqual(layout.ignored_entries, frozenset())
        self.assertTrue(layout.is_track_name("01.flac"))
        self.assertFalse(layout.is_track_name("01.mp3"))

    def test_valid_layout_with_custom_lock_and_ignored(self) -> None:
        layout = ak_layout.ToolLayout(
            tool_name="sample_tool",
            run_folder_name=".sample_run",
            is_track_name=lambda name: name.endswith(".mp3"),
            lock_name="run.lock",
            ignored_entries=frozenset({".DS_Store", "Thumbs.db"}),
        )
        self.assertEqual(layout.lock_name, "run.lock")
        self.assertEqual(layout.ignored_entries, frozenset({".DS_Store", "Thumbs.db"}))

    def test_layout_is_frozen(self) -> None:
        layout = ak_layout.ToolLayout(
            tool_name="sample_tool",
            run_folder_name=".sample_run",
            is_track_name=lambda name: True,
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            layout.tool_name = "other"  # type: ignore[misc]

    def test_invalid_segments_rejected(self) -> None:
        bad_values = ("", ".", "..", "a/b", "a\\b", "/abs", "\\abs")
        for bad in bad_values:
            with self.subTest(field="tool_name", value=bad):
                with self.assertRaisesRegex(ValueError, "single path segment"):
                    ak_layout.ToolLayout(
                        tool_name=bad,
                        run_folder_name=".run",
                        is_track_name=lambda _: True,
                    )
            with self.subTest(field="run_folder_name", value=bad):
                with self.assertRaisesRegex(ValueError, "single path segment"):
                    ak_layout.ToolLayout(
                        tool_name="tool",
                        run_folder_name=bad,
                        is_track_name=lambda _: True,
                    )
            with self.subTest(field="lock_name", value=bad):
                with self.assertRaisesRegex(ValueError, "single path segment"):
                    ak_layout.ToolLayout(
                        tool_name="tool",
                        run_folder_name=".run",
                        is_track_name=lambda _: True,
                        lock_name=bad,
                    )
            with self.subTest(field="ignored_entries", value=bad):
                with self.assertRaisesRegex(ValueError, "single path segment"):
                    ak_layout.ToolLayout(
                        tool_name="tool",
                        run_folder_name=".run",
                        is_track_name=lambda _: True,
                        ignored_entries=frozenset({"ok.txt", bad}),
                    )


class ErrorsTest(unittest.TestCase):
    """Every domain error inherits from AlbumKitError and Exception."""

    def test_hierarchy(self) -> None:
        self.assertTrue(issubclass(ak_errors.AlbumKitError, Exception))
        subclasses = (
            ak_errors.ManifestSchemaError,
            ak_errors.ConfigError,
            ak_errors.AlbumUnusableError,
            ak_errors.NoRunError,
            ak_errors.UnreadableRunError,
            ak_errors.TrackNotInRunError,
            ak_errors.ReadBackError,
        )
        for cls in subclasses:
            with self.subTest(cls=cls.__name__):
                self.assertTrue(issubclass(cls, ak_errors.AlbumKitError))
                err = cls("detail")
                self.assertEqual(str(err), "detail")


class PinnedTest(_TempDirCase):
    """A pinned path accepts only its pinned file identity and closes refused descriptors."""

    def setUp(self) -> None:
        super().setUp()
        self.track = self.tmp / "track.mp3"
        self.track.write_bytes(b"planned file")
        self.stand_in = self.tmp / "stand-in.mp3"
        self.stand_in.write_bytes(b"other file")

    def _open_checked(self, path: Path) -> bytes:
        fd = os.open(path, os.O_RDONLY)
        ak_pinned.refuse_unless_pinned(fd, path)
        with os.fdopen(fd, "rb") as stream:
            return stream.read()

    def test_unpinned_open_succeeds(self) -> None:
        self.assertEqual(self._open_checked(self.track), b"planned file")

    def test_pinned_matching_file_succeeds(self) -> None:
        with ak_pinned.pinned(self.track, _identity(self.track), _WHY):
            self.assertEqual(self._open_checked(self.track), b"planned file")

    def test_pinned_other_path_is_unaffected(self) -> None:
        with ak_pinned.pinned(self.track, _identity(self.track), _WHY):
            self.assertEqual(self._open_checked(self.stand_in), b"other file")

    def test_swapped_file_is_refused_and_descriptor_closed(self) -> None:
        planned = _identity(self.track)
        os.replace(self.stand_in, self.track)
        fd = os.open(self.track, os.O_RDONLY)
        with (
            ak_pinned.pinned(self.track, planned, _WHY),
            self.assertRaises(ak_pinned.PinnedFileError) as caught,
        ):
            ak_pinned.refuse_unless_pinned(fd, self.track)
        self.assertEqual(str(caught.exception), _WHY)
        self.assertIsInstance(caught.exception, OSError)
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_fstat_error_closes_descriptor_and_reraises(self) -> None:
        fd = os.open(self.track, os.O_RDONLY)
        with (
            ak_pinned.pinned(self.track, _identity(self.track), _WHY),
            mock.patch.object(
                ak_pinned.os, "fstat", side_effect=OSError("stat failed")
            ),
            self.assertRaisesRegex(OSError, "stat failed"),
        ):
            ak_pinned.refuse_unless_pinned(fd, self.track)
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_pin_ends_on_exception(self) -> None:
        planned = _identity(self.track)
        with (
            self.assertRaises(KeyError),
            ak_pinned.pinned(self.track, planned, _WHY),
        ):
            raise KeyError("step failed")
        os.replace(self.stand_in, self.track)
        self.assertEqual(self._open_checked(self.track), b"other file")


class DeleteChooserTest(unittest.TestCase):
    """chosen_delete picks shutil.rmtree when link-safe, else delete_tree."""

    def test_explicit_true_returns_rmtree(self) -> None:
        self.assertIs(
            ak_delete.chosen_delete(avoids_symlink_attacks=True), shutil.rmtree
        )

    def test_explicit_false_returns_delete_tree(self) -> None:
        self.assertIs(
            ak_delete.chosen_delete(avoids_symlink_attacks=False),
            ak_delete.delete_tree,
        )

    def test_none_reads_flag_dynamically(self) -> None:
        for flag, expected in ((True, shutil.rmtree), (False, ak_delete.delete_tree)):
            with self.subTest(flag=flag):
                with mock.patch.object(shutil.rmtree, "avoids_symlink_attacks", flag):
                    self.assertIs(ak_delete.chosen_delete(), expected)

    def test_patched_rmtree_is_chosen(self) -> None:
        with mock.patch.object(shutil, "rmtree") as patched:
            patched.avoids_symlink_attacks = True
            self.assertIs(ak_delete.chosen_delete(), patched)


class DeleteWalkTest(_TempDirCase):
    """delete_tree removes a tree safely without following links or crossing swaps."""

    def setUp(self) -> None:
        super().setUp()
        self.doomed = self.tmp / "doomed"
        (self.doomed / "sub" / "deeper").mkdir(parents=True)
        (self.doomed / "top.bin").write_bytes(b"top\n")
        (self.doomed / "sub" / "middle.bin").write_bytes(b"middle\n")
        (self.doomed / "sub" / "deeper" / "bottom.bin").write_bytes(b"bottom\n")
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        self.kept = self.outside / "keep.bin"
        self.kept.write_bytes(_KEPT)

    def _assert_outside_untouched(self) -> None:
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ["keep.bin"])
        self.assertEqual(self.kept.read_bytes(), _KEPT)

    def test_plain_tree_deleted(self) -> None:
        ak_delete.delete_tree(self.doomed)
        self.assertFalse(os.path.lexists(self.doomed))

    def test_symlink_to_outside_folder_removed_as_link(self) -> None:
        (self.doomed / "out").symlink_to(self.outside, target_is_directory=True)
        ak_delete.delete_tree(self.doomed)
        self.assertFalse(os.path.lexists(self.doomed))
        self._assert_outside_untouched()

    def test_symlink_to_outside_file_removed_as_link(self) -> None:
        (self.doomed / "out.bin").symlink_to(self.kept)
        ak_delete.delete_tree(self.doomed)
        self.assertFalse(os.path.lexists(self.doomed))
        self._assert_outside_untouched()

    def test_nested_symlinks_removed_as_links(self) -> None:
        deeper = self.doomed / "sub" / "deeper"
        (deeper / "out").symlink_to(self.outside, target_is_directory=True)
        (deeper / "out.bin").symlink_to(self.kept)
        ak_delete.delete_tree(self.doomed)
        self.assertFalse(os.path.lexists(self.doomed))
        self._assert_outside_untouched()

    def test_dangling_symlink_removed(self) -> None:
        (self.doomed / "gone").symlink_to(self.tmp / "missing")
        ak_delete.delete_tree(self.doomed)
        self.assertFalse(os.path.lexists(self.doomed))

    def test_symlink_at_top_refused(self) -> None:
        top = self.tmp / "top-link"
        top.symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(ak_delete.TreeChangedError) as caught:
            ak_delete.delete_tree(top)
        self.assertIsInstance(caught.exception, OSError)
        self.assertIn("top-link", str(caught.exception))
        self.assertTrue(top.is_symlink())
        self._assert_outside_untouched()

    def test_file_at_top_refused(self) -> None:
        with self.assertRaises(ak_delete.TreeChangedError):
            ak_delete.delete_tree(self.kept)
        self._assert_outside_untouched()

    def test_missing_top_raises_file_not_found(self) -> None:
        with self.assertRaises(FileNotFoundError):
            ak_delete.delete_tree(self.tmp / "missing")

    def test_windows_junction_removed_without_entering(self) -> None:
        junction = self.doomed / "junction"
        junction.mkdir()
        ak_delete.delete_tree(
            self.doomed,
            lstat=_windows_lstat({junction: _FOLDER_REPARSE}),
        )
        self.assertFalse(os.path.lexists(self.doomed))

    def test_windows_nonempty_junction_never_entered(self) -> None:
        junction = self.doomed / "junction"
        junction.mkdir()
        inside = junction / "inside.bin"
        inside.write_bytes(_KEPT)
        with self.assertRaises(OSError):
            ak_delete.delete_tree(
                self.doomed,
                lstat=_windows_lstat({junction: _FOLDER_REPARSE}),
            )
        self.assertEqual(inside.read_bytes(), _KEPT)

    def test_windows_folder_symlink_removed_with_rmdir(self) -> None:
        link = self.doomed / "folder-link"
        link.mkdir()
        lstat = _windows_lstat({link: _FOLDER_REPARSE}, {link: stat.S_IFLNK})
        ak_delete.delete_tree(self.doomed, lstat=lstat)
        self.assertFalse(os.path.lexists(self.doomed))

    def test_windows_reparse_file_unlinked(self) -> None:
        marked = self.doomed / "top.bin"
        ak_delete.delete_tree(
            self.doomed,
            lstat=_windows_lstat({marked: _REPARSE}),
        )
        self.assertFalse(os.path.lexists(self.doomed))

    def test_windows_junction_at_top_refused(self) -> None:
        with self.assertRaises(ak_delete.TreeChangedError):
            ak_delete.delete_tree(
                self.doomed,
                lstat=_windows_lstat({self.doomed: _FOLDER_REPARSE}),
            )
        self.assertTrue((self.doomed / "top.bin").is_file())

    def test_swapped_folders_refused_at_each_checkpoint(self) -> None:
        sub = self.doomed / "sub"
        deeper = sub / "deeper"
        cases = (
            ("before_list", sub, 1, sub / "middle.bin"),
            ("during_list", sub, 2, sub / "middle.bin"),
            ("before_remove_entry", self.doomed, 3, self.doomed / "top.bin"),
            ("before_rmdir", deeper, 4, deeper),
        )
        for label, folder, calls, preserved in cases:
            with self.subTest(checkpoint=label):
                with self.assertRaises(ak_delete.TreeChangedError) as caught:
                    ak_delete.delete_tree(
                        self.doomed,
                        lstat=_swapped_after(folder, calls),
                    )
                self.assertIn(folder.name, str(caught.exception))
                self.assertTrue(os.path.lexists(preserved))
                # Rebuild the tree for the next subTest.
                shutil.rmtree(self.doomed)
                (self.doomed / "sub" / "deeper").mkdir(parents=True)
                (self.doomed / "top.bin").write_bytes(b"top\n")
                (self.doomed / "sub" / "middle.bin").write_bytes(b"middle\n")
                (self.doomed / "sub" / "deeper" / "bottom.bin").write_bytes(b"bottom\n")

    def test_predicates_directly(self) -> None:
        dir_stat = os.lstat(self.doomed)
        other_dir = os.lstat(self.outside)
        file_stat = os.lstat(self.kept)
        self.assertFalse(ak_delete.is_link(dir_stat))
        self.assertTrue(ak_delete.is_folder(dir_stat))
        self.assertFalse(ak_delete.is_folder(file_stat))
        self.assertTrue(ak_delete.same_folder(dir_stat, dir_stat))
        self.assertFalse(ak_delete.same_folder(dir_stat, other_dir))


class StateTest(_TempDirCase):
    """state_root follows XDG_STATE_HOME/HOME rules and make_state_folder creates 0o700 dirs."""

    def test_constants(self) -> None:
        self.assertEqual(ak_state.STATE_ENV, "XDG_STATE_HOME")
        self.assertEqual(ak_state.HOME_ENV, "HOME")
        self.assertEqual(ak_state.HOME_STATE_DIR, Path(".local") / "state")
        self.assertEqual(ak_state.STATE_FILE_MODE, 0o600)
        self.assertEqual(ak_state.STATE_FOLDER_MODE, 0o700)

    def test_absolute_state_home_wins(self) -> None:
        state = self.tmp / "state"
        environ = {"XDG_STATE_HOME": str(state), "HOME": _GIVEN_HOME}
        self.assertEqual(ak_state.state_root(environ), state)

    def test_relative_or_empty_state_home_uses_given_home(self) -> None:
        fallback = Path(_GIVEN_HOME) / ".local" / "state"
        for value in ("relative/state", ""):
            with self.subTest(value=value):
                environ = {"XDG_STATE_HOME": value, "HOME": _GIVEN_HOME}
                self.assertEqual(ak_state.state_root(environ), fallback)

    def test_missing_or_empty_home_uses_process_home(self) -> None:
        expected = Path.home() / ".local" / "state"
        self.assertEqual(ak_state.state_root({}), expected)
        self.assertEqual(ak_state.state_root({"HOME": ""}), expected)

    def test_make_state_folder_creates_parents_at_0700(self) -> None:
        target = self.tmp / "a" / "b" / "c"
        ak_state.make_state_folder(target)
        self.assertTrue(target.is_dir())
        if sys.platform != "win32":
            for folder in (self.tmp / "a", self.tmp / "a" / "b", target):
                mode = stat.S_IMODE(folder.stat().st_mode)
                self.assertEqual(mode & 0o077, 0)

    def test_make_state_folder_preserves_existing_directory(self) -> None:
        existing = self.tmp / "existing"
        existing.mkdir(mode=0o755)
        before_mode = stat.S_IMODE(existing.stat().st_mode)
        ak_state.make_state_folder(existing)
        self.assertEqual(stat.S_IMODE(existing.stat().st_mode), before_mode)

    def test_make_state_folder_file_in_way_raises(self) -> None:
        blocker = self.tmp / "blocker"
        blocker.write_bytes(b"file")
        with self.assertRaises(FileExistsError):
            ak_state.make_state_folder(blocker)


if __name__ == "__main__":  # pragma: no cover - run directly, outside the gate
    unittest.main()
