"""Regression tests for Round 4 review fixes in ``projects/lyricsmith/dock``."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
_READER_DIR = str(_DOCK_DIR.parent / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(e for e in sys.path if e != _READER_DIR)]
import lyricsmith_project  # noqa: E402 - project manifest bootstrap

lyricsmith_project.add_shared_libraries()

if str(_DOCK_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "src"))

import atomic_write  # noqa: E402 - shared library
import dock_kit  # noqa: E402, F401 - puts dock_kit/src on sys.path
import dk_global_record  # noqa: E402 - dock_kit module
import ld_argv  # noqa: E402 - sibling src/ inserted above
import ld_child  # noqa: E402 - sibling src/ inserted above
import ld_config_admin  # noqa: E402 - sibling src/ inserted above
import ld_config_toml  # noqa: E402 - sibling src/ inserted above
import ld_dispatch  # noqa: E402 - sibling src/ inserted above
import ld_global  # noqa: E402 - sibling src/ inserted above
import ld_sweep_record  # noqa: E402 - sibling src/ inserted above
import ld_tag_refresh  # noqa: E402 - sibling src/ inserted above
import ld_triage  # noqa: E402 - sibling src/ inserted above


def _record_payload(line: str) -> dict[str, object]:
    """Parse a single ``dock-record:`` line into its dict payload."""
    raw = line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
    parsed = dk_global_record.parse_global_record(raw)
    assert parsed is not None
    return parsed


class SweepRecordR4Test(unittest.TestCase):
    """LS-R4-03, LS-R4-04, LS-R4-22 fixes in ``ld_sweep_record``."""

    def test_survey_handles_double_spaced_and_trailing_digit_album_names(self) -> None:
        lines = [
            "",
            "album  synced  untimed  none  unreadable",
            "note: scanning library",
            "Artist/Foo  Bar  2  1  0  0",
            "Artist/1 2 3 4  5  0  0  0",
            "total (2 albums)  7  1  0  0",
            "summary 9 8 7 6",
            "albums a run would visit: 1",
        ]
        summary, rec_line = ld_sweep_record.sweep_record_and_summary(
            "survey", lines, Path("/Music")
        )
        self.assertEqual(summary, "survey: 2 albums · 1 to visit")
        items = _record_payload(rec_line)["items"]
        assert isinstance(items, list)
        self.assertEqual(
            [item["name"] for item in items],
            ["Artist/Foo  Bar", "Artist/1 2 3 4"],
        )

    def test_survey_recognizes_singular_and_zero_album_total_rows(self) -> None:
        cases: tuple[tuple[list[str], str, list[str]], ...] = (
            (
                [
                    "album  synced  untimed  none  unreadable",
                    "Artist/Solo  3  0  0  0",
                    "total (1 album)  3  0  0  0",
                    "After/Total  1  1  1  1",
                    "albums a run would visit: 0",
                ],
                "survey: 1 albums · 0 to visit",
                ["Artist/Solo"],
            ),
            (
                [
                    "album  synced  untimed  none  unreadable",
                    "total (0 albums)  0  0  0  0",
                    "After/Total  1  1  1  1",
                    "albums a run would visit: 0",
                ],
                "survey: 0 albums · 0 to visit",
                [],
            ),
        )
        for lines, expected_summary, expected_names in cases:
            with self.subTest(expected=expected_summary):
                summary, rec_line = ld_sweep_record.sweep_record_and_summary(
                    "survey", lines, Path("/Music")
                )
                self.assertEqual(summary, expected_summary)
                items = _record_payload(rec_line)["items"]
                assert isinstance(items, list)
                self.assertEqual([item["name"] for item in items], expected_names)

    def test_survey_stops_at_blank_line_and_surfaces_truncation(self) -> None:
        lines = [
            "album  synced  untimed  none  unreadable",
            "Artist/One  1  0  0  0",
            "",
            "After/Blank  2  2  2  2",
            ld_child.TRUNCATION_MARKER,
            "albums a run would visit: 0",
        ]
        summary, rec_line = ld_sweep_record.sweep_record_and_summary(
            "survey", lines, Path("/Music")
        )
        self.assertEqual(summary, "survey: 1 albums · 0 to visit · truncated")
        items = _record_payload(rec_line)["items"]
        assert isinstance(items, list)
        self.assertEqual(
            [item["name"] for item in items],
            ["Artist/One", "Output truncated"],
        )

    def test_run_surfaces_truncation_marker(self) -> None:
        lines = [
            "Artist/Ok 20260101T000000Z 0 done 1 0 0 0 0 0 0 0 0 0",
            ld_child.TRUNCATION_MARKER,
            "finished; albums left: 0",
        ]
        summary, rec_line = ld_sweep_record.sweep_record_and_summary(
            "run", lines, Path("/Music")
        )
        self.assertIn("truncated", summary)
        items = _record_payload(rec_line)["items"]
        assert isinstance(items, list)
        self.assertEqual(items[-1]["name"], "Output truncated")

    def test_silence_reveal_rejects_escaped_traversal_and_link_targets(self) -> None:
        for bad in ("", "a\x00b", r"/tmp/bad\x1b[31m.txt", "/tmp/../secret.txt"):
            with self.subTest(target=bad):
                self.assertIsNone(ld_sweep_record._safe_silence_reveal(bad))

        self.assertIsNotNone(ld_sweep_record._safe_silence_reveal("/tmp/silence.txt"))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "silence.txt"
            target.write_text("ok", encoding="utf-8", newline="\n")
            sentinel = {"label": "Reveal", "kind": "reveal", "target": str(target)}
            with mock.patch.object(
                ld_sweep_record.ld_record, "reveal", return_value=sentinel
            ):
                self.assertEqual(
                    ld_sweep_record._safe_silence_reveal(str(target)), sentinel
                )
                with mock.patch.object(atomic_write, "is_link_like", return_value=True):
                    self.assertIsNone(ld_sweep_record._safe_silence_reveal(str(target)))
                with mock.patch.object(
                    Path, "lstat", side_effect=PermissionError("denied")
                ):
                    self.assertIsNone(ld_sweep_record._safe_silence_reveal(str(target)))

    def test_has_link_component_fails_closed_on_oserror_and_allows_missing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(
                ld_sweep_record._has_link_component(root, ("missing", "child"))
            )
            with mock.patch.object(
                Path, "lstat", side_effect=PermissionError("denied")
            ):
                self.assertTrue(
                    ld_sweep_record._has_link_component(root, ("unreadable",))
                )


class DispatchConfigAndTagRefreshR4Test(unittest.TestCase):
    """LS-R4-07, LS-R4-08, LS-R4-09, LS-R4-12, LS-R4-22 fixes."""

    def test_dispatch_item_catches_value_error_and_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            album = Path(tmp) / "Album"
            album.mkdir()
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = ld_dispatch.main(
                    ["--dispatch", "run", "--item", str(album), "--lang=-bad"],
                    runner=lambda _argv: 0,
                )
        self.assertEqual(code, 2)
        self.assertIn("invalid value", err.getvalue())

    def test_apply_config_settings_keeps_auto_tag_refresh_and_catches_encode_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_CONFIG_HOME": tmp}
            cfg = ld_tag_refresh.default_config_path(env)
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text(
                "[tag_refresh]\nauto = true\n", encoding="utf-8", newline="\n"
            )

            buf = io.StringIO()
            code = ld_config_toml.run_apply_config_settings(
                environ=env, auto_tag_refresh=None, stream=buf
            )
            self.assertEqual(code, 0)
            self.assertIn("[tag_refresh] auto", buf.getvalue())
            self.assertIn("kept", buf.getvalue())

            buf2 = io.StringIO()
            code2 = ld_config_toml.run_apply_config_settings(
                environ=env, no_lyrics_genres="bad\ud800value", stream=buf2
            )
            self.assertEqual(code2, 1)
            self.assertIn("UnicodeEncodeError", buf2.getvalue())

    def test_tag_refresh_rejects_relative_script_and_bad_changed_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_CONFIG_HOME": tmp}
            cfg = ld_tag_refresh.default_config_path(env)
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text(
                '[tag_refresh]\nauto = true\nscript = "relative/script.py"\n',
                encoding="utf-8",
                newline="\n",
            )
            loaded = ld_tag_refresh.read_tag_refresh_config(env)
            self.assertTrue(loaded.auto)
            self.assertIsNone(loaded.script)

            bad_list = Path(tmp) / "changed.txt"
            bad_list.write_bytes(b"\xff\xfe")
            self.assertEqual(ld_tag_refresh._read_changed_lines(bad_list), [])

    def test_repair_config_refuses_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_CONFIG_HOME": tmp}
            cfg = ld_tag_refresh.default_config_path(env)
            cfg.mkdir(parents=True, exist_ok=True)
            buf = io.StringIO()
            code = ld_config_admin.run_repair_config(environ=env, stream=buf)
            self.assertEqual(code, 1)
            self.assertIn("IsADirectoryError", buf.getvalue())

    def test_triage_catches_oserror_and_surfaces_unreadable_sync_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "Music"
            lib.mkdir()
            buf = io.StringIO()
            err = io.StringIO()
            with mock.patch.object(
                ld_triage, "_discover_run_roots", side_effect=OSError("io error")
            ):
                code = ld_triage.run_triage(library=lib, stream=buf, err_stream=err)
            self.assertEqual(code, 2)
            self.assertIn("OSError", err.getvalue())

            sync_rec = (
                lib
                / "Artist"
                / "Album"
                / ".lyricsmith"
                / "sync"
                / "20260301T000000Z"
                / "record.json"
            )
            sync_rec.parent.mkdir(parents=True, exist_ok=True)
            sync_rec.write_text("{not valid json", encoding="utf-8", newline="\n")
            buf2 = io.StringIO()
            code2 = ld_triage.run_triage(library=lib, stream=buf2)
            self.assertEqual(code2, 0)
            self.assertIn("1 unreadable", buf2.getvalue())
            rec_line = [
                ln
                for ln in buf2.getvalue().splitlines()
                if ln.startswith(dk_global_record.GLOBAL_RECORD_PREFIX)
            ][-1]
            items = _record_payload(rec_line)["items"]
            assert isinstance(items, list)
            self.assertEqual(items[0]["name"], "Unreadable records")
            self.assertEqual(json.loads(json.dumps(items[0]["badge"])), "1 unreadable")

    def test_triage_handles_permission_error_on_root_is_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "Music"
            lib.mkdir()
            buf = io.StringIO()
            err = io.StringIO()
            with mock.patch.object(
                Path, "is_dir", side_effect=PermissionError("denied")
            ):
                code = ld_triage.run_triage(library=lib, stream=buf, err_stream=err)
            self.assertEqual(code, 2)
            self.assertIn("not a folder", err.getvalue())

    def test_is_valid_sync_path_rejects_nul_relative_and_permission_error(self) -> None:
        self.assertFalse(ld_config_admin._is_valid_sync_path(Path("/bin/py\x00")))
        with mock.patch.object(ld_config_admin.os, "name", "posix"):
            self.assertFalse(ld_config_admin._is_valid_sync_path(Path("rel/python")))
        with mock.patch.object(ld_config_admin.os, "name", "nt"):
            self.assertFalse(ld_config_admin._is_valid_sync_path(Path("rel/python")))
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp) / "python"
            candidate.write_text("", encoding="utf-8", newline="\n")
            with mock.patch.object(
                Path, "is_file", side_effect=PermissionError("denied")
            ):
                self.assertFalse(ld_config_admin._is_valid_sync_path(candidate))

    def test_is_track_item_handles_permission_error_and_nul(self) -> None:
        self.assertFalse(ld_argv.is_track_item(Path("bad\x00name")))
        with (
            mock.patch.object(Path, "is_dir", side_effect=PermissionError("denied")),
            mock.patch.object(Path, "is_file", side_effect=PermissionError("denied")),
        ):
            self.assertTrue(ld_argv.is_track_item(Path("01 Song.mp3")))
            self.assertFalse(ld_argv.is_track_item(Path("Album")))

    def test_safe_rescan_reveal_rejects_link_components(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "Music"
            track = lib / "Artist" / "Album" / "01.mp3"
            track.parent.mkdir(parents=True)
            track.write_bytes(b"mp3")
            sentinel = {"label": "Reveal", "kind": "reveal", "target": str(track)}
            with mock.patch.object(
                ld_global.ld_record, "reveal", return_value=sentinel
            ):
                self.assertEqual(
                    ld_global._safe_rescan_reveal(lib, str(track)), sentinel
                )
                with mock.patch.object(atomic_write, "is_link_like", return_value=True):
                    self.assertIsNone(ld_global._safe_rescan_reveal(lib, str(track)))

    def test_safe_rescan_reveal_rejects_external_symlink_into_lib_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "Music"
            track = lib / "Artist" / "Album" / "01.mp3"
            track.parent.mkdir(parents=True)
            track.write_bytes(b"mp3")
            external = Path(tmp) / "external_link" / "Artist" / "Album" / "01.mp3"
            real_resolve = Path.resolve

            def fake_resolve(self_path: Path, strict: bool = False) -> Path:
                if self_path == external:
                    return real_resolve(track, strict=strict)
                return real_resolve(self_path, strict=strict)

            sentinel = {"label": "Reveal", "kind": "reveal", "target": str(external)}
            with (
                mock.patch.object(
                    ld_sweep_record.ld_record, "reveal", return_value=sentinel
                ),
                mock.patch.object(Path, "resolve", fake_resolve),
            ):
                self.assertIsNone(ld_global._safe_rescan_reveal(lib, str(external)))

    def test_safe_rescan_reveal_accepts_resolved_base_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real_lib = Path(tmp) / "real_music"
            alias_lib = Path(tmp) / "alias_music"
            track = real_lib / "Artist" / "Album" / "01.mp3"
            track.parent.mkdir(parents=True)
            track.write_bytes(b"mp3")
            resolved_track = track.resolve()
            real_resolve = Path.resolve

            def fake_resolve(self_path: Path, strict: bool = False) -> Path:
                if self_path == alias_lib:
                    return real_resolve(real_lib, strict=strict)
                return real_resolve(self_path, strict=strict)

            sentinel = {
                "label": "Reveal",
                "kind": "reveal",
                "target": str(resolved_track),
            }
            with (
                mock.patch.object(
                    ld_sweep_record.ld_record, "reveal", return_value=sentinel
                ),
                mock.patch.object(Path, "resolve", fake_resolve),
            ):
                self.assertEqual(
                    ld_global._safe_rescan_reveal(alias_lib, str(resolved_track)),
                    sentinel,
                )
                with mock.patch.object(atomic_write, "is_link_like", return_value=True):
                    self.assertIsNone(
                        ld_global._safe_rescan_reveal(alias_lib, str(resolved_track))
                    )


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
