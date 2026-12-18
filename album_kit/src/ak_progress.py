"""Elapsed time and a time-left estimate for a library sweep's per-album progress line.

A sweep over a large library prints ``[i/N] <album>`` before each album; on its own that
line says how far along the sweep is but not how long it has run or how long is left.
`SweepTimer` supplies the suffix the sweep appends to the printed line:
`` · 29m elapsed · about 48m left``. `format_duration` writes the compact durations.

The estimate is the sweep's elapsed time divided by the albums it actually visited, times
the albums still pending. Albums passed over (resumed as done, or held) and albums
dropped as linked are not counted as visits: they take next to no time, so counting them
would shrink the average and promise an early finish. Elapsed time includes any
``--pause-seconds`` pauses, which are part of what each visit really costs.

Entry point assumptions: imported only, with ``src/`` on ``sys.path``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Final

#: Visits needed before the line shows an estimate: the first few albums' times say
#: little about the rest, and one slow album would swing a one-visit average wildly.
MIN_VISITS_FOR_ESTIMATE: Final = 3

_SECONDS_PER_MINUTE: Final = 60
_SECONDS_PER_HOUR: Final = 3600
#: Joins the album name and each part of the suffix on the printed line.
_SEPARATOR: Final = " · "


def format_duration(seconds: float) -> str:
    """Write *seconds* as ``45s``, ``12m`` or ``1h 05m``, rounded down; negative is 0s."""
    whole = max(0, int(seconds))
    if whole < _SECONDS_PER_MINUTE:
        return f"{whole}s"
    if whole < _SECONDS_PER_HOUR:
        return f"{whole // _SECONDS_PER_MINUTE}m"
    hours, rest = divmod(whole, _SECONDS_PER_HOUR)
    return f"{hours}h {rest // _SECONDS_PER_MINUTE:02d}m"


class SweepTimer:
    """Time one sweep from its creation and build its progress-line suffix.

    *clock* is a monotonic clock in seconds (``time.monotonic`` by default), injected so
    tests can move time by hand.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Start timing now, by *clock*, with no visits counted."""
        self._clock = clock
        self._start = clock()
        self._visits = 0

    def count_visit(self) -> None:
        """Count one album the sweep actually visited (not passed over or dropped)."""
        self._visits += 1

    def suffix(self, left: int) -> str:
        """The text after an album's name: elapsed, then an estimate for *left* albums.

        *left* counts the album about to be visited and every album after it. The
        estimate appears only once `MIN_VISITS_FOR_ESTIMATE` visits are counted.
        """
        elapsed = self._clock() - self._start
        text = f"{_SEPARATOR}{format_duration(elapsed)} elapsed"
        if self._visits < MIN_VISITS_FOR_ESTIMATE:
            return text
        estimate = elapsed / self._visits * left
        return f"{text}{_SEPARATOR}about {format_duration(estimate)} left"
