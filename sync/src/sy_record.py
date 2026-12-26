"""Sync timing's own per-track record, which the Dock app reads while a run goes on.

A run given ``--record`` that found any track (a skipped one or an unreadable folder
counts; never a dry run) keeps
``<root>/.lyricsmith/sync/<run id>/record.json``, *root* being the folder its rows are
relative to: ``{"schema": 1, "tracks": [...]}``, one entry per planned track in plan
order. An entry names its track as its row does (``path``), and holds its ``outcome``
(an `Outcome` value) and its ``reason``: one ``{"line": ...}`` object for each line its
row prints beneath it (`sy_summary.result_lines`), an empty list for none. A track not
reached yet holds ``null`` in both, which the Dock reads as pending while the run goes on
and as not reached once it ends.

**Where it lives.** In the album's own ``.lyricsmith`` folder, where album's run records
live, so the kit's check that a record stays inside its item holds; but under ``sync/``,
a name no run id matches, so album's newest-run lookup (`lyrics_run_folders.run_order`)
never takes a sync record for an album run; album's accept removes it with the run
folder. The name is album's `lyrics_run_folders.SYNC_RECORDS_NAME`, which accept knows.
The run id is album's own form, the start time in UTC, with ``-2`` and on when taken
(`lyrics_run_folders.make_exclusive_dir`).

**When it is written.** Whole before the first track, and again after each track ends,
each time through a temporary file and one replace (`lyrics_files.replace_atomically`),
so a reader never sees half a file. Once the plan is written, ``record: <folder>/`` is
printed: the line the Dock's record rule reads.

**A record never stops the timing.** A run folder that is a link, or one that cannot be
made, says ``record: not kept: <why>`` and times without one; a rewrite that fails says
``record: stopped: <why>`` once and writes no more, leaving the last whole record.
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import sy_located  # noqa: F401 - puts the other tools and libraries on sys.path
from at_modes import say
from lyrics_files import replace_atomically
from lyrics_run_folders import (
    RUN_FOLDER_NAME,
    RUN_ID_FORMAT,
    SYNC_RECORDS_NAME,
    is_link_or_junction,
    make_exclusive_dir,
)
from sy_summary import DETAIL_INDENT, result_lines, shown_path
from sy_types import Outcome, Planned, TrackResult

#: Instant skip outcomes whose record writes are coalesced to avoid O(N^2) rewrites.
_SKIP_OUTCOMES: Final = frozenset(
    outcome for outcome in Outcome if outcome.name.startswith("SKIP_")
)
#: Coalesced skip entries buffered before forcing an intermediate record flush.
SKIP_FLUSH_COUNT = 200
#: Seconds elapsed since the last write before a skip forces an intermediate flush.
SKIP_FLUSH_INTERVAL_S = 2.0

#: The folder every sync record's folder sits in, relative to the root.
RECORD_DIR: Final = Path(RUN_FOLDER_NAME) / SYNC_RECORDS_NAME
#: The record's file name in its folder.
RECORD_FILE: Final = "record.json"
#: The record's format, which the Dock's tracks rule reads.
SCHEMA: Final = 1
#: What starts every line this module prints.
LINE_PREFIX: Final = "record: "

#: One track's entry, as JSON holds it.
Entry = dict[str, object]


def record_line(folder: Path) -> str:
    """The line naming the record *folder*, relative to the root, as the Dock reads it."""
    return f"{LINE_PREFIX}{folder.as_posix()}/"


def entry(audio: Path, root: Path, result: TrackResult | None) -> Entry:
    """*audio*'s entry: its path as its row names it, and *result*'s outcome and reason.

    With no *result* the track is not reached: its outcome and reason are null.
    """
    if result is None:
        return {"path": shown_path(audio, root), "outcome": None, "reason": None}
    notes = result_lines(result, root)[1:]
    return {
        "path": shown_path(audio, root),
        "outcome": result.outcome.value,
        "reason": [{"line": line.removeprefix(DETAIL_INDENT)} for line in notes],
    }


@dataclass(eq=False)
class Log:
    """A run's record as it fills: its file, and each planned track's entry in order."""

    file: Path
    root: Path
    entries: list[Entry]
    #: How many tracks have ended, so the next result is the next entry's.
    reached: int = 0
    #: Whether a rewrite failed, after which nothing more is written.
    stopped: bool = False
    #: Whether entries have changed since the last atomic write.
    dirty: bool = False
    #: Consecutive buffered skip entries since the last flush.
    pending_skips: int = 0
    #: Monotonic timestamp of the last record write.
    _last_write: float = field(default_factory=time.monotonic)

    def add(self, result: TrackResult) -> None:
        """Fill the next entry with *result*; coalesce instant skips, flush others."""
        if self.stopped:
            return
        self.entries[self.reached] = entry(result.audio, self.root, result)
        self.reached += 1
        self.dirty = True
        if result.outcome in _SKIP_OUTCOMES:
            self.pending_skips += 1
            if (
                self.pending_skips < SKIP_FLUSH_COUNT
                and (time.monotonic() - self._last_write) < SKIP_FLUSH_INTERVAL_S
            ):
                return
        self.flush()

    def flush(self) -> None:
        """Rewrite the record file if any buffered entries have not been written yet."""
        if self.stopped or not self.dirty:
            return
        try:
            self.write()
        except OSError as error:
            say(f"{LINE_PREFIX}stopped: {error}")
            self.stopped = True
        else:
            self.dirty = False
            self.pending_skips = 0
            self._last_write = time.monotonic()

    def write(self) -> None:
        """Replace the record file with the entries as they stand, atomically."""
        document = {"schema": SCHEMA, "tracks": self.entries}
        # ASCII escapes, so a file name that is not UTF-8 never fails the write.
        text = json.dumps(document, indent=1) + "\n"
        replace_atomically(self.file, text.encode("utf-8"))


def open_log(
    root: Path, plans: Sequence[Planned], started: datetime | None = None
) -> Log | None:
    """Make the run's record folder under *root*, write every plan, and say its line.

    *started* names the run (now when None). None, said as ``record: not kept``, when
    the folder is a link or cannot be made, or the first write fails.
    """
    when = started or datetime.now(UTC)
    try:
        folder = _make_folder(root, when)
        log = Log(
            folder / RECORD_FILE,
            root,
            [entry(planned.audio, root, None) for planned in plans],
        )
        log.write()
    except OSError as error:
        say(f"{LINE_PREFIX}not kept: {error}")
        return None
    say(record_line(folder.relative_to(root)))
    return log


def _make_folder(root: Path, started: datetime) -> Path:
    """A new folder for this run's record, under *root*'s ``.lyricsmith/sync/``.

    Raise an OSError when ``.lyricsmith`` or ``sync`` is a link or a junction, read
    without following it: a folder made through one would leave the album.
    """
    parent = root
    for part in RECORD_DIR.parts:
        parent = parent / part
        if is_link_or_junction(parent):
            raise OSError(f"{parent} is a link; the record must be inside the album")
        parent.mkdir(exist_ok=True)
    return make_exclusive_dir(parent, started.astimezone(UTC).strftime(RUN_ID_FORMAT))
