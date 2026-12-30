"""Round 4 regression tests for ``sweep_rescan`` (LS-R4-06, LS-R4-26)."""

from __future__ import annotations

import contextlib
import io
import os
import sys
import unittest
from collections.abc import Iterator, Sequence
from datetime import timedelta
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402, F401 - puts sweep/src and album/src on sys.path
import lyrics_checked  # noqa: E402 - follows sweep bootstrap above
import lyrics_inventory  # noqa: E402 - follows sweep bootstrap above
import sweep_fixtures as sf  # noqa: E402 - follows sweep bootstrap above
import sweep_rescan  # noqa: E402 - follows sweep bootstrap above
from sweep_child import ChildResult  # noqa: E402 - follows sweep bootstrap above
from test_sweep_rescan import NOW  # noqa: E402 - shared clock constant


class RescanR4FixesTest(sf.IsolatedCase):
    """Dry-run counts/exit alignment, relinked album re-check, and KeyboardInterrupt absorb."""

    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "library"
        self.album = self.lib / "Artist" / "Album"
        self.tracks = [
            sf.add_track(self.album, "01 Missing.mp3"),
            sf.add_track(self.album, "02 Recent.mp3"),
            sf.add_track(self.album, "03 Untimed.mp3", txt="plain\n"),
        ]
        old = NOW - timedelta(days=120)
        recent = NOW - timedelta(days=5)
        lyrics_checked.save_checked(
            lyrics_checked.checked_path(os.environ),
            {
                lyrics_checked.track_key(self.tracks[0]): lyrics_checked.CheckedRecord(
                    checked=old,
                    status="not found",
                ),
                lyrics_checked.track_key(self.tracks[1]): lyrics_checked.CheckedRecord(
                    checked=recent,
                    status="not found",
                ),
            },
        )

    def _run(
        self,
        args: Sequence[str],
        *,
        runner: object = None,
    ) -> tuple[int, str, str]:
        if runner is None:

            def _ok(_argv: Sequence[str], _timeout: float) -> ChildResult:
                return ChildResult(0)

            runner = _ok
        out = io.StringIO()
        err = io.StringIO()
        wiring = sweep.Wiring(
            run_child=runner,  # type: ignore[arg-type]
            sleep=lambda _s: None,
            now=lambda: NOW,
        )
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sweep.main(
                ["--library", str(self.lib), "--mode", "rescan", *args],
                wiring=wiring,
            )
        return code, out.getvalue(), err.getvalue()

    def test_dry_run_counts_missing_and_untimed_and_exits_1_on_unreadable(
        self,
    ) -> None:
        code, out, _err = self._run(["--dry-run", "--rescan-kinds", "missing,untimed"])
        self.assertEqual(code, 0)
        self.assertIn(
            "rescan: 0 synced · 1 unsynced · 1 missing · 1 skipped · 0 errors", out
        )
        with mock.patch.object(
            lyrics_inventory, "classify_track", side_effect=OSError("bad")
        ):
            code2, out2, _err2 = self._run(["--dry-run"])
        self.assertEqual(code2, 1)
        self.assertIn("3 errors", out2)

    def test_relinked_album_skipped_and_keyboard_interrupt_absorbs_union(self) -> None:
        seen: list[list[str]] = []

        def record_child(argv: Sequence[str], _timeout: float) -> ChildResult:
            seen.append(list(argv))
            return ChildResult(0)

        with mock.patch.object(
            sweep_rescan.sweep_survey, "is_linked", return_value=True
        ):
            code, out, err = self._run(
                ["--pause-seconds", "0"],
                runner=record_child,
            )
        self.assertEqual(code, 0, out)
        self.assertEqual(seen, [])
        self.assertIn("since the survey", err)

        changed = self.tmp / "kb-changed.txt"
        absorbed: list[bool] = []
        real_union = sweep_rescan.sweep_changed.changed_union

        @contextlib.contextmanager
        def spy_union(path: Path, notice: object) -> Iterator[object]:
            with real_union(path, notice) as union_obj:  # type: ignore[arg-type]
                assert union_obj is not None
                orig = union_obj.absorb

                def record_absorb(album: Path, *, started: bool = True) -> None:
                    absorbed.append(started)
                    orig(album, started=started)

                with mock.patch.object(union_obj, "absorb", side_effect=record_absorb):
                    yield union_obj

        def raise_kb(_argv: Sequence[str], _timeout: float) -> ChildResult:
            raise KeyboardInterrupt

        with mock.patch.object(
            sweep_rescan.sweep_changed, "changed_union", side_effect=spy_union
        ):
            code, _out, _err = self._run(
                ["--pause-seconds", "0", "--changed-list", str(changed)],
                runner=raise_kb,
            )
        self.assertEqual(code, 130)
        self.assertEqual(absorbed, [True])


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
