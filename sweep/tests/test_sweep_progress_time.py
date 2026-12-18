"""The sweep's per-album progress line: elapsed time, then an estimate of the time left.

The sweep's clock is the test's own (`sweep_fixtures.SweepCase.clock_s`), moved a minute
by each album the fake album tool runs, so nothing here waits. The album tool is played
by `sweep_fixtures.FakeAlbumTool`.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402, F401 - its bootstrap puts src/ and the album tool on the path
import sweep_child  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_fixtures as sf  # noqa: E402 - import follows the sys.path bootstrap above

#: Seconds the sweep's clock moves while the fake album tool runs one album.
_ALBUM_S = 60.0


class ProgressTimeTest(sf.SweepCase):
    """Each album's line says how long the sweep has run, and later how long is left."""

    def _a_minute_each(
        self,
        argv: Sequence[str],
        timeout_s: float,
        *,
        env: Mapping[str, str] | None = None,
    ) -> sweep_child.ChildResult:
        self.clock_s += _ALBUM_S
        return self.fake(argv, timeout_s, env=env)

    def test_progress_lines_carry_elapsed_then_an_estimate(self) -> None:
        self.run_child = self._a_minute_each
        self._sweep()
        self.assertEqual(
            [note for note in self.notes if note.startswith("[")],
            [
                "[1/5] Artist/A1 · 0s elapsed",
                "[2/5] Artist/A2 · 1m elapsed",
                "[3/5] Artist/A3 · 2m elapsed",
                "[4/5] Artist/A4 · 3m elapsed · about 2m left",
                "[5/5] Artist/A5 · 4m elapsed · about 1m left",
            ],
        )
