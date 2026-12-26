"""Single-track and folder dispatch in ``dock.py``: run, undo, and accept.

Verifies that ``--dispatch <run|undo|accept> --item <path>`` builds the right
``lyricsmith.py album`` argv for both album folders and single ``.mp3`` files,
passes other CLI flags straight through to ``dock_kit.main``, and rejects
malformed dispatch invocations with exit 2.
"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
if str(_DOCK_DIR) not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR))

import dock  # noqa: E402 - sibling module added to sys.path above
import ld_dispatch  # noqa: E402 - on sys.path once dock is imported
import library_walk  # noqa: E402 - on sys.path once dock is imported

_SCRIPT = _DOCK_DIR.parent / "lyricsmith.py"


class AlbumArgvTest(unittest.TestCase):
    """`ld_dispatch.album_argv` turns a folder or .mp3 item into the right album argv."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.album = Path(self._tmp.name) / "Album"
        self.album.mkdir()
        self.track = self.album / "01 Song.mp3"
        self.track.write_bytes(b"mp3")

    def test_folder_run_passes_album_and_progress_lines(self) -> None:
        self.assertEqual(
            ld_dispatch.album_argv("run", self.album, python="py"),
            [
                "py",
                str(_SCRIPT),
                "album",
                "--album",
                str(self.album),
                "--mode",
                "run",
                "--progress-lines",
            ],
        )

    def test_mp3_run_passes_parent_album_and_track(self) -> None:
        self.assertEqual(
            ld_dispatch.album_argv("run", self.track, python="py"),
            [
                "py",
                str(_SCRIPT),
                "album",
                "--album",
                str(self.album),
                "--track",
                str(self.track),
                "--mode",
                "run",
                "--progress-lines",
            ],
        )

    def test_folder_and_mp3_undo_pass_track_only_for_file(self) -> None:
        self.assertEqual(
            ld_dispatch.album_argv("undo", self.album, python="py"),
            ["py", str(_SCRIPT), "album", "--album", str(self.album), "--mode", "undo"],
        )
        self.assertEqual(
            ld_dispatch.album_argv("undo", self.track, python="py"),
            [
                "py",
                str(_SCRIPT),
                "album",
                "--album",
                str(self.album),
                "--track",
                str(self.track),
                "--mode",
                "undo",
            ],
        )

    def test_accept_always_targets_the_album_folder_without_track(self) -> None:
        expected = [
            "py",
            str(_SCRIPT),
            "album",
            "--album",
            str(self.album),
            "--mode",
            "accept",
            "--apply",
        ]
        self.assertEqual(
            ld_dispatch.album_argv("accept", self.album, python="py"), expected
        )
        self.assertEqual(
            ld_dispatch.album_argv("accept", self.track, python="py"), expected
        )

    def test_unknown_dispatch_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            ld_dispatch.album_argv("bogus", self.album, python="py")

    def test_nonexistent_alt_audio_suffixes_dispatch_as_single_tracks(self) -> None:
        for suffix in (".flac", ".m4a", ".ogg", ".opus"):
            missing = self.album / f"02 Missing{suffix.upper()}"
            with self.subTest(suffix=suffix):
                argv = ld_dispatch.album_argv("run", missing, python="py")
                self.assertIn("--track", argv)
                self.assertIn(str(missing), argv)

    def test_sync_and_words_argv_cover_all_formats_and_optional_changed_list(
        self,
    ) -> None:
        changed = self.album / "changed.txt"
        self.assertEqual(
            ld_dispatch.sync_argv("sync", self.album, python="py"),
            [
                "py",
                str(_SCRIPT),
                "sync",
                "--path",
                str(self.album),
                "--mode",
                "run",
                "--extensions",
                "mp3,flac,m4a,ogg,opus",
                "--embed",
                "--progress-lines",
                "--record",
            ],
        )
        self.assertEqual(
            ld_dispatch.sync_argv(
                "words", self.album, python="py", changed_list=changed
            ),
            [
                "py",
                str(_SCRIPT),
                "sync",
                "--path",
                str(self.album),
                "--mode",
                "run",
                "--extensions",
                "mp3,flac,m4a,ogg,opus",
                "--embed",
                "--word-times",
                "--progress-lines",
                "--record",
                "--changed-list",
                str(changed),
            ],
        )
        with self.assertRaises(ValueError):
            ld_dispatch.sync_argv("run", self.album, python="py")


