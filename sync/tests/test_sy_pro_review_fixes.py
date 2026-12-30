"""Regression tests for Round 1 Pro Review fixes in `sync/`."""

from __future__ import annotations

import dataclasses
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

_SYNC_TESTS = Path(__file__).resolve().parent
_SYNC_SRC = _SYNC_TESTS.parent / "src"
for _entry in (str(_SYNC_TESTS), str(_SYNC_SRC)):
    if _entry not in sys.path:  # pragma: no cover - import bootstrap
        sys.path.insert(0, _entry)

import sy_cases  # noqa: E402
import sy_child  # noqa: E402
import sy_modes  # noqa: E402
import sy_request  # noqa: E402
import sy_types  # noqa: E402


class SyncProReviewFixesTest(sy_cases.IsolatedCase):
    """Targeted regression tests for sync Round 1 Pro Review findings."""

    def test_require_pieces_rejects_empty_ultra_short_audio(self) -> None:
        with self.assertRaisesRegex(ValueError, "too short to align"):
            sy_child._require_pieces([])
        sy_child._require_pieces([object()])

    def test_load_reply_rejects_sub_microsecond_frame_seconds(self) -> None:
        payload = {
            "status": "ok",
            "frames": 100,
            "frame_seconds": 1e-9,
            "spans": [],
            "heard": {"words": 0, "share": 1.0},
        }
        with self.assertRaises(sy_request.ReplyError):
            sy_request.load_reply(json.dumps(payload), token_count=0)

    def test_setup_problems_quotes_commands_for_windows_and_posix(self) -> None:
        import ak_summary

        model_dir = Path("C:/My Models")
        req_path = Path("C:/My App/requirements-sync.txt")
        options = sy_types.Options(
            mode="run",
            path=self.tmp,
            extensions=frozenset({"mp3"}),
            embed=False,
            overwrite=False,
            dry_run=False,
            model_dir=model_dir,
            whisper_model_dir=self.tmp / "wmodels",
        )
        seams = dataclasses.replace(
            sy_modes.real_seams(self.tmp / "album.py"),
            find_spec=lambda _name: None,
            which=lambda _name: "ffmpeg",
            version=lambda _name: "1.0",
        )
        with (
            mock.patch.object(sy_modes, "REQUIREMENTS", req_path),
            mock.patch.object(
                sy_modes.sy_models, "model_problems", return_value=["missing"]
            ),
            mock.patch.object(sy_modes, "_whisper_problems", return_value=[]),
        ):
            with mock.patch.object(ak_summary.os, "name", "nt"):
                problems = sy_modes.setup_problems(
                    self.tmp, options, seams, ["lyricsmith", "sync"], None
                )
            joined_nt = "\n".join(problems)
            self.assertIn(f'"{req_path}"', joined_nt)
            self.assertIn(f'"{model_dir}"', joined_nt)

            with mock.patch.object(ak_summary.os, "name", "posix"):
                problems = sy_modes.setup_problems(
                    self.tmp, options, seams, ["lyricsmith", "sync"], None
                )
            joined_posix = "\n".join(problems)
            self.assertIn(f"'{req_path}'", joined_posix)
            self.assertIn(f"'{model_dir}'", joined_posix)


if __name__ == "__main__":  # pragma: no cover - direct runner
    unittest.main()
