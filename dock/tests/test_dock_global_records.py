"""Tests for schema-1 ``dock-record:`` emission in ``ld_global`` sweep and rescan."""

from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path

_DOCK_DIR = Path(__file__).resolve().parents[1]
_READER_DIR = str(_DOCK_DIR.parent / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(e for e in sys.path if e != _READER_DIR)]
import lyricsmith_project  # noqa: E402 - project manifest bootstrap

lyricsmith_project.add_shared_libraries()

if str(_DOCK_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "src"))

import dock_kit  # noqa: E402, F401 - puts dock_kit/src on sys.path
import dk_global_record  # noqa: E402 - dock_kit module
import ld_global  # noqa: E402 - sibling src/ inserted above


def _parse_record(output: str) -> dict[str, object]:
    """Parse and validate the final ``dock-record:`` line in *output*."""
    lines = [
        line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
        for line in output.splitlines()
        if line.startswith(dk_global_record.GLOBAL_RECORD_PREFIX)
    ]
    assert lines, f"no dock-record line in:\n{output}"
    parsed = dk_global_record.parse_global_record(lines[-1])
    assert parsed is not None, f"invalid dock-record:\n{lines[-1]}"
    return parsed


class GlobalRecordEmissionTest(unittest.TestCase):
    """Covers sweep modes (run/survey/silence), rescan, and fetch-model records."""

    def test_sweep_survey_silence_and_run_emit_summary_and_records(self) -> None:
        survey_lines = [
            "album  synced  untimed  none  unreadable",
            "Artist/One  2  1  0  0",
            "albums a run would visit: 1",
        ]
        buf = io.StringIO()
        code = ld_global.run_sweep(
            mode="survey",
            library=Path("/Music"),
            lang="eng",
            refetch_untimed=True,
            refetch_implausible=True,
            runner=lambda _argv: (0, survey_lines),
            stream=buf,
        )
        self.assertEqual(code, 0)
        self.assertIn("survey: 1 albums · 1 to visit", buf.getvalue())
        self.assertEqual(len(_parse_record(buf.getvalue())["items"]), 1)  # type: ignore[arg-type]

        silence_lines = [
            "albums measured: 2",
            "tracks measured: 10",
            "silent: 1",
            "not measured: 0",
            "finished; albums left: 0",
            "list: /tmp/silence.txt",
        ]
        buf = io.StringIO()
        code = ld_global.run_sweep(
            mode="silence",
            library=Path("/Music"),
            runner=lambda _argv: (0, silence_lines),
            stream=buf,
        )
        self.assertEqual(code, 0)
        self.assertIn(
            "silence: 2 albums · 1 silent · 0 unmeasured · 0 skipped · 0 left",
            buf.getvalue(),
        )
        self.assertTrue(_parse_record(buf.getvalue())["items"])

        # Silence output without list/page lines falls back to one summary row.
        buf = io.StringIO()
        code = ld_global.run_sweep(
            mode="silence",
            library=Path("/Music"),
            runner=lambda _argv: (0, ["albums measured: 0"]),
            stream=buf,
        )
        self.assertEqual(code, 0)
        silence_items = _parse_record(buf.getvalue())["items"]
        assert isinstance(silence_items, list)
        self.assertEqual(silence_items[0]["name"], "Silence scan")

        run_lines = [
            "Artist/Ok 20260101T000000Z 0 done 1 0 0 0 0 0 0 0 0 0",
            "Artist/Err 20260101T000000Z 1 owed 0 0 0 0 0 0 0 1 0 0",
            "Artist/Bad  could not run: locked",
            "finished; albums left: 3",
        ]
        buf = io.StringIO()
        code = ld_global.run_sweep(
            mode="run",
            library=Path("/Music"),
            offline=True,
            skip_flags=("--no-genius",),
            runner=lambda _argv: (1, run_lines),
            stream=buf,
        )
        self.assertEqual(code, 1)
        self.assertIn("sweep: 1 done · 2 errors · 3 left", buf.getvalue())
        self.assertEqual(len(_parse_record(buf.getvalue())["items"]), 3)  # type: ignore[arg-type]

    def test_rescan_emits_record_for_due_tracks_and_summary(self) -> None:
        buf = io.StringIO()
        code = ld_global.run_rescan(
            library=Path("/Music"),
            ignore_history=True,
            dry_run=True,
            lang="eng",
            skip_flags=("--no-netease",),
            runner=lambda _argv: (
                0,
                [
                    "due: /Music/Artist/Album/01.mp3",
                    "rescan: 0 synced · 0 unsynced · 1 missing · 2 skipped · 0 errors",
                ],
            ),
            stream=buf,
        )
        self.assertEqual(code, 0)
        rec = _parse_record(buf.getvalue())
        self.assertEqual(rec["items"][0]["name"], "01.mp3")  # type: ignore[index]
        buf = io.StringIO()
        code = ld_global.run_rescan(
            library=Path("/Music"),
            auto_tag_refresh=True,
            runner=lambda _argv: (
                0,
                [
                    "unrelated stdout line",
                    "rescan: 1 synced · 0 unsynced · 0 missing · 0 skipped · 0 errors",
                ],
            ),
            refresh_fn=lambda _p: 0,
            stream=buf,
        )
        self.assertEqual(code, 0)
        self.assertEqual(_parse_record(buf.getvalue())["items"][0]["status"], "ok")  # type: ignore[index]

    def test_rescan_rejects_escaped_paths_for_reveal_and_handles_exit_130(self) -> None:
        buf = io.StringIO()
        code = ld_global.run_rescan(
            library=Path("/Music"),
            dry_run=True,
            runner=lambda _argv: (
                0,
                [
                    r"due: /Music/Artist/Album\x1b[31m/01.mp3",
                    "due: /etc/passwd",
                    "due: /Music/../outside.mp3",
                    "rescan: 0 synced · 0 unsynced · 3 missing · 0 skipped · 0 errors",
                ],
            ),
            stream=buf,
        )
        self.assertEqual(code, 0)
        items = _parse_record(buf.getvalue())["items"]
        assert isinstance(items, list)
        self.assertEqual(len(items), 3)
        for item in items:
            self.assertNotIn("action", item)

        buf130 = io.StringIO()
        code130 = ld_global.run_rescan(
            library=Path("/Music"),
            runner=lambda _argv: (130, []),
            stream=buf130,
        )
        self.assertEqual(code130, 130)
        self.assertIn(
            "rescan: 0 synced · 0 unsynced · 0 missing · 0 skipped · 0 errors",
            buf130.getvalue(),
        )
        rec130 = _parse_record(buf130.getvalue())
        self.assertEqual(rec130["items"][0]["status"], "info")  # type: ignore[index]

    def test_setup_models_ignores_leading_indented_lines_before_status(self) -> None:
        buf = io.StringIO()
        code = ld_global.run_setup_models(
            whisper_model="ggml-large-v3.bin",
            run_capture=lambda _argv: (
                0,
                "  orphan detail line\npresent ggml-large-v3.bin\n",
            ),
            stream=buf,
        )
        self.assertEqual(code, 0)
        items = _parse_record(buf.getvalue())["items"]
        assert isinstance(items, list)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["name"], "ggml-large-v3.bin")

    def test_sweep_run_parses_spaces_dash_exit_and_multiword_outcomes(self) -> None:
        run_lines = [
            "album  run  exit  outcome  written  unchanged  not found  removed  no lyrics expected  silent  kept  errors  flagged  refusing",
            "Artist Name/My Album  20260101T000000Z  0  done  1  0  0  0  0  0  0  0  0  0",
            "Artist Name/Timed Out  20260101T000001Z  -  timed out  -  -  -  -  -  -  -  -  -  -",
            "Artist Name/No Rec  20260101T000002Z  1  no record  -  -  -  -  -  -  -  -  -  -",
            "Artist Name/Not Written  20260101T000003Z  3  record not written  0  0  0  0  0  0  0  0  0  0",
            "Artist Name/Track Err  20260101T000004Z  1  track errors  0  0  0  0  0  0  0  2  0  0",
            "Artist Name/Offline  20260101T000005Z  0  offline  0  0  0  0  0  0  0  0  0  0",
            "Artist Name/Failed  20260101T000006Z  9  failed  -  -  -  -  -  -  -  -  -  -",
            "Artist Name/Abandoned  -  -  abandoned  -  -  -  -  -  -  -  -  -  -",
            "Artist Name/Could Not Run  -  2  could not run  -  -  -  -  -  -  -  -  -  -",
            "../Escape  20260101T000007Z  0  done  1  0  0  0  0  0  0  0  0  0",
            "finished; albums left: 0",
        ]
        buf = io.StringIO()
        code = ld_global.run_sweep(
            mode="run",
            library=Path("/Music"),
            runner=lambda _argv: (1, run_lines),
            stream=buf,
        )
        self.assertEqual(code, 1)
        items = _parse_record(buf.getvalue())["items"]
        assert isinstance(items, list)
        self.assertEqual(len(items), 10)
        by_name = {i["name"]: i for i in items}
        self.assertEqual(by_name["Artist Name/My Album"]["badge"], "done")
        self.assertEqual(by_name["Artist Name/Timed Out"]["badge"], "timed out")
        self.assertEqual(by_name["Artist Name/Timed Out"]["status"], "fail")
        self.assertEqual(by_name["Artist Name/No Rec"]["badge"], "no record")
        self.assertEqual(
            by_name["Artist Name/Not Written"]["badge"], "record not written"
        )
        self.assertEqual(by_name["Artist Name/Track Err"]["badge"], "track errors")
        self.assertEqual(by_name["Artist Name/Offline"]["badge"], "offline")
        self.assertEqual(by_name["Artist Name/Offline"]["status"], "warn")
        self.assertEqual(by_name["Artist Name/Failed"]["badge"], "failed")
        self.assertEqual(by_name["Artist Name/Abandoned"]["badge"], "abandoned")
        self.assertEqual(by_name["Artist Name/Could Not Run"]["badge"], "could not run")
        # Path traversal album must not get a reveal action.
        self.assertNotIn("action", by_name["../Escape"])

    def test_sweep_and_rescan_report_nonzero_exit_without_summary(self) -> None:
        for mode in ("run", "silence", "survey"):
            with self.subTest(mode=mode):
                buf = io.StringIO()
                code = ld_global.run_sweep(
                    mode=mode,
                    library=Path("/Music"),
                    runner=lambda _argv: (2, []),
                    stream=buf,
                )
                self.assertEqual(code, 2)
                if mode != "survey":
                    items = _parse_record(buf.getvalue())["items"]
                    assert isinstance(items, list)
                    self.assertEqual(items[0]["status"], "fail")
                    self.assertEqual(items[0]["detail"], "exited 2")
        buf = io.StringIO()
        code = ld_global.run_rescan(
            library=Path("/Music"),
            runner=lambda _argv: (2, []),
            stream=buf,
        )
        self.assertEqual(code, 2)
        rec = _parse_record(buf.getvalue())
        self.assertEqual(rec["summary"], "exited 2")
        self.assertEqual(rec["items"][0]["status"], "fail")  # type: ignore[index]

    def test_safe_album_reveal_rejects_reparse_and_resolved_escape(self) -> None:
        import tempfile
        from unittest import mock

        import ld_sweep_record

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Music"
            album = root / "Artist" / "Album"
            album.mkdir(parents=True)
            outside = Path(tmp) / "Outside"
            outside.mkdir()
            reparse = mock.Mock(
                st_mode=0o040755, st_dev=1, st_ino=1, st_file_attributes=0x0400
            )
            real_lstat = Path.lstat
            with mock.patch.object(
                Path,
                "lstat",
                lambda self_p: reparse if self_p == album else real_lstat(self_p),
            ):
                self.assertIsNone(
                    ld_sweep_record._safe_album_reveal(root, "Artist/Album")
                )
            real_resolve = Path.resolve
            with mock.patch.object(
                Path,
                "resolve",
                lambda self_p: outside if self_p == album else real_resolve(self_p),
            ):
                self.assertIsNone(
                    ld_sweep_record._safe_album_reveal(root, "Artist/Album")
                )
            self.assertIsNone(
                ld_sweep_record._safe_album_reveal(root, "Artist/Bad\x00Album")
            )
            self.assertIsNone(
                ld_sweep_record._safe_album_reveal(Path("bad\x00root"), "Artist/Album")
            )


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
