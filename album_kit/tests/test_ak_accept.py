"""Tests for `ak_accept`: accepted records, run-folder removal, and library accept walker.

Every test operates inside a temporary directory and uses a custom `ToolLayout` so
nothing depends on hardcoded tool names or lock filenames.
"""

from __future__ import annotations

import hashlib
import os
import stat
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_accept  # noqa: E402 - import follows the sys.path bootstrap above
import ak_album  # noqa: E402 - import follows the sys.path bootstrap above
import ak_errors  # noqa: E402 - import follows the sys.path bootstrap above
import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above
import ak_run_folders  # noqa: E402 - import follows the sys.path bootstrap above

_LAYOUT = ak_layout.ToolLayout(
    tool_name="sample_tool",
    run_folder_name=".sample_tool",
    is_track_name=lambda name: name.lower().endswith(".flac"),
    lock_name="album.lock",
)


class _TempCase(unittest.TestCase):
    """Base test case providing a resolved temporary directory."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tmp = Path(self._tempdir.name).resolve()


class RecordsTest(_TempCase):
    """`records_root`, `make_records_folder`, and `write_records` persist accepted manifests."""

    def test_records_root_uses_xdg_or_home(self) -> None:
        xdg = str(self.tmp / "state")
        self.assertEqual(
            ak_accept.records_root(_LAYOUT, {"XDG_STATE_HOME": xdg}),
            Path(xdg) / "sample_tool" / "accepted",
        )
        home = str(self.tmp / "home")
        self.assertEqual(
            ak_accept.records_root(_LAYOUT, {"HOME": home}),
            Path(home) / ".local" / "state" / "sample_tool" / "accepted",
        )

    def test_make_records_folder_names_exclusively_and_syncs(self) -> None:
        root = self.tmp / "state" / "sample_tool" / "accepted"
        album = self.tmp / "Artist" / "Album"
        album.mkdir(parents=True)
        now = datetime(2026, 10, 1, 12, 30, 0, tzinfo=UTC)
        synced: list[Path] = []

        first = ak_accept.make_records_folder(root, album, now, sync=synced.append)
        second = ak_accept.make_records_folder(root, album, now, sync=synced.append)

        digest = hashlib.sha256(str(album.resolve()).encode("utf-8")).hexdigest()[:16]
        self.assertEqual(first.name, f"20261001T123000Z-{digest}")
        self.assertEqual(second.name, f"20261001T123000Z-{digest}-2")
        self.assertEqual(synced, [root, root])
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(first.stat().st_mode), 0o700)

    def test_write_records_writes_album_and_manifests_and_detects_mismatch(
        self,
    ) -> None:
        folder = self.tmp / "records"
        folder.mkdir()
        album = self.tmp / "album"
        album.mkdir()
        runs = [
            ak_accept.RunRecord("20261001T000000Z", b'{"state":"complete"}'),
            ak_accept.RunRecord("20261002T000000Z", b'{"state":"undone"}'),
        ]

        ak_accept.write_records(folder, album, runs)
        self.assertEqual(
            (folder / ak_accept.ALBUM_FILE).read_bytes(),
            os.fsencode(album.resolve()) + b"\n",
        )
        self.assertEqual(
            (folder / "20261001T000000Z.json").read_bytes(),
            b'{"state":"complete"}',
        )
        self.assertEqual(
            (folder / "20261002T000000Z.json").read_bytes(),
            b'{"state":"undone"}',
        )

        # Corrupt write triggers RecordsReadBackError.
        bad_folder = self.tmp / "records_bad"
        bad_folder.mkdir()

        def corrupt_write(target: Path, data: bytes) -> None:
            target.write_bytes(data + b"!")

        with self.assertRaises(ak_accept.RecordsReadBackError):
            ak_accept.write_records(bad_folder, album, runs, write=corrupt_write)


class RunFolderRemovalTest(_TempCase):
    """`refuse_unsafe_accepting`, `remove_run_folder`, `drop_lock_folder`, `finish_leftover`."""

    def test_refuse_unsafe_accepting_allows_missing_and_dir_refuses_file_and_link(
        self,
    ) -> None:
        ak_accept.refuse_unsafe_accepting(self.tmp / "missing")
        real_dir = self.tmp / "real_dir"
        real_dir.mkdir()
        ak_accept.refuse_unsafe_accepting(real_dir)

        regular = self.tmp / "file"
        regular.write_bytes(b"x")
        with self.assertRaises(ak_accept.UnsafeAcceptingError):
            ak_accept.refuse_unsafe_accepting(regular)

        link = self.tmp / "link"
        os.symlink(real_dir, link)
        with self.assertRaises(ak_accept.UnsafeAcceptingError):
            ak_accept.refuse_unsafe_accepting(link)

    def test_remove_run_folder_whole_and_errors(self) -> None:
        album = self.tmp / "album"
        run_folder = album / _LAYOUT.run_folder_name
        (run_folder / "20261001T000000Z").mkdir(parents=True)

        error = ak_accept.remove_run_folder(album, _LAYOUT, rename_whole=True)
        self.assertIsNone(error)
        self.assertFalse(run_folder.exists())
        self.assertFalse((album / f"{_LAYOUT.run_folder_name}.accepting").exists())

        # Existing leftover raises LeftoverAcceptingError.
        run_folder.mkdir()
        leftover = album / f"{_LAYOUT.run_folder_name}.accepting"
        leftover.mkdir()
        with self.assertRaises(ak_accept.LeftoverAcceptingError):
            ak_accept.remove_run_folder(album, _LAYOUT, rename_whole=True)
        leftover.rmdir()

        # Delete OSError returns error string and leaves .accepting behind.
        def fail_delete(_path: Path) -> None:
            raise OSError("cannot delete")

        error = ak_accept.remove_run_folder(
            album, _LAYOUT, delete=fail_delete, rename_whole=True
        )
        self.assertEqual(error, "cannot delete")
        self.assertTrue(leftover.is_dir())

    def test_remove_run_folder_move_entries_mode_and_default_rename_whole(self) -> None:
        album = self.tmp / "album"
        run_folder = album / _LAYOUT.run_folder_name
        run_folder.mkdir(parents=True)
        (run_folder / _LAYOUT.lock_name).write_bytes(b"")
        (run_folder / "20261002T000000Z").mkdir()
        (run_folder / "20261001T000000Z").mkdir()
        (run_folder / "20261001T000000Z.pruning").mkdir()

        moved_order: list[str] = []
        real_rename = os.rename

        def track_rename(src: Path, dst: Path) -> None:
            moved_order.append(Path(src).name)
            real_rename(src, dst)

        with mock.patch("ak_accept.os.rename", side_effect=track_rename):
            error = ak_accept.remove_run_folder(album, _LAYOUT, rename_whole=False)
        self.assertIsNone(error)
        self.assertEqual(
            moved_order,
            ["20261001T000000Z.pruning", "20261001T000000Z", "20261002T000000Z"],
        )
        self.assertEqual(os.listdir(run_folder), [_LAYOUT.lock_name])

        # Default rename_whole=None uses RENAMES_HELD_FOLDERS.
        with mock.patch.object(ak_accept, "RENAMES_HELD_FOLDERS", True):
            self.assertIsNone(ak_accept.remove_run_folder(album, _LAYOUT))
        self.assertFalse(run_folder.exists())

    def test_drop_lock_folder_all_outcomes(self) -> None:
        album = self.tmp / "album"
        folder = album / _LAYOUT.run_folder_name
        folder.mkdir(parents=True)
        (folder / _LAYOUT.lock_name).write_bytes(b"")
        decided = os.lstat(folder)

        # Extra file -> KEPT_FILLED.
        extra = folder / "extra"
        extra.write_bytes(b"x")
        self.assertEqual(
            ak_accept.drop_lock_folder(album, _LAYOUT, decided),
            ak_accept.KEPT_FILLED,
        )
        extra.unlink()

        # Normal drop removes lock and folder.
        self.assertIsNone(ak_accept.drop_lock_folder(album, _LAYOUT, decided))
        self.assertFalse(folder.exists())

        # Already gone -> None.
        self.assertIsNone(ak_accept.drop_lock_folder(album, _LAYOUT, decided))

        # Swapped for another folder -> KEPT_ANOTHER. The decided folder is recreated
        # and moved aside first, so it still holds its inode: ext4 hands a freed inode
        # number to the next mkdir, which would give the swap the decided identity.
        folder.mkdir()
        decided = os.lstat(folder)
        folder.rename(album / "aside")
        folder.mkdir()
        (folder / _LAYOUT.lock_name).write_bytes(b"")
        self.assertEqual(
            ak_accept.drop_lock_folder(album, _LAYOUT, decided),
            ak_accept.KEPT_ANOTHER,
        )

        # lstat raises non-FileNotFoundError OSError -> returns error text.
        with mock.patch("ak_accept.os.lstat", side_effect=PermissionError("denied")):
            self.assertEqual(
                ak_accept.drop_lock_folder(album, _LAYOUT, decided), "denied"
            )

        # Re-read before unlink: swapped -> KEPT_ANOTHER; gone -> None.
        new_decided = os.lstat(folder)
        with mock.patch.object(ak_accept, "_reads_as_decided", return_value=False):
            self.assertEqual(
                ak_accept.drop_lock_folder(album, _LAYOUT, new_decided),
                ak_accept.KEPT_ANOTHER,
            )
        with mock.patch.object(ak_accept, "_reads_as_decided", return_value=None):
            self.assertIsNone(ak_accept.drop_lock_folder(album, _LAYOUT, new_decided))

        # Re-read after unlink (before rmdir): swapped -> KEPT_ANOTHER; gone -> None.
        with mock.patch.object(
            ak_accept, "_reads_as_decided", side_effect=[True, False]
        ):
            self.assertEqual(
                ak_accept.drop_lock_folder(album, _LAYOUT, new_decided),
                ak_accept.KEPT_ANOTHER,
            )
        (folder / _LAYOUT.lock_name).write_bytes(b"")
        with mock.patch.object(
            ak_accept, "_reads_as_decided", side_effect=[True, None]
        ):
            self.assertIsNone(ak_accept.drop_lock_folder(album, _LAYOUT, new_decided))

        # OSError during unlink returns error string.
        (folder / _LAYOUT.lock_name).write_bytes(b"")
        with mock.patch("ak_accept.os.unlink", side_effect=OSError("locked")):
            self.assertEqual(
                ak_accept.drop_lock_folder(album, _LAYOUT, new_decided), "locked"
            )

        # Direct test of _reads_as_decided FileNotFoundError branch.
        self.assertIsNone(
            ak_accept._reads_as_decided(self.tmp / "nonexistent", new_decided)
        )

    def test_finish_leftover_missing_ok_unsafe_and_error(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        self.assertIsNone(ak_accept.finish_leftover(album, _LAYOUT))

        leftover = album / f"{_LAYOUT.run_folder_name}.accepting"
        leftover.mkdir()
        self.assertIsNone(ak_accept.finish_leftover(album, _LAYOUT))
        self.assertFalse(leftover.exists())

        leftover.mkdir()
        error = ak_accept.finish_leftover(
            album, _LAYOUT, delete=mock.Mock(side_effect=OSError("boom"))
        )
        self.assertEqual(error, "boom")
        leftover.rmdir()

        leftover.write_bytes(b"not a dir")
        with self.assertRaises(ak_accept.UnsafeAcceptingError):
            ak_accept.finish_leftover(album, _LAYOUT)


class LibraryAcceptTest(_TempCase):
    """`refusal_reason`, `AcceptTally`, `format_summary`, and `accept_library`."""

    def test_refusal_reason_maps_known_errors_and_fallback(self) -> None:
        self.assertEqual(
            ak_accept.refusal_reason(ak_album.LockHeldError("held")), "album locked"
        )
        self.assertEqual(
            ak_accept.refusal_reason(ak_run_folders.RunFolderLinkError("link")),
            "linked run folder",
        )
        self.assertEqual(
            ak_accept.refusal_reason(ak_accept.UnsafeAcceptingError("unsafe")),
            "unsafe leftover",
        )
        self.assertEqual(ak_accept.refusal_reason(OSError("io")), "unreadable")
        self.assertEqual(
            ak_accept.refusal_reason(ak_errors.AlbumKitError("other")),
            "could not start",
        )

    def test_accept_library_walks_skips_links_accumulates_tally_and_formats_summary(
        self,
    ) -> None:
        lib = self.tmp / "library"
        cleared_album = lib / "ArtistA" / "Cleared"
        no_run_album = lib / "ArtistA" / "NoRun"
        refused_album = lib / "ArtistA" / "Refused"
        errored_album = lib / "ArtistA" / "Errored"
        raised_album = lib / "ArtistA" / "Raised"
        for folder in (
            cleared_album,
            no_run_album,
            refused_album,
            errored_album,
            raised_album,
        ):
            folder.mkdir(parents=True)

        # Symlinked album inside library.
        linked_album = lib / "ArtistA" / "Alias"
        os.symlink(cleared_album, linked_album)

        # Symlinked artist folder pointing inside library.
        linked_artist = lib / "AliasArtist"
        os.symlink(lib / "ArtistA", linked_artist)
        under_linked_artist = linked_artist / "Cleared"

        # Outside library path.
        outside_album = self.tmp / "Outside" / "Album"
        outside_album.mkdir(parents=True)

        def accept_one(album: Path) -> ak_accept.AlbumAcceptOutcome:
            if album == cleared_album:
                return ak_accept.AlbumAcceptOutcome(
                    found=True, at_risk=2, section="cleared section\n"
                )
            if album == no_run_album:
                return ak_accept.AlbumAcceptOutcome(found=False)
            if album == refused_album:
                return ak_accept.AlbumAcceptOutcome(
                    found=True,
                    refusals=frozenset({"unfinished run"}),
                    section="refused section\n",
                )
            if album == errored_album:
                return ak_accept.AlbumAcceptOutcome(found=True, errors=1, at_risk=1)
            raise ak_album.LockHeldError("busy")

        emitted: list[str] = []
        notices: list[str] = []
        tally = ak_accept.accept_library(
            lib,
            [
                cleared_album,
                no_run_album,
                refused_album,
                errored_album,
                raised_album,
                linked_album,
                under_linked_artist,
                outside_album,
            ],
            accept_one,
            apply=False,
            emit=emitted.append,
            notice=notices.append,
        )

        self.assertEqual(tally.albums, 8)
        self.assertEqual(tally.cleared, 1)
        self.assertEqual(tally.no_run, 1)
        self.assertEqual(tally.errors, 1)
        self.assertEqual(tally.at_risk, 2)
        self.assertEqual(tally.skipped, 3)
        self.assertEqual(tally.refused_albums, 2)
        self.assertEqual(dict(tally.refused), {"unfinished run": 1, "album locked": 1})
        self.assertTrue(tally.failed)
        self.assertEqual(len(notices), 3)
        self.assertIn("cleared section\n", emitted)
        self.assertIn("refused section\n", emitted)
        self.assertTrue(any("album locked" in text for text in emitted))

        summary = ak_accept.format_summary(tally, hint="pass --apply")
        self.assertIn("would clear 1", summary)
        self.assertIn("refused by reason:", summary)
        self.assertIn("pass --apply\n", summary)

        # Clean apply pass without emit/notice callbacks and no failures.
        clean_tally = ak_accept.accept_library(
            lib,
            [cleared_album, linked_album, raised_album],
            lambda a: (
                ak_accept.AlbumAcceptOutcome(found=True)
                if a == cleared_album
                else (_ for _ in ()).throw(OSError("unreadable"))
            ),
            apply=True,
        )
        self.assertEqual(clean_tally.cleared, 1)
        self.assertEqual(clean_tally.skipped, 1)
        self.assertEqual(clean_tally.refused_albums, 1)
        clean_ok = ak_accept.AcceptTally(apply=True, albums=1, cleared=1)
        self.assertFalse(clean_ok.failed)
        ok_summary = ak_accept.format_summary(clean_ok, hint="ignored on apply")
        self.assertIn("cleared 1", ok_summary)
        self.assertNotIn("refused by reason:", ok_summary)
        self.assertNotIn("ignored on apply", ok_summary)

    def test_accept_library_skips_symlink_loop_and_isolates_link_check_oserror(
        self,
    ) -> None:
        lib = self.tmp / "library"
        good = lib / "Artist" / "Good"
        blocked = lib / "Artist" / "Blocked"
        good.mkdir(parents=True)
        blocked.mkdir(parents=True)

        loop_a = lib / "Artist" / "LoopA"
        loop_b = lib / "Artist" / "LoopB"
        os.symlink(loop_b, loop_a)
        os.symlink(loop_a, loop_b)

        lib_alias = self.tmp / "library_alias"
        os.symlink(lib, lib_alias)

        real_is_link = ak_accept.is_link_or_junction

        def flaky_is_link(path: Path) -> bool:
            if path == blocked:
                raise PermissionError("cannot stat blocked")
            return real_is_link(path)

        visited: list[Path] = []
        emitted: list[str] = []
        notices: list[str] = []

        def accept_one(album: Path) -> ak_accept.AlbumAcceptOutcome:
            visited.append(album)
            return ak_accept.AlbumAcceptOutcome(found=True)

        with mock.patch.object(ak_accept, "is_link_or_junction", flaky_is_link):
            tally = ak_accept.accept_library(
                lib_alias,
                [loop_a, blocked, good],
                accept_one,
                apply=True,
                emit=emitted.append,
                notice=notices.append,
            )

        self.assertEqual(visited, [good])
        self.assertEqual(tally.albums, 3)
        self.assertEqual(tally.skipped, 1)
        self.assertEqual(tally.refused_albums, 1)
        self.assertEqual(dict(tally.refused), {"unreadable": 1})
        self.assertEqual(tally.cleared, 1)
        self.assertEqual(len(notices), 1)
        self.assertTrue(any("cannot stat blocked" in text for text in emitted))


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
