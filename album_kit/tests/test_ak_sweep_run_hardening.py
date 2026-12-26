"""Hardening tests for `ak_sweep_run`: link checks, sleep ordering, escaping, and limit ETA.

Split from ``test_ak_sweep_run.py`` to stay within the per-file length cap.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above
import ak_sweep_child  # noqa: E402 - import follows the sys.path bootstrap above
import ak_sweep_run  # noqa: E402 - import follows the sys.path bootstrap above

_LAYOUT = ak_layout.ToolLayout(
    tool_name="sample_tool",
    run_folder_name=".sample_run",
    is_track_name=lambda name: name.endswith(".flac"),
)


class SweepRunHardeningTest(unittest.TestCase):
    """Security and quality hardening tests for `ak_sweep_run`."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tmp = Path(self._tempdir.name).resolve()

    def test_linked_now_handles_symlink_loop_and_parent_links(self) -> None:
        lib = self.tmp / "lib"
        lib.mkdir()
        loop = lib / "loop"
        os.symlink(loop, loop)
        self.assertTrue(ak_sweep_run.linked_now(loop, lib))

        # Linked library root alias still checks intermediate segments below root.
        lib_alias = self.tmp / "lib_alias"
        os.symlink(lib, lib_alias)
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "alb").mkdir()
        os.symlink(outside, lib / "artist")
        self.assertTrue(ak_sweep_run.linked_now(lib / "artist" / "alb", lib_alias))

    def test_visit_all_skips_sleep_before_dropped_album_and_catches_linked_now_oserror(
        self,
    ) -> None:
        lib = self.tmp / "lib"
        alb1 = lib / "a1"
        alb2 = lib / "a2"
        alb3 = lib / "a3"
        alb1.mkdir(parents=True)
        alb3.mkdir(parents=True)
        outside = self.tmp / "outside"
        outside.mkdir()
        os.symlink(outside, alb2)

        sleeps: list[float] = []
        lines: list[str] = []

        def _run_child(
            _argv: object, _timeout: float, *, env: object = None
        ) -> ak_sweep_child.ChildResult:
            return ak_sweep_child.ChildResult(0)

        result = ak_sweep_run.visit_all(
            lib,
            [alb1, alb2, alb3],
            layout=_LAYOUT,
            run_child=_run_child,
            sleep=sleeps.append,
            progress=lines.append,
            plan_visit=lambda a, _n, _c: ak_sweep_run.VisitPlan((str(a),), 10.0),
            read_tally=lambda _a, _r: None,
            build_visit=lambda _a, name, _m: name,
            build_error_visit=lambda _a, name, _e: name,
            pause_s=2.5,
        )
        self.assertEqual(result.visited, ("a1", "a3"))
        self.assertEqual(result.dropped, ("a2",))
        # Only one sleep happened (before a3, not before dropped a2).
        self.assertEqual(sleeps, [2.5])

        # OSError from linked_now drops that album and continues to the next.
        lines.clear()
        real_linked = ak_sweep_run.linked_now

        def _err_on_a1(album: Path, library: Path) -> bool:
            if album == alb1:
                raise PermissionError("stat denied")
            return real_linked(album, library)

        with mock.patch.object(ak_sweep_run, "linked_now", side_effect=_err_on_a1):
            result2 = ak_sweep_run.visit_all(
                lib,
                [alb1, alb3],
                layout=_LAYOUT,
                run_child=_run_child,
                sleep=lambda _s: None,
                progress=lines.append,
                plan_visit=lambda a, _n, _c: ak_sweep_run.VisitPlan((str(a),), 10.0),
                read_tally=lambda _a, _r: None,
                build_visit=lambda _a, name, _m: name,
                build_error_visit=lambda _a, name, _e: name,
            )
        self.assertEqual(result2.visited, ("a3",))
        self.assertEqual(result2.dropped, ("a1",))
        self.assertTrue(any("stat denied" in line for line in lines))

    def test_visit_all_escapes_control_chars_and_caps_eta_by_limit(self) -> None:
        lib = self.tmp / "lib"
        lib.mkdir()
        # Synthetic paths with ESC avoid creating control-char directories on disk
        # (Windows rejects \x1b in filenames) while exercising progress escaping.
        albums = [lib / f"alb\x1b[{i}m" for i in range(6)]

        now = 0.0

        def _clock() -> float:
            nonlocal now
            now += 60.0
            return now

        lines: list[str] = []
        with (
            mock.patch.object(ak_sweep_run, "is_link_or_junction", return_value=False),
            mock.patch.object(ak_sweep_run, "run_ids", return_value=frozenset()),
            mock.patch.object(ak_sweep_child, "run_ids", return_value=frozenset()),
        ):
            result = ak_sweep_run.visit_all(
                lib,
                albums,
                layout=_LAYOUT,
                run_child=lambda _a, _t, *, env=None: ak_sweep_child.ChildResult(0),
                sleep=lambda _s: None,
                progress=lines.append,
                plan_visit=lambda a, _n, _c: ak_sweep_run.VisitPlan((str(a),), 10.0),
                read_tally=lambda _a, _r: None,
                build_visit=lambda _a, name, _m: name,
                build_error_visit=lambda _a, name, _e: name,
                limit=4,
                clock=_clock,
            )
        self.assertEqual(result.stop, ak_sweep_run.StopReason.LIMIT)
        self.assertTrue(all("\x1b" not in line for line in lines))
        # On the 4th album (index 3, visited=3, limit=4), remaining work is 1 album
        # (not 3), so ETA is based on 1 left, not 3 left.
        self.assertIn("about 1m left", lines[-1])


if __name__ == "__main__":  # pragma: no cover - direct test runner entry point
    unittest.main()
