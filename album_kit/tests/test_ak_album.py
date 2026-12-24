"""Tests for `ak_album`: album discovery, track selection, locking, and interrupts.

Every test operates inside a temporary directory and uses a `ToolLayout` rather than
hardcoded tool folder names or track extensions.
"""

from __future__ import annotations

import os
import signal
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
import sys  # noqa: E402 - follows _HERE definition for local src bootstrap

sys.path[:0] = [str(_HERE.parent / "src")]

import ak_album  # noqa: E402 - import follows the sys.path bootstrap above
import ak_errors  # noqa: E402 - import follows the sys.path bootstrap above
import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above
import ak_run_folders  # noqa: E402 - import follows the sys.path bootstrap above

_LAYOUT = ak_layout.ToolLayout(
    tool_name="sample_tool",
    run_folder_name=".sample_tool",
    is_track_name=lambda name: name.lower().endswith(".flac"),
    lock_name="album.lock",
    ignored_entries=frozenset({"extras"}),
)


_SHARING = ak_layout.ToolLayout(
    tool_name="sample_art",
    run_folder_name=".sample_art",
    is_track_name=lambda name: name.lower().endswith(".flac"),
    lock_name="album.lock",
    lock_folder_name=".sample_tool",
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


class ResolveAndDiscoveryTest(_TempCase):
    """`resolve_album`, `walk_album`, and `discover_tracks` honor `ToolLayout`."""

    def test_resolve_album_accepts_dir_and_symlinked_dir_refuses_file(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        link = self.tmp / "alias"
        os.symlink(album, link)
        self.assertEqual(ak_album.resolve_album(album), album)
        self.assertEqual(ak_album.resolve_album(link), album)

        file_path = self.tmp / "not_a_dir"
        file_path.write_bytes(b"x")
        with self.assertRaises(ak_errors.AlbumUnusableError):
            ak_album.resolve_album(file_path)
        with self.assertRaises(ak_errors.AlbumUnusableError):
            ak_album.resolve_album(self.tmp / "missing")

    def test_walk_album_finds_tracks_skips_hidden_ignored_and_reports_links(
        self,
    ) -> None:
        album = self.tmp / "album"
        (album / "disc2").mkdir(parents=True)
        (album / "disc1").mkdir()
        (album / ".hidden").mkdir()
        (album / "extras").mkdir()
        t2 = album / "disc2" / "02.FLAC"
        t1 = album / "disc1" / "01.flac"
        t2.write_bytes(b"a")
        t1.write_bytes(b"b")
        (album / "notes.txt").write_bytes(b"c")
        (album / ".hidden" / "secret.flac").write_bytes(b"d")
        (album / "extras" / "bonus.flac").write_bytes(b"e")

        outside_dir = self.tmp / "outside_dir"
        outside_dir.mkdir()
        (outside_dir / "ext.flac").write_bytes(b"f")
        outside_track = self.tmp / "ext.flac"
        outside_track.write_bytes(b"g")
        outside_note = self.tmp / "ext.txt"
        outside_note.write_bytes(b"h")

        link_dir = album / "linked_dir"
        link_track = album / "linked.flac"
        link_note = album / "linked.txt"
        os.symlink(outside_dir, link_dir)
        os.symlink(outside_track, link_track)
        os.symlink(outside_note, link_note)

        found = ak_album.walk_album(album, _LAYOUT)
        self.assertEqual(found.tracks, (t1, t2))
        self.assertEqual(found.links, (link_track, link_dir))

    def test_walk_album_skips_non_regular_track_and_passes_onerror(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        fifo = album / "pipe.flac"
        if sys.platform != "win32":
            os.mkfifo(fifo)
        else:  # pragma: no cover - POSIX-only mkfifo; non-regular dir stands in on Windows
            fifo.mkdir()
        seen_errors: list[OSError] = []

        def fake_walk(
            top: Path,
            *,
            onerror: object = None,
            followlinks: bool = False,
        ) -> list[tuple[str, list[str], list[str]]]:
            if callable(onerror):
                onerror(PermissionError("unreadable"))
            return [(str(top), [], ["pipe.flac"])]

        with mock.patch.object(os, "walk", side_effect=fake_walk):
            found = ak_album.walk_album(album, _LAYOUT, onerror=seen_errors.append)
        self.assertEqual(found.tracks, ())
        self.assertEqual(found.links, ())
        self.assertEqual(len(seen_errors), 1)

    def test_discover_tracks_returns_found_and_reports_empty_and_links(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        with self.assertRaises(ak_errors.AlbumUnusableError) as ctx_none:
            ak_album.discover_tracks(album, _LAYOUT)
        self.assertNotIn("link", str(ctx_none.exception))

        outside = self.tmp / "a.flac"
        outside.write_bytes(b"x")
        os.symlink(outside, album / "one.flac")
        with self.assertRaises(ak_errors.AlbumUnusableError) as ctx_one:
            ak_album.discover_tracks(album, _LAYOUT)
        self.assertIn("(1 link skipped)", str(ctx_one.exception))

        os.symlink(outside, album / "two.flac")
        with self.assertRaises(ak_errors.AlbumUnusableError) as ctx_two:
            ak_album.discover_tracks(album, _LAYOUT)
        self.assertIn("(2 links skipped)", str(ctx_two.exception))

        real = album / "real.flac"
        real.write_bytes(b"y")
        found = ak_album.discover_tracks(album, _LAYOUT)
        self.assertEqual(found.tracks, (real,))


class SelectionAndLockTest(_TempCase):
    """`album_relative`, `track_selection`, and `album_lock`."""

    def test_album_relative_and_track_selection(self) -> None:
        album = self.tmp / "album"
        (album / "sub").mkdir(parents=True)
        t1 = album / "sub" / "01.flac"
        t2 = album / "02.flac"
        t1.write_bytes(b"1")
        t2.write_bytes(b"2")
        outside = self.tmp / "outside.flac"
        outside.write_bytes(b"3")

        self.assertEqual(ak_album.album_relative(album, t1), "sub/01.flac")
        with self.assertRaises(ak_errors.AlbumUnusableError):
            ak_album.album_relative(album, outside)

        found = ak_album.discover_tracks(album, _LAYOUT)
        self.assertEqual(ak_album.track_selection(album, found, None), found.tracks)
        self.assertEqual(ak_album.track_selection(album, found, t1), (t1,))
        not_a_track = album / "readme.txt"
        not_a_track.write_bytes(b"hi")
        with self.assertRaises(ak_errors.AlbumUnusableError):
            ak_album.track_selection(album, found, not_a_track)

    def test_album_lock_of_a_sharing_layout_takes_the_other_folders_lock(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        seen: list[Path] = []

        def acquire(path: Path) -> _FakeLock:
            seen.append(path)
            return _FakeLock()

        with ak_album.album_lock(album, _SHARING, acquire=acquire) as lock_path:
            self.assertEqual(lock_path, album / ".sample_tool" / "album.lock")
        self.assertEqual(seen, [album / ".sample_tool" / "album.lock"])
        self.assertFalse((album / ".sample_art").exists())

    def test_album_lock_of_a_sharing_layout_refuses_a_linked_lock_folder(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        outside = self.tmp / "outside"
        outside.mkdir()
        os.symlink(outside, album / ".sample_tool")
        with self.assertRaises(ak_run_folders.RunFolderLinkError):
            with ak_album.album_lock(album, _SHARING, acquire=lambda _p: _FakeLock()):
                pass  # pragma: no cover - unreachable because the link is refused

    def test_album_lock_acquires_releases_and_refuses_held_or_linked(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        held = _FakeLock()
        seen_paths: list[Path] = []

        def acquire_ok(path: Path) -> _FakeLock:
            seen_paths.append(path)
            return held

        with ak_album.album_lock(album, _LAYOUT, acquire=acquire_ok) as lock_path:
            expected = album / _LAYOUT.run_folder_name / _LAYOUT.lock_name
            self.assertEqual(lock_path, expected)
            self.assertEqual(held.released, 0)
        self.assertEqual(held.released, 1)
        self.assertEqual(seen_paths, [expected])

        with self.assertRaises(ak_album.LockHeldError):
            with ak_album.album_lock(album, _LAYOUT, acquire=lambda _p: None):
                pass  # pragma: no cover - unreachable because acquire returns None
        self.assertTrue(issubclass(ak_album.LockHeldError, ak_errors.AlbumKitError))

        outside = self.tmp / "outside"
        outside.mkdir()
        os.symlink(outside, album / _LAYOUT.run_folder_name)
        called = False

        def should_not_run(path: Path) -> _FakeLock:  # pragma: no cover - refused first
            nonlocal called
            called = True
            return _FakeLock()

        with self.assertRaises(ak_run_folders.RunFolderLinkError):
            with ak_album.album_lock(album, _LAYOUT, acquire=should_not_run):
                pass  # pragma: no cover - unreachable because link is refused
        self.assertFalse(called)

    def test_walk_album_skips_non_dot_lock_folder_and_rechecks_entered_dir(
        self,
    ) -> None:
        custom = ak_layout.ToolLayout(
            tool_name="sample_tool",
            run_folder_name=".sample_run",
            is_track_name=lambda name: name.endswith(".flac"),
            lock_folder_name="shared_locks",
        )
        album = self.tmp / "album"
        (album / "shared_locks").mkdir(parents=True)
        (album / "shared_locks" / "01.flac").write_bytes(b"ignored")
        (album / "02.flac").write_bytes(b"real")
        found = ak_album.walk_album(album, custom)
        self.assertEqual(found.tracks, (album / "02.flac",))

        # A folder swapped for a symlink after os.walk listed it is not read.
        raced_album = self.tmp / "raced_walk"
        sub = raced_album / "sub"
        sub.mkdir(parents=True)
        (raced_album / "02.flac").write_bytes(b"real")
        (sub / "03.flac").write_bytes(b"real")
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "04.flac").write_bytes(b"ext")
        real_walk = os.walk

        def _raced_walk(
            top: Path,
            onerror: object = None,
            followlinks: bool = False,
        ) -> list[tuple[str, list[str], list[str]]]:
            entries = list(real_walk(top, followlinks=followlinks))
            # Replace sub with a symlink before walk_album processes sub's entry.
            (sub / "03.flac").unlink()
            sub.rmdir()
            os.symlink(outside, sub)
            return entries

        with mock.patch.object(os, "walk", side_effect=_raced_walk):
            found_raced = ak_album.walk_album(raced_album, custom)
        self.assertEqual(found_raced.tracks, (raced_album / "02.flac",))

        # Vanished subdir and vanished entry during walk are skipped cleanly.
        fake_walk = [
            (str(raced_album), ["gone_dir"], ["gone.flac", "02.flac"]),
            (str(raced_album / "gone_dir"), [], ["05.flac"]),
        ]
        with mock.patch.object(os, "walk", return_value=fake_walk):
            found_gone = ak_album.walk_album(raced_album, custom)
        self.assertEqual(found_gone.tracks, (raced_album / "02.flac",))

    def test_album_relative_handles_symlink_loop_without_runtime_error(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        loop = album / "loop"
        os.symlink(loop, loop)
        with self.assertRaises(ak_errors.AlbumUnusableError):
            ak_album.album_relative(album, loop)

    def test_album_lock_default_acquire_and_post_acquire_link_recheck(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        with ak_album.album_lock(album, _LAYOUT) as lock_path:
            self.assertTrue(lock_path.is_file())
            with self.assertRaises(ak_album.LockHeldError):
                with ak_album.album_lock(album, _LAYOUT):
                    pass  # pragma: no cover - unreachable because lock is held
        if sys.platform != "win32":
            self.assertEqual(lock_path.stat().st_mode & 0o077, 0)
            # Non-regular file (FIFO) at lock path is refused and descriptor closed.
            fifo = self.tmp / "lock.fifo"
            os.mkfifo(fifo)
            with self.assertRaises(OSError):
                ak_album.acquire_album_lock(fifo)

        # If a symlink is raced in during acquire, album_lock releases and raises.
        raced_album = self.tmp / "raced_album"
        raced_album.mkdir()
        outside = self.tmp / "outside_lock"
        outside.mkdir()
        held = _FakeLock()

        def _race_acquire(path: Path) -> _FakeLock:
            os.symlink(outside, raced_album / _LAYOUT.run_folder_name)
            return held

        with self.assertRaises(ak_run_folders.RunFolderLinkError):
            with ak_album.album_lock(raced_album, _LAYOUT, acquire=_race_acquire):
                pass  # pragma: no cover - unreachable because post-check refuses
        self.assertEqual(held.released, 1)


class DeferredInterruptTest(unittest.TestCase):
    """`deferred_interrupt` defers SIGINT on the main thread and restores handlers."""

    def test_normal_exit_restores_previous_handler(self) -> None:
        before = signal.getsignal(signal.SIGINT)
        with ak_album.deferred_interrupt():
            during = signal.getsignal(signal.SIGINT)
            self.assertIsNot(during, before)
        self.assertIs(signal.getsignal(signal.SIGINT), before)

    def test_sigint_is_deferred_until_block_ends(self) -> None:
        before = signal.getsignal(signal.SIGINT)
        completed = False
        with self.assertRaises(KeyboardInterrupt):
            with ak_album.deferred_interrupt():
                os.kill(os.getpid(), signal.SIGINT)
                completed = True
        self.assertTrue(completed)
        self.assertIs(signal.getsignal(signal.SIGINT), before)

    def test_noop_when_sigint_ignored_or_off_main_thread(self) -> None:
        with mock.patch.object(signal, "getsignal", return_value=signal.SIG_IGN):
            with mock.patch.object(signal, "signal") as set_signal:
                with ak_album.deferred_interrupt():
                    pass
                set_signal.assert_not_called()

        ran = False

        def worker() -> None:
            nonlocal ran
            with ak_album.deferred_interrupt():
                ran = True

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        self.assertTrue(ran)


if __name__ == "__main__":  # pragma: no cover - standard unittest entry point
    unittest.main()
