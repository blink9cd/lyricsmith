"""TDD regression tests for triage, child killpg, sweep/rescan records, and tag_refresh."""

from __future__ import annotations

import io
import json
import os
import signal
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
if str(_DOCK_DIR) not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR))

import dock  # noqa: E402, F401 - puts dock_kit and src/ on sys.path
import dk_global_record  # noqa: E402 - dock_kit module
import ld_child  # noqa: E402 - sibling src/ module
import ld_doctor  # noqa: E402 - sibling src/ module
import ld_global  # noqa: E402 - sibling src/ module
import ld_sweep_record  # noqa: E402 - sibling src/ module
import ld_tag_refresh  # noqa: E402 - sibling src/ module
import ld_triage  # noqa: E402 - sibling src/ module
import library_walk  # noqa: E402 - shared library


class TriageChildSweepTagRefreshFixesTest(unittest.TestCase):
    """Triage run_order/symlink/exit2, killpg, sweep/rescan, and tag_refresh."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_triage_uses_run_order_skips_hidden_accepts_symlink_root_and_exit2_summary(
        self,
    ) -> None:
        lib = self.root / "real_lib"
        album = lib / "Artist" / "Album"
        run_root = album / ".lyricsmith"
        for run_id, track in (
            ("20260301T000000Z-2", "old.mp3"),
            ("20260301T000000Z-10", "newest.mp3"),
            (".pruning", "pruning.mp3"),
        ):
            p = run_root / run_id / "manifest.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "tracks": [
                            {
                                "path": track,
                                "after": {
                                    "status": "error",
                                    "error": {"stage": "fetch", "message": "boom"},
                                },
                            }
                        ],
                    }
                ),
                encoding="utf-8",
                newline="\n",
            )
        # Hidden directory at artist level must be skipped.
        hidden = (
            lib
            / ".hidden"
            / "Album"
            / ".lyricsmith"
            / "20260301T000000Z"
            / "manifest.json"
        )
        hidden.parent.mkdir(parents=True, exist_ok=True)
        hidden.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "tracks": [
                        {
                            "path": "hidden.mp3",
                            "after": {
                                "status": "error",
                                "error": {"stage": "fetch", "message": "boom"},
                            },
                        }
                    ],
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        link_lib = self.root / "link_lib"
        os.symlink(lib, link_lib)
        out = io.StringIO()
        code = ld_triage.run_triage(library=link_lib, stream=out)
        self.assertEqual(code, 0)
        self.assertIn("newest.mp3", out.getvalue())
        self.assertNotIn("old.mp3", out.getvalue())
        self.assertNotIn("pruning.mp3", out.getvalue())
        self.assertNotIn("hidden.mp3", out.getvalue())

        # Exit 2 emits parseable triage: summary line.
        out2 = io.StringIO()
        err2 = io.StringIO()
        code2 = ld_triage.run_triage(
            library=self.root / "missing", stream=out2, err_stream=err2
        )
        self.assertEqual(code2, 2)
        self.assertIn(
            "triage: 0 albums · 0 low confidence · 0 not sung · 0 flagged · 1 errors",
            out2.getvalue(),
        )

    def test_child_signals_process_group_on_stop(self) -> None:
        class _PidProc:
            pid = 4242

            def wait(self, timeout: float | None = None) -> int:
                return 130

            def send_signal(self, sig: int) -> None:
                raise AssertionError("should use killpg when pid > 1")

            def kill(self) -> None:
                pass

        if hasattr(os, "killpg"):
            with mock.patch.object(os, "killpg") as killpg_mock:
                ld_child._signal_stop(_PidProc())
            killpg_mock.assert_called_once_with(4242, signal.SIGINT)

    def test_sweep_record_offline_skipped_intermediate_symlink_and_escaped_reveal(
        self,
    ) -> None:
        lib = self.root / "Music"
        outside = self.root / "Outside"
        (outside / "Album").mkdir(parents=True)
        lib.mkdir()
        os.symlink(outside, lib / "LinkedArtist")
        self.assertIsNone(ld_sweep_record._safe_album_reveal(lib, "LinkedArtist/Album"))
        self.assertIsNone(
            ld_sweep_record._safe_album_reveal(lib, "Artist/Bad\\x1bName")
        )

        summary, _rec = ld_sweep_record.sweep_record_and_summary(
            "run",
            [
                "Artist/Off  20260101T000000Z  0  offline  0  0  0  0  0  0  0  0  0  0",
                "finished; albums left: 0",
            ],
            lib,
            code=0,
        )
        self.assertIn("1 offline", summary)

        sil_summary, _sil_rec = ld_sweep_record.sweep_record_and_summary(
            "silence",
            ["albums measured: 1", "albums skipped: 2", "silent: 0", "not measured: 0"],
            lib,
            code=0,
        )
        self.assertIn("2 skipped", sil_summary)

        # run_rescan always emits a parseable rescan: summary line on exit 2.
        buf = io.StringIO()
        code = ld_global.run_rescan(library=lib, runner=lambda _a: (2, []), stream=buf)
        self.assertEqual(code, 2)
        self.assertIn(
            "rescan: 0 synced · 0 unsynced · 0 missing · 0 skipped · 1 errors",
            buf.getvalue(),
        )
        self.assertIn(dk_global_record.GLOBAL_RECORD_PREFIX, buf.getvalue())

    def test_explicit_invalid_tag_refresh_script_fails_instead_of_fallback(
        self,
    ) -> None:
        changed = self.root / "changed.txt"
        changed.write_text("/a.mp3\n", encoding="utf-8", newline="\n")
        notices: list[str] = []
        missing_script = self.root / "missing_tag_refresh.py"
        # find_tag_refresh must NOT fall back to PATH when explicit script is invalid.
        self.assertIsNone(
            ld_tag_refresh.find_tag_refresh(
                missing_script, which=lambda _n: "/usr/bin/tag_refresh"
            )
        )
        # refresh_if_enabled must fail non-zero and emit a clear notice.
        code = ld_tag_refresh.refresh_if_enabled(
            changed,
            environ={"HOME": str(self.root)},
            script_override=missing_script,
            notice=notices.append,
        )
        self.assertEqual(code, 1)
        self.assertTrue(any("missing_tag_refresh.py" in n for n in notices))
        self.assertEqual(
            ld_tag_refresh.refresh_if_enabled(
                self.root / "empty.txt",
                environ={"HOME": str(self.root)},
                script_override=missing_script,
                notice=notices.append,
            ),
            0,
        )
        self.assertEqual(
            ld_doctor._default_library({"HOME": str(self.root)}),
            self.root / Path(library_walk.DEFAULT_LIBRARY.removeprefix("~/")),
        )


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
