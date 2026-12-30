"""Hardening tests for ``ld_global.run_triage``: links, reparse points, size cap, and terminal escaping."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
if str(_DOCK_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "src"))

import ld_global  # noqa: E402 - sibling src/ inserted above


class TriageHardeningTest(unittest.TestCase):
    """``run_triage`` refuses links/reparse points, bounds JSON reads, and escapes output."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        self.library = self.home / "Music"
        self.library.mkdir()

    def _write_json(self, path: Path, payload: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8", newline="\n")

    def test_triage_refuses_reparse_points_and_symlinks(self) -> None:
        album = self.library / "Artist" / "Album"
        run_dir = album / ".lyricsmith"
        run_sub = run_dir / "20260301T000000Z"
        manifest = run_sub / "manifest.json"
        self._write_json(
            manifest,
            {
                "schema": 1,
                "tracks": [
                    {
                        "path": "SECRET.mp3",
                        "after": {
                            "status": "error",
                            "error": {"stage": "fetch", "message": "leaked"},
                        },
                    }
                ],
            },
        )
        real_lstat = Path.lstat
        reparse_flag = 0x0400

        class _FakeReparseStat:
            def __init__(self, base: object) -> None:
                self.st_mode = getattr(base, "st_mode")
                self.st_dev = getattr(base, "st_dev")
                self.st_ino = getattr(base, "st_ino")
                self.st_file_attributes = reparse_flag

        for target in (album, run_dir, run_sub, manifest):
            with self.subTest(reparse_target=target.name):

                def fake_lstat(path: Path, blocked: Path = target) -> object:
                    info = real_lstat(path)
                    if path == blocked:
                        return _FakeReparseStat(info)
                    return info

                buf = io.StringIO()
                with mock.patch.object(Path, "lstat", fake_lstat):
                    code = ld_global.run_triage(library=self.library, stream=buf)
                self.assertEqual(code, 0)
                self.assertNotIn("SECRET.mp3", buf.getvalue())

    def test_triage_refuses_nonexistent_and_non_file_candidates(self) -> None:
        run_dir = self.library / "Artist" / "Album" / ".lyricsmith"
        run_sub = run_dir / "20260301T000000Z"
        run_sub.mkdir(parents=True)
        # Missing manifest.json (lstat OSError branch in _is_plain_file).
        self.assertIsNone(ld_global._newest_json(run_dir, "manifest.json"))
        # A directory named manifest.json is refused as not a regular file.
        (run_sub / "manifest.json").mkdir()
        self.assertIsNone(ld_global._newest_json(run_dir, "manifest.json"))
        # Non-directory entry directly under .lyricsmith is skipped.
        (run_dir / "stray.txt").write_text("x", encoding="utf-8", newline="\n")
        self.assertIsNone(ld_global._newest_json(run_dir, "manifest.json"))

    def test_triage_refuses_oversized_json_record(self) -> None:
        album = self.library / "Artist" / "Huge"
        manifest = album / ".lyricsmith" / "20260301T000000Z" / "manifest.json"
        self._write_json(
            manifest,
            {
                "schema": 1,
                "tracks": [
                    {
                        "path": "01 Big.mp3",
                        "after": {
                            "status": "error",
                            "error": {"stage": "fetch", "message": "x" * 600},
                        },
                    }
                ],
            },
        )
        buf = io.StringIO()
        with mock.patch.object(ld_global, "MAX_TRIAGE_JSON_BYTES", 256):
            code = ld_global.run_triage(library=self.library, stream=buf)
        self.assertEqual(code, 0)
        self.assertNotIn("01 Big.mp3", buf.getvalue())
        self.assertEqual(
            buf.getvalue().splitlines()[-2],
            "triage: 1 albums · 0 low confidence · 0 not sung · 0 flagged · 0 errors · 1 unreadable",
        )

    def test_triage_skips_oversized_integer_and_deeply_nested_json(self) -> None:
        big_int_manifest = (
            self.library
            / "Artist"
            / "OversizedInt"
            / ".lyricsmith"
            / "20260301T000000Z"
            / "manifest.json"
        )
        big_int_manifest.parent.mkdir(parents=True, exist_ok=True)
        big_int_manifest.write_text(
            '{"schema": 1, "big": ' + ("9" * 5000) + "}",
            encoding="utf-8",
            newline="\n",
        )
        nested_manifest = (
            self.library
            / "Artist"
            / "DeepNesting"
            / ".lyricsmith"
            / "20260301T000000Z"
            / "manifest.json"
        )
        nested_manifest.parent.mkdir(parents=True, exist_ok=True)
        nested_manifest.write_text(
            ("[" * 2000) + ("]" * 2000),
            encoding="utf-8",
            newline="\n",
        )
        buf = io.StringIO()
        code = ld_global.run_triage(library=self.library, stream=buf)
        self.assertEqual(code, 0)
        self.assertEqual(
            buf.getvalue().splitlines()[-2],
            "triage: 2 albums · 0 low confidence · 0 not sung · 0 flagged · 0 errors · 2 unreadable",
        )

    @unittest.skipIf(os.name == "nt", "POSIX symlink test")
    def test_triage_refuses_real_posix_symlinks(self) -> None:
        outside = self.home / "outside"
        outside_manifest = outside / "manifest.json"
        self._write_json(
            outside_manifest,
            {
                "schema": 1,
                "tracks": [
                    {
                        "path": "SECRET.mp3",
                        "after": {
                            "status": "error",
                            "error": {"stage": "fetch", "message": "leaked"},
                        },
                    }
                ],
            },
        )
        outside_run = outside / "run_root"
        (outside_run / "20260301T000000Z").mkdir(parents=True)
        (outside_run / "20260301T000000Z" / "manifest.json").write_text(
            outside_manifest.read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
        )

        # Symlinked manifest.json inside a real album run.
        album_file = self.library / "Artist" / "LinkFile"
        run_sub = album_file / ".lyricsmith" / "20260301T000000Z"
        run_sub.mkdir(parents=True)
        os.symlink(outside_manifest, run_sub / "manifest.json")

        # Symlinked .lyricsmith folder inside a real album.
        album_run = self.library / "Artist" / "LinkRun"
        album_run.mkdir(parents=True)
        os.symlink(outside_run, album_run / ".lyricsmith")

        # Symlinked album folder pointing outside library.
        outside_album = outside / "external_album"
        (outside_album / ".lyricsmith" / "20260301T000000Z").mkdir(parents=True)
        (
            outside_album / ".lyricsmith" / "20260301T000000Z" / "manifest.json"
        ).write_text(
            outside_manifest.read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
        )
        os.symlink(outside_album, self.library / "Artist" / "LinkAlbum")

        buf = io.StringIO()
        code = ld_global.run_triage(library=self.library, stream=buf)
        self.assertEqual(code, 0)
        self.assertNotIn("SECRET.mp3", buf.getvalue())

    def test_triage_escapes_terminal_control_characters_in_output(self) -> None:
        album = self.library / "Artist" / "Album\u202eEvil"
        self._write_json(
            album / ".lyricsmith" / "20260301T000000Z" / "manifest.json",
            {
                "schema": 1,
                "tracks": [
                    {
                        "path": "01 \x1b[31mRed\x1b[0m\r\nFake.mp3",
                        "after": {
                            "status": "error",
                            "error": {
                                "stage": "fetch\x1b]0;title\x07",
                                "message": "bad\u202eoverride",
                            },
                        },
                    }
                ],
            },
        )
        self._write_json(
            album / ".lyricsmith" / "sync" / "20260301T000000Z" / "record.json",
            {
                "schema": 1,
                "tracks": [
                    {
                        "path": "02 \x1b[32mSyncTrack\x1b[0m.mp3",
                        "outcome": "low confidence: time by hand",
                        "reason": [{"line": "sync\x1b]0;hdr\x07\r\n\u202edetail"}],
                    },
                    {
                        "path": "03 Err.mp3",
                        "outcome": "ERROR: \x1b[33mboom\x1b[0m",
                    },
                ],
            },
        )
        buf = io.StringIO()
        code = ld_global.run_triage(library=self.library, stream=buf)
        self.assertEqual(code, 0)
        output = buf.getvalue()
        self.assertNotIn("\x1b", output)
        self.assertNotIn("\x07", output)
        self.assertNotIn("\r", output)
        self.assertNotIn("\u202e", output)
        self.assertIn(r"Artist/Album\u202eEvil", output)
        self.assertIn(r"\x1b[31mRed\x1b[0m", output)
        self.assertIn(r"\u202eoverride", output)
        self.assertIn(r"\x1b[32mSyncTrack\x1b[0m", output)
        self.assertIn(r"\u202edetail", output)
        self.assertIn(r"\x1b[33mboom\x1b[0m", output)

        err = io.StringIO()
        bad_root = self.library / "missing-\x1b[31mred"
        self.assertEqual(
            ld_global.run_triage(
                library=bad_root, stream=io.StringIO(), err_stream=err
            ),
            2,
        )
        self.assertNotIn("\x1b", err.getvalue())
        self.assertIn(r"\x1b[31mred", err.getvalue())

    def test_triage_reveal_refuses_traversal_and_absolute_paths(self) -> None:
        album = self.library / "Artist" / "Traversal"
        outside_file = self.home / "outside.mp3"
        outside_file.write_bytes(b"secret")
        self._write_json(
            album / ".lyricsmith" / "20260301T000000Z" / "manifest.json",
            {
                "schema": 1,
                "tracks": [
                    {
                        "path": "../../outside.mp3",
                        "after": {
                            "status": "error",
                            "error": {"stage": "fetch", "message": "boom"},
                        },
                    },
                    {
                        "path": str(outside_file.resolve()),
                        "after": {
                            "status": "error",
                            "error": {"stage": "fetch", "message": "boom"},
                        },
                    },
                ],
            },
        )
        buf = io.StringIO()
        code = ld_global.run_triage(library=self.library, stream=buf)
        self.assertEqual(code, 0)
        record_line = next(
            line.removeprefix("dock-record: ")
            for line in buf.getvalue().splitlines()
            if line.startswith("dock-record: ")
        )
        items = json.loads(record_line)["items"]
        self.assertEqual(len(items), 2)
        for item in items:
            if "action" in item:
                self.assertEqual(item["action"]["target"], str(album))

    def test_triage_reveal_refuses_symlink_or_reparse_track(self) -> None:
        import ld_triage

        album = self.library / "Artist" / "LinkTrack"
        album.mkdir(parents=True)
        track = album / "01.mp3"
        track.write_bytes(b"audio")
        reparse_stat = mock.Mock(
            st_mode=0o100644, st_dev=1, st_ino=1, st_file_attributes=0x0400
        )
        real_lstat = Path.lstat

        def fake_lstat(path: Path) -> object:
            if path == track:
                return reparse_stat
            return real_lstat(path)

        with mock.patch.object(Path, "lstat", fake_lstat):
            self.assertEqual(ld_triage._safe_track_reveal(album, "01.mp3"), str(album))
        outside = self.home / "outside-target.mp3"
        real_resolve = Path.resolve
        with mock.patch.object(
            Path,
            "resolve",
            lambda self_p: outside if self_p == track else real_resolve(self_p),
        ):
            self.assertEqual(ld_triage._safe_track_reveal(album, "01.mp3"), str(album))
        self.assertEqual(ld_triage._safe_track_reveal(album, "01.mp3"), str(track))

    def test_triage_rejects_embedded_nul_bytes_before_lstat(self) -> None:
        import ld_triage

        album = self.library / "Artist" / "NulAlbum"
        album.mkdir(parents=True)
        self.assertFalse(ld_triage._is_plain_dir(Path("bad\x00dir")))
        self.assertFalse(ld_triage._is_plain_file(Path("bad\x00file")))
        self.assertEqual(ld_triage._safe_track_reveal(album, "bad\x00.mp3"), str(album))

    def test_triage_handles_unlistable_library_root_permission_error(self) -> None:
        import ld_triage

        buf = io.StringIO()
        err = io.StringIO()
        with mock.patch.object(
            ld_triage, "_discover_run_roots", side_effect=PermissionError("denied")
        ):
            code = ld_triage.run_triage(
                library=self.library, stream=buf, err_stream=err
            )
        self.assertEqual(code, 2)
        self.assertIn("cannot list library folder", err.getvalue())
        self.assertIn("dock-record: ", buf.getvalue())
        self.assertIn("1 errors", buf.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
