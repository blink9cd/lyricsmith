"""Tests for ``ld_global``: setup-models, library sweep, and low-confidence triage."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
if str(_DOCK_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "src"))

import ld_global  # noqa: E402 - sibling src/ inserted above


class SetupModelsTest(unittest.TestCase):
    """``setup-models`` runs both transcribe and sync model fetches."""

    def test_runs_both_fetches_and_reports_ready_counts(self) -> None:
        calls: list[list[str]] = []

        def fake_run(argv: list[str]) -> tuple[int, str]:
            calls.append(argv)
            if "transcribe" in argv:
                return (
                    0,
                    "present     ggml-small.en.bin\ndownloaded  ggml-silero-v5.1.2.bin\n",
                )
            return 0, "present     htdemucs.th\n"

        buf = io.StringIO()
        code = ld_global.run_setup_models(
            python="py",
            script=Path("/proj/lyricsmith.py"),
            run_capture=fake_run,
            stream=buf,
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            calls,
            [
                ["py", "/proj/lyricsmith.py", "transcribe", "--mode", "fetch-models"],
                ["py", "/proj/lyricsmith.py", "sync", "--mode", "fetch-models"],
            ],
        )
        self.assertEqual(buf.getvalue().splitlines()[-1], "models: 3 ready · 0 failed")

    def test_counts_failures_ignores_indented_detail_and_handles_empty_output(
        self,
    ) -> None:
        def fake_run(argv: list[str]) -> tuple[int, str]:
            if "transcribe" in argv:
                return (
                    1,
                    "present     ggml-small.en.bin\n"
                    "failed      ggml-silero-v5.1.2.bin\n"
                    "    failed: checksum mismatch\n"
                    "    present in cache but corrupt\n\n",
                )
            return 0, ""

        buf = io.StringIO()
        code = ld_global.run_setup_models(
            python="py",
            script=Path("/proj/lyricsmith.py"),
            run_capture=fake_run,
            stream=buf,
        )
        self.assertEqual(code, 1)
        self.assertEqual(buf.getvalue().splitlines()[-1], "models: 1 ready · 1 failed")

    def test_nonzero_exit_without_failed_line_counts_one_failure(self) -> None:
        buf = io.StringIO()
        code = ld_global.run_setup_models(
            python="py",
            script=Path("/proj/lyricsmith.py"),
            run_capture=lambda _: (2, "setup error\n"),
            stream=buf,
        )
        self.assertEqual(code, 1)
        self.assertEqual(buf.getvalue().splitlines()[-1], "models: 0 ready · 2 failed")


class SweepGlobalTest(unittest.TestCase):
    """``sweep`` dispatches ``lyricsmith.py sweep --mode run`` with optional auto-tag-refresh."""

    def test_sweep_without_auto_refresh_passes_library(self) -> None:
        seen: list[list[str]] = []

        def record(argv: list[str]) -> int:
            seen.append(argv)
            return 0

        code = ld_global.run_sweep(
            library=Path("/Music"),
            auto_tag_refresh=False,
            python="py",
            script=Path("/proj/lyricsmith.py"),
            runner=record,
            refresh_fn=lambda _: 99,
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            seen,
            [
                [
                    "py",
                    "/proj/lyricsmith.py",
                    "sweep",
                    "--mode",
                    "run",
                    "--library",
                    "/Music",
                ]
            ],
        )

    def test_sweep_with_auto_refresh_passes_changed_list_and_refreshes(self) -> None:
        seen: list[list[str]] = []
        refreshed: list[Path] = []

        def fake_runner(argv: list[str]) -> int:
            seen.append(argv)
            idx = argv.index("--changed-list")
            Path(argv[idx + 1]).write_text(
                "/Music/A/B/01.mp3\n", encoding="utf-8", newline="\n"
            )
            return 0

        def record_refresh(path: Path) -> int:
            refreshed.append(path)
            return 0

        code = ld_global.run_sweep(
            library=None,
            auto_tag_refresh=True,
            python="py",
            script=Path("/proj/lyricsmith.py"),
            runner=fake_runner,
            refresh_fn=record_refresh,
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(seen), 1)
        self.assertIn("--changed-list", seen[0])
        self.assertNotIn("--library", seen[0])
        self.assertEqual(len(refreshed), 1)

    def test_sweep_preserves_nonzero_sweep_exit_code(self) -> None:
        refreshed: list[Path] = []

        def record_refresh(path: Path) -> int:
            refreshed.append(path)
            return 0

        code = ld_global.run_sweep(
            library=None,
            auto_tag_refresh=True,
            python="py",
            script=Path("/proj/lyricsmith.py"),
            runner=lambda _: 1,
            refresh_fn=record_refresh,
        )
        self.assertEqual(code, 1)
        self.assertEqual(len(refreshed), 1)


class TriageGlobalTest(unittest.TestCase):
    """``triage`` scans album and sync records in a library for low-confidence/flagged tracks."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        self.library = self.home / "Music"
        self.library.mkdir()

    def _write_json(self, path: Path, payload: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8", newline="\n")

    def test_missing_library_returns_two(self) -> None:
        buf = io.StringIO()
        err = io.StringIO()
        code = ld_global.run_triage(
            library=self.library / "missing",
            stream=buf,
            err_stream=err,
        )
        self.assertEqual(code, 2)
        self.assertIn("not a folder", err.getvalue())

    def test_default_library_under_home_and_empty_library_report_zero(self) -> None:
        default_lib = self.home / "Music" / "Albums"
        default_lib.mkdir(parents=True)
        buf = io.StringIO()
        code = ld_global.run_triage(
            library=None, environ={"HOME": str(self.home)}, stream=buf
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            buf.getvalue().splitlines()[-1],
            "triage: 0 albums · 0 low confidence · 0 flagged · 0 errors",
        )

    def test_collects_newest_album_and_sync_triage_items(self) -> None:
        album = self.library / "Artist" / "Album"
        # Older album run (should be ignored in favor of newer run)
        self._write_json(
            album / ".lyricsmith" / "20260101T000000Z" / "manifest.json",
            {
                "schema": 1,
                "tracks": [
                    {
                        "path": "01 Old.mp3",
                        "after": {
                            "status": "error",
                            "error": {"stage": "s", "message": "old"},
                        },
                    }
                ],
            },
        )
        # Newer album run with 1 flagged track, 1 error track, 1 clean, and 1 unreached
        self._write_json(
            album / ".lyricsmith" / "20260201T000000Z" / "manifest.json",
            {
                "schema": 1,
                "tracks": [
                    {
                        "path": "01 Flagged.mp3",
                        "after": {
                            "status": "written",
                            "check": {
                                "flags": [{"rule": "length", "detail": "too short"}]
                            },
                        },
                    },
                    {
                        "path": "02 Broken.mp3",
                        "after": {
                            "status": "error",
                            "error": {"stage": "fetch", "message": "timeout"},
                        },
                    },
                    {
                        "path": "02b Stopped.mp3",
                        "after": {
                            "status": "error",
                            "error": {
                                "exc_type": "KeyboardInterrupt",
                                "stage": "fetch",
                                "message": "stopped",
                            },
                        },
                    },
                    {
                        "path": "03 Clean.mp3",
                        "after": {"status": "written", "check": {"flags": []}},
                    },
                    {"path": "04 Unreached.mp3", "after": None},
                ],
            },
        )
        # Sync run with low-confidence, error, normal timed, and non-list reason
        self._write_json(
            album / ".lyricsmith" / "sync" / "20260202T000000Z" / "record.json",
            {
                "schema": 1,
                "tracks": [
                    {
                        "path": "01 Flagged.mp3",
                        "outcome": "low confidence: time by hand",
                        "reason": [{"line": "score 0.42"}],
                    },
                    {
                        "path": "04 BadSync.mp3",
                        "outcome": "ERROR align",
                        "reason": None,
                    },
                    {
                        "path": "05 GoodSync.mp3",
                        "outcome": "timed",
                        "reason": [],
                    },
                ],
            },
        )
        # Sync-only album (no album manifest.json)
        sync_only = self.library / "Artist" / "SyncOnly"
        self._write_json(
            sync_only / ".lyricsmith" / "sync" / "20260203T000000Z" / "record.json",
            {"schema": 2, "tracks": []},
        )
        # Album with non-list tracks in schema 1
        bad_tracks = self.library / "Artist" / "BadTracks"
        self._write_json(
            bad_tracks / ".lyricsmith" / "20260101T000000Z" / "manifest.json",
            {"schema": 1, "tracks": "not-a-list"},
        )
        # Album with malformed JSON (gracefully skipped)
        bad_album = self.library / "Artist" / "Corrupt"
        bad_manifest = bad_album / ".lyricsmith" / "20260101T000000Z" / "manifest.json"
        bad_manifest.parent.mkdir(parents=True)
        bad_manifest.write_text("{broken json", encoding="utf-8", newline="\n")

        buf = io.StringIO()
        code = ld_global.run_triage(library=self.library, stream=buf)
        self.assertEqual(code, 0)
        output = buf.getvalue()
        self.assertIn("01 Flagged.mp3", output)
        self.assertIn("02 Broken.mp3", output)
        self.assertNotIn("02b Stopped.mp3", output)
        self.assertIn("04 BadSync.mp3", output)
        self.assertNotIn("01 Old.mp3", output)
        self.assertEqual(
            output.splitlines()[-1],
            "triage: 4 albums · 1 low confidence · 1 flagged · 2 errors",
        )

    def test_newest_json_returns_none_on_iterdir_oserror(self) -> None:
        folder = self.library / "unreadable"
        folder.mkdir()
        with mock.patch.object(Path, "iterdir", side_effect=OSError("denied")):
            self.assertIsNone(ld_global._newest_json(folder, "manifest.json"))


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
