"""The repeat survey's tally: what became of each hearing record, and the summary printed.

A record read from the hearing log is either *not considered* (`Ignored`: another
kind, another model, not judged sung, or no transcript kept), *passed over* once
considered (`PassedOver`: its path cannot be read safely or listed, or its track or
text is not the one heard, or cannot be read), or *measured*: its transcript's words
over its text's, a ratio counted into one of the histogram's buckets (`RATIO_BOUNDS`)
and listed when at or over the multiple. The summary (`format_summary`) prints every
count exactly, every reason even at zero, and never a path, a transcript or a text:
the list is private track data, and the summary only counts it. Nothing here reads or writes a file.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

import sweep_located  # noqa: F401 - puts album and the libraries on sys.path
from stdio_utf8 import spell_unsafe

#: Where each of the histogram's buckets ends, lowest first: a ratio on a bound counts
#: in the bucket above it, as a ratio on the multiple is listed.
RATIO_BOUNDS: Final = (1.2, 1.4, 1.6, 2.0)


class Ignored(StrEnum):
    """Why a record is not considered: it is not a sung machine-timed hearing by the model."""

    OTHER_KIND = "another kind"
    OTHER_MODEL = "another model"
    NOT_SUNG = "not judged sung"
    NO_TRANSCRIPT = "no transcript kept"


class PassedOver(StrEnum):
    """Why a considered record is passed over: its track or its text cannot be measured."""

    NOT_NORMAL = "path not lexically normal"
    OUTSIDE = "outside the library"
    LINKED = "reached through a link"
    UNLISTABLE = "path a list cannot hold"
    MISSING = "track missing"
    UNREADABLE = "text unreadable"
    NOT_MACHINE_TIMED = "no machine-timed text now"
    CHANGED = "text changed since heard"
    NO_WORDS = "text of no words"


def bucket_label(index: int) -> str:
    """The histogram bucket *index*'s label: under the first bound, between two, or over."""
    if index == 0:
        return f"under {RATIO_BOUNDS[0]}"
    if index == len(RATIO_BOUNDS):
        return f"{RATIO_BOUNDS[-1]} and over"
    return f"{RATIO_BOUNDS[index - 1]} to {RATIO_BOUNDS[index]}"


@dataclass
class RepeatTally:
    """Every record's fate, counted, and the tracks listed, in the order measured."""

    model: str
    multiple: float
    read: int = 0
    ignored: Counter[Ignored] = field(default_factory=Counter)
    passed: Counter[PassedOver] = field(default_factory=Counter)
    buckets: Counter[int] = field(default_factory=Counter)
    #: Each track listed once, by its path below the resolved library, in the order
    #: measured.
    listed: dict[str, None] = field(default_factory=dict)
    unread_files: int = 0

    def add_ratio(self, path: str, ratio: float) -> None:
        """Count *ratio* into its bucket, and list *path* when it reaches the multiple."""
        self.buckets[bisect_right(RATIO_BOUNDS, ratio)] += 1
        if ratio >= self.multiple:
            self.listed[path] = None

    @property
    def considered(self) -> int:
        """The records read less those not considered."""
        return self.read - sum(self.ignored.values())

    @property
    def measured(self) -> int:
        """The considered records less those passed over."""
        return self.considered - sum(self.passed.values())


def format_summary(tally: RepeatTally) -> str:
    """The summary's lines, each ending in a newline: counts only, every reason shown."""
    lines = [
        f"model: {spell_unsafe(tally.model)}",
        f"multiple: {tally.multiple}",
        f"records read: {tally.read}",
    ]
    lines += [f"not considered, {why}: {tally.ignored[why]}" for why in Ignored]
    lines.append(f"considered: {tally.considered}")
    lines += [f"passed over, {why}: {tally.passed[why]}" for why in PassedOver]
    lines.append(f"measured: {tally.measured}")
    lines += [
        f"ratio {bucket_label(index)}: {tally.buckets[index]}"
        for index in range(len(RATIO_BOUNDS) + 1)
    ]
    lines.append(f"listed: {len(tally.listed)}")
    lines.append(f"hearing files not read: {tally.unread_files}")
    return "".join(line + "\n" for line in lines)
