"""Tests for ``ld_record``: schema-1 global-action record builder and validation."""

from __future__ import annotations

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
import dk_global_record  # noqa: E402 - dock_kit shared library
import ld_record  # noqa: E402 - sibling module under test


class RecordBuilderTest(unittest.TestCase):
    """Records emitted by ``ld_record`` always pass ``dk_global_record`` validation."""

    def test_emits_valid_schema1_line_with_allowlisted_actions(self) -> None:
        items = [
            ld_record.make_item(
                "config.toml",
                "fail",
                badge="corrupt",
                detail="line 1\nline 2",
                action=ld_record.run_global("Repair config", "repair-config"),
            ),
            ld_record.make_item(
                "Genius API access token",
                "warn",
                action=ld_record.open_secret("Set token", "genius_access_token"),
            ),
            ld_record.make_item(
                "Music library",
                "warn",
                action=ld_record.open_settings("Choose library", "library_path"),
            ),
            ld_record.make_item(
                "Tool settings",
                "warn",
                action=ld_record.reset_settings("Reset Settings"),
            ),
            ld_record.make_item(
                "Album",
                "ok",
                action=ld_record.reveal("Reveal", "/Music/Artist/Album"),
            ),
        ]
        line = ld_record.format_record("Doctor", "1 ok, 3 warn, 1 fail", items)
        self.assertTrue(line.startswith(dk_global_record.GLOBAL_RECORD_PREFIX))
        self.assertNotIn("\n", line)
        payload = line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
        parsed = dk_global_record.parse_global_record(payload)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["schema"], 1)
        self.assertEqual(len(parsed["items"]), 5)  # type: ignore[arg-type]

    def test_reveal_returns_none_for_non_posix_or_relative_paths(self) -> None:
        self.assertIsNone(ld_record.reveal("Reveal", "C:\\Music\\Album"))
        self.assertIsNone(ld_record.reveal("Reveal", "relative/path"))
        self.assertIsNone(ld_record.reveal("Reveal", ""))
        self.assertIsNone(ld_record.reveal("Reveal", "/Music/\x1b[31mAlbum"))
        self.assertIsNone(ld_record.reveal("Reveal", "/Music/\u202eAlbum"))
        self.assertIsNone(
            ld_record.reveal("Reveal", "/" + "a" * ld_record.MAX_DETAIL_CHARS)
        )
        self.assertEqual(
            ld_record.reveal("Reveal", "/Music/Album"),
            {"label": "Reveal", "kind": "reveal", "target": "/Music/Album"},
        )

    def test_sanitizes_controls_bidi_and_truncates_to_limits(self) -> None:
        dirty = "bad\x1b[31m\r\n\u202e\ud800" + ("x" * 1500)
        line = ld_record.format_record(
            dirty,
            dirty,
            [
                ld_record.make_item(
                    dirty,
                    "info",
                    badge=dirty,
                    detail="ok\n" + dirty,
                    action=ld_record.open_settings(dirty, None),
                )
            ],
        )
        payload = line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
        parsed = dk_global_record.parse_global_record(payload)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertNotIn("\x1b", payload)
        self.assertNotIn("\\u202e", payload.lower())
        item = parsed["items"][0]  # type: ignore[index]
        self.assertIn("\n", item["detail"])
        self.assertLessEqual(len(item["name"]), ld_record.MAX_ITEM_NAME_CHARS)
        self.assertLessEqual(len(item["badge"]), ld_record.MAX_BADGE_CHARS)
        self.assertLessEqual(len(item["detail"]), ld_record.MAX_DETAIL_CHARS)

    def test_caps_items_at_500_with_overflow_row(self) -> None:
        items = [ld_record.make_item(f"row {i}", "info") for i in range(520)]
        line = ld_record.format_record("Sweep", "520 rows", items)
        payload = line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
        parsed = dk_global_record.parse_global_record(payload)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        rows = parsed["items"]
        assert isinstance(rows, list)
        self.assertEqual(len(rows), ld_record.MAX_ITEMS)
        self.assertEqual(rows[-1]["status"], "info")
        self.assertIn("21 more", rows[-1]["detail"])

    def test_caps_encoded_byte_size_under_512_kib(self) -> None:
        big_detail = "d" * 950
        items = [
            ld_record.make_item(f"row {i}", "info", detail=big_detail)
            for i in range(500)
        ]
        # Force an artificial low byte cap to exercise the trimming loop directly.
        line = ld_record.format_record("Big", "many rows", items, max_bytes=4096)
        payload = line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
        self.assertLessEqual(len(payload.encode("utf-8")), 4096)
        parsed = dk_global_record.parse_global_record(payload)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        rows = parsed["items"]
        assert isinstance(rows, list)
        self.assertGreaterEqual(len(rows), 1)
        self.assertIn("omitted", rows[-1]["detail"])

    def test_extract_record_line_roundtrips_json_and_handles_empty_items(self) -> None:
        line = ld_record.format_record("", "", [])
        self.assertEqual(line, 'dock-record: {"schema":1,"items":[]}')
        self.assertEqual(
            ld_record.format_record(
                "Title", "Summary", [ld_record.make_item("x", "ok", badge="   ")]
            ),
            'dock-record: {"schema":1,"items":[{"name":"x","status":"ok"}],"title":"Title","summary":"Summary"}',
        )
        self.assertEqual(
            ld_record.open_settings("Settings", "   "),
            {"label": "Settings", "kind": "open-settings"},
        )

    def test_invalid_status_or_action_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            ld_record.make_item("x", "bogus")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            ld_record.run_global("Bad", "INVALID!")
        with self.assertRaises(ValueError):
            ld_record.open_secret("Bad", "INVALID!")


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