class MainDispatchTest(unittest.TestCase):
    """`dock.main` routes `--dispatch` to `ld_dispatch` and everything else to dock_kit."""

    def test_dispatch_invokes_runner_with_built_argv(self) -> None:
        seen: list[list[str]] = []

        def fake_runner(argv: list[str]) -> int:
            seen.append(argv)
            return 0

        with tempfile.TemporaryDirectory() as tmp:
            album = Path(tmp) / "Album"
            album.mkdir()
            code = dock.main(
                ["--dispatch", "run", "--item", str(album)], runner=fake_runner
            )
        self.assertEqual(code, 0)
        self.assertEqual(len(seen), 1)
        self.assertEqual(
            seen[0][2:],
            ["album", "--album", str(album), "--mode", "run", "--progress-lines"],
        )

    def test_dispatch_without_item_exits_two(self) -> None:
        buf = io.StringIO()
        with redirect_stderr(buf):
            code = dock.main(["--dispatch", "run"], runner=lambda _: 0)
        self.assertEqual(code, 2)

    def test_non_dispatch_delegates_to_dock_kit(self) -> None:
        called: list[list[str]] = []

        def fake_kit(
            argv: list[str], *, manifest: Path, entry: Path, albums: object
        ) -> int:
            called.append(argv)
            self.assertEqual(manifest, dock.MANIFEST)
            self.assertEqual(entry, Path(dock.__file__))
            self.assertIs(albums, library_walk.dropped_albums)
            return 0

        code = dock.main(["--mode", "status"], kit_main=fake_kit)
        self.assertEqual(code, 0)
        self.assertEqual(called, [["--mode", "status"]])

    def test_parser_hides_default_none_for_required_options(self) -> None:
        import help_formatter

        self.assertIs(
            ld_dispatch._parser().formatter_class, help_formatter.RawNoneHidingFormatter
        )

    def test_run_with_auto_tag_refresh_passes_changed_list_and_refreshes(self) -> None:
        seen: list[list[str]] = []
        refreshed: list[Path] = []

        def record_argv(argv: list[str]) -> int:
            seen.append(argv)
            return 0

        def record_refresh(path: Path) -> int:
            refreshed.append(path)
            return 0

        with tempfile.TemporaryDirectory() as tmp:
            album = Path(tmp) / "Album"
            album.mkdir()
            code = ld_dispatch.main(
                [
                    "--dispatch",
                    "run",
                    "--item",
                    str(album),
                    "--library",
                    str(tmp),
                    "--auto-tag-refresh",
                ],
                runner=record_argv,
                refresh_fn=record_refresh,
            )
        self.assertEqual(code, 0)
        self.assertEqual(len(seen), 1)
        self.assertIn("--changed-list", seen[0])
        self.assertEqual(len(refreshed), 1)

    def test_run_with_auto_tag_refresh_preserves_nonzero_album_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            album = Path(tmp) / "Album"
            album.mkdir()
            code = ld_dispatch.main(
                ["--dispatch", "undo", "--item", str(album), "--auto-tag-refresh"],
                runner=lambda _: 1,
                refresh_fn=lambda _: 0,
            )
        self.assertEqual(code, 1)

    def test_sync_and_words_dispatch_pass_extensions_and_auto_tag_refresh(
        self,
    ) -> None:
        for mode in ("sync", "words"):
            with self.subTest(mode=mode):
                seen: list[list[str]] = []
                refreshed: list[Path] = []

                def record_argv(argv: list[str]) -> int:
                    seen.append(argv)
                    return 0

                def record_refresh(path: Path) -> int:
                    refreshed.append(path)
                    return 0

                with tempfile.TemporaryDirectory() as tmp:
                    album = Path(tmp) / "Album"
                    album.mkdir()
                    code = ld_dispatch.main(
                        [
                            "--dispatch",
                            mode,
                            "--item",
                            str(album),
                            "--auto-tag-refresh",
                        ],
                        runner=record_argv,
                        refresh_fn=record_refresh,
                    )
                self.assertEqual(code, 0)
                self.assertEqual(len(seen), 1)
                self.assertIn("--extensions", seen[0])
                self.assertIn("mp3,flac,m4a,ogg,opus", seen[0])
                self.assertIn("--changed-list", seen[0])
                if mode == "words":
                    self.assertIn("--word-times", seen[0])
                else:
                    self.assertNotIn("--word-times", seen[0])
                self.assertEqual(len(refreshed), 1)

    def test_sync_dispatch_without_auto_tag_refresh_runs_without_changed_list(
        self,
    ) -> None:
        seen: list[list[str]] = []

        def record_argv(argv: list[str]) -> int:
            seen.append(argv)
            return 0

        with tempfile.TemporaryDirectory() as tmp:
            album = Path(tmp) / "Album"
            album.mkdir()
            code = ld_dispatch.main(
                ["--dispatch", "sync", "--item", str(album)],
                runner=record_argv,
                refresh_fn=lambda _: 99,
            )
        self.assertEqual(code, 0)
        self.assertEqual(len(seen), 1)
        self.assertNotIn("--changed-list", seen[0])
        self.assertIn("mp3,flac,m4a,ogg,opus", seen[0])

    def test_global_dispatch_rejects_item(self) -> None:
        buf = io.StringIO()
        with redirect_stderr(buf):
            code = ld_dispatch.main(
                ["--dispatch", "doctor", "--item", "/tmp/album"], runner=lambda _: 0
            )
        self.assertEqual(code, 2)
        self.assertIn("--item is not allowed", buf.getvalue())

    def test_global_dispatch_routes_doctor_setup_models_sweep_and_triage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp)
            with mock.patch("ld_doctor.run_doctor", return_value=0) as mock_doc:
                self.assertEqual(
                    ld_dispatch.main(
                        ["--dispatch", "doctor", "--library", str(lib)],
                        runner=lambda _: 0,
                    ),
                    0,
                )
                mock_doc.assert_called_once()
            with mock.patch("ld_global.run_setup_models", return_value=0) as mock_sm:
                self.assertEqual(
                    ld_dispatch.main(
                        ["--dispatch", "setup-models"], runner=lambda _: 0
                    ),
                    0,
                )
                mock_sm.assert_called_once()
            seen: list[list[str]] = []

            def record_sweep(argv: list[str]) -> int:
                seen.append(argv)
                return 0

            self.assertEqual(
                ld_dispatch.main(
                    ["--dispatch", "sweep", "--library", str(lib)],
                    runner=record_sweep,
                    refresh_fn=lambda _: 0,
                ),
                0,
            )
            self.assertEqual(
                seen[0][2:], ["sweep", "--mode", "run", "--library", str(lib)]
            )
            rescan_seen: list[list[str]] = []
            rescan_refreshed: list[Path] = []

            def record_rescan(argv: list[str]) -> int:
                rescan_seen.append(argv)
                return 0

            def record_rescan_refresh(path: Path) -> int:
                rescan_refreshed.append(path)
                return 0

            self.assertEqual(
                ld_dispatch.main(
                    [
                        "--dispatch",
                        "rescan",
                        "--library",
                        str(lib),
                        "--rescan-days",
                        "30",
                        "--rescan-kinds",
                        "missing,untimed",
                        "--auto-tag-refresh",
                    ],
                    runner=record_rescan,
                    refresh_fn=record_rescan_refresh,
                ),
                0,
            )
            self.assertIn("--since", rescan_seen[0])
            self.assertIn("30", rescan_seen[0])
            self.assertIn("--rescan-kinds", rescan_seen[0])
            self.assertIn("missing,untimed", rescan_seen[0])
            self.assertIn("--changed-list", rescan_seen[0])
            self.assertEqual(len(rescan_refreshed), 1)
            # Also cover rescan without optional args or auto-refresh.
            rescan_seen.clear()
            self.assertEqual(
                ld_dispatch.main(
                    ["--dispatch", "rescan"],
                    runner=record_rescan,
                    refresh_fn=record_rescan_refresh,
                ),
                0,
            )
            self.assertEqual(rescan_seen[0][2:], ["sweep", "--mode", "rescan"])
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(
                    ld_dispatch.main(["--dispatch", "triage", "--library", str(lib)]),
                    0,
                )
            self.assertIn("triage: 0 albums", out.getvalue())

    def test_dispatch_with_bad_mode_exits_two(self) -> None:
        buf = io.StringIO()
        with redirect_stderr(buf):
            code = ld_dispatch.main(["--dispatch", "invalid-mode"])
        self.assertEqual(code, 2)


if __name__ == "__main__":  # pragma: no cover - the CLI entry point
    unittest.main()
