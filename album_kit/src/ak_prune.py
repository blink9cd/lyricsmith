"""Prune rules and folder removal for album-tool run directories.

A run folder goes only when it holds nothing that is not already back in the album's
files: a run whose tracks are undone with nothing displaced, a backup that never
finished (no manifest), or a folder an earlier prune renamed to ``.pruning`` and did
not finish deleting. The newest readable run goes only when every run left behind is
undone, so a plain undo after the prune can only land on a run with nothing left to do.

`classify` and `judge` are pure; `scan`, `remove_folder`, and `prune_album` read and
mutate the tool's run folder configured by `ToolLayout`, which itself stays.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path

from ak_album import AcquireLock, album_lock
from ak_delete import chosen_delete
from ak_errors import AlbumKitError
from ak_files import is_link_entry
from ak_layout import ToolLayout
from ak_run_folders import (
    manifest_present,
    refuse_linked_run_folder,
    run_order,
    run_parent,
)

#: How a folder is deleted once renamed; a test passes one that fails.
Delete = Callable[[Path], None]

#: What a folder is renamed to end with before it is deleted: no run-id name ends so.
PRUNING_SUFFIX = ".pruning"


class RunState(StrEnum):
    """Lifecycle state recorded by a run's manifest."""

    BACKED_UP = "backed_up"
    COMPLETE = "complete"
    UNDONE = "undone"


class Kind(StrEnum):
    """What a run-id entry of a run folder turned out to be when read."""

    RUN = "run"
    UNREADABLE = "unreadable"
    NO_MANIFEST = "no manifest"
    NOT_FOLDER = "not a folder"
    LEFTOVER = "leftover"


class Outcome(StrEnum):
    """What prune does with one entry, as its report row says it."""

    REMOVE_UNDONE = "removed: undone"
    REMOVE_UNFINISHED = "removed: unfinished backup"
    REMOVE_LEFTOVER = "removed: left by an earlier prune"
    KEEP_NOT_FOLDER = "kept: not a run folder"
    KEEP_UNREADABLE = "kept: unreadable manifest"
    KEEP_NOT_UNDONE = "kept: not undone"
    KEEP_DISPLACED = "kept: holds displaced files"
    KEEP_NEWEST = "kept: newest, another run is not undone"


#: The outcomes that remove their folder.
_REMOVALS = frozenset(
    {Outcome.REMOVE_UNDONE, Outcome.REMOVE_UNFINISHED, Outcome.REMOVE_LEFTOVER}
)
#: The kinds `select_run` takes for a run: a folder holding a manifest, read or not.
_RUN_KINDS = frozenset({Kind.RUN, Kind.UNREADABLE})


@dataclass(frozen=True)
class PruneRunInfo:
    """Tool-inspected facts about one readable run folder."""

    state: RunState
    displaced: bool


#: Tool callback inspecting a run folder; raises `AlbumKitError` or `OSError` if unreadable.
InspectRun = Callable[[Path], PruneRunInfo]


@dataclass(frozen=True)
class Found:
    """One run-id entry as a scan read it: its name, sort key, kind, and manifest facts.

    *state* and *displaced* are populated only for a `Kind.RUN`; *detail* is an
    unreadable entry's reason. *parent* is the run folder holding the entry.
    """

    name: str
    order: tuple[str, int]
    kind: Kind
    state: RunState | None = None
    displaced: bool = False
    detail: str | None = None
    parent: Path = field(kw_only=True)


@dataclass(frozen=True)
class Verdict:
    """One entry's outcome, with the state and reason its report row shows.

    *parent* is the run folder holding the entry, where its removal renames it.
    """

    name: str
    state: RunState | None
    outcome: Outcome
    detail: str | None = None
    parent: Path = field(kw_only=True)

    @property
    def path(self) -> Path:
        """The entry's folder: its name in the run folder."""
        return self.parent / self.name

    @property
    def removes(self) -> bool:
        """Whether the outcome removes the folder."""
        return self.outcome in _REMOVALS

    @property
    def leftover(self) -> bool:
        """Whether the folder is one an earlier prune left: removed before any rename."""
        return self.outcome is Outcome.REMOVE_LEFTOVER


def classify(found: Found) -> Verdict:
    """Return *found*'s outcome by its kind and state, before the newest-run rule."""
    by_kind = {
        Kind.NOT_FOLDER: Outcome.KEEP_NOT_FOLDER,
        Kind.LEFTOVER: Outcome.REMOVE_LEFTOVER,
        Kind.NO_MANIFEST: Outcome.REMOVE_UNFINISHED,
        Kind.UNREADABLE: Outcome.KEEP_UNREADABLE,
    }
    if found.kind in by_kind:
        outcome = by_kind[found.kind]
    elif found.state is not RunState.UNDONE:
        outcome = Outcome.KEEP_NOT_UNDONE
    elif found.displaced:
        outcome = Outcome.KEEP_DISPLACED
    else:
        outcome = Outcome.REMOVE_UNDONE
    return Verdict(found.name, found.state, outcome, found.detail, parent=found.parent)


def judge(entries: Iterable[Found]) -> tuple[Verdict, ...]:
    """Return every entry's verdict, oldest first, with the newest-run rule applied.

    Plain undo and check act on the newest run, so that run goes only when every run
    left behind is undone. Left behind is every other run kept, a newer unreadable one
    included, and an unreadable one counts as not undone. Older removable runs go
    either way.
    """
    ordered = sorted(entries, key=lambda e: e.order)
    verdicts = [classify(e) for e in ordered]
    runs = [i for i, e in enumerate(ordered) if e.kind in _RUN_KINDS]
    readable = [i for i in runs if ordered[i].kind is Kind.RUN]
    if readable and verdicts[readable[-1]].removes:
        newest = readable[-1]
        left = (verdicts[i] for i in runs if i != newest and not verdicts[i].removes)
        if any(v.state is not RunState.UNDONE for v in left):
            verdicts[newest] = replace(verdicts[newest], outcome=Outcome.KEEP_NEWEST)
    return tuple(verdicts)


# --- Reading the run folder ----------------------------------------------------------


def scan(parent: Path, inspect: InspectRun, layout: ToolLayout) -> tuple[Found, ...]:
    """Scan *parent* for run-id entries and ``.pruning`` leftovers, skipping ignored names.

    `layout.lock_name`, `layout.ignored_entries`, and any non-run-id names are skipped.
    Listing *parent* raises any `OSError` it raises; a single unreadable entry is
    reported as `Kind.UNREADABLE` instead.
    """
    ignored = layout.ignored_entries | {layout.lock_name}
    found: list[Found] = []
    for entry in parent.iterdir():
        if entry.name in ignored:
            continue
        base = entry.name.removesuffix(PRUNING_SUFFIX)
        order = run_order(base)
        if order is not None:
            leftover = base != entry.name
            found.append(_read_entry(entry, order, inspect, leftover=leftover))
    return tuple(found)


def _read_entry(
    entry: Path, order: tuple[str, int], inspect: InspectRun, *, leftover: bool
) -> Found:
    """Classify one run-id entry: its kind, and a readable run's state and displaced flag."""
    parent = entry.parent
    # A junction reads as a folder, so test it via a single lstat: never read or delete as a run.
    try:
        found = os.lstat(entry)
    except (FileNotFoundError, NotADirectoryError):
        return Found(entry.name, order, Kind.NOT_FOLDER, parent=parent)
    if is_link_entry(found) or not stat.S_ISDIR(found.st_mode):
        return Found(entry.name, order, Kind.NOT_FOLDER, parent=parent)
    if leftover:
        return Found(entry.name, order, Kind.LEFTOVER, parent=parent)
    try:
        present = manifest_present(entry)
    except OSError as error:
        return Found(
            entry.name, order, Kind.UNREADABLE, detail=str(error), parent=parent
        )
    if not present:
        return Found(entry.name, order, Kind.NO_MANIFEST, parent=parent)
    try:
        info = inspect(entry)
    except (AlbumKitError, OSError) as error:
        return Found(
            entry.name, order, Kind.UNREADABLE, detail=str(error), parent=parent
        )
    return Found(entry.name, order, Kind.RUN, info.state, info.displaced, parent=parent)


# --- Removing ------------------------------------------------------------------------


def remove_folder(verdict: Verdict, delete: Delete) -> str | None:
    """Rename *verdict*'s folder out of run-id names, then delete it; return any error.

    Renamed first, inside the run folder, so a prune stopped part-way never leaves a
    half-deleted folder that still reads as a run. A leftover already carries the
    suffix. Returns the `OSError`'s text, or None when the folder is gone.
    """
    path = verdict.path
    try:
        if not verdict.leftover:
            renamed = verdict.parent / f"{verdict.name}{PRUNING_SUFFIX}"
            path.rename(renamed)
            path = renamed
        delete(path)
    except OSError as error:
        return str(error)
    return None


@dataclass(frozen=True)
class PruneRow:
    """One entry's verdict, and its removal's error when it failed."""

    verdict: Verdict
    error: str | None = None


@dataclass(frozen=True)
class PruneReport:
    """A prune's rows, oldest first, and whether it was a dry run."""

    rows: tuple[PruneRow, ...]
    dry_run: bool

    @property
    def removed(self) -> int:
        """The folders removed, or that a dry run would remove."""
        return sum(r.verdict.removes and r.error is None for r in self.rows)

    @property
    def kept(self) -> int:
        """The folders kept by the rules."""
        return sum(not r.verdict.removes for r in self.rows)

    @property
    def errors(self) -> int:
        """The removals that failed."""
        return sum(r.error is not None for r in self.rows)


def prune_album(
    album: Path,
    *,
    layout: ToolLayout,
    dry_run: bool,
    acquire_lock: AcquireLock,
    inspect: InspectRun,
    delete: Delete | None = None,
) -> PruneReport:
    """Judge *album*'s run folders and remove unneeded ones while holding its lock.

    An album with no run folder has nothing to prune, and nothing is created. A dry
    run holds the lock too, so its table matches what a real pass would act on.
    Leftovers go first, so none blocks the rename of the run it is named for.
    *delete* None resolves `ak_delete.chosen_delete()` at call time.
    """
    delete = chosen_delete() if delete is None else delete
    refuse_linked_run_folder(album, layout)
    parent = run_parent(album, layout)
    if parent is None:
        return PruneReport((), dry_run)
    with album_lock(album, layout, acquire=acquire_lock):
        verdicts = judge(scan(parent, inspect, layout))
        errors: dict[Path, str | None] = {}
        if not dry_run:
            for verdict in sorted(
                (v for v in verdicts if v.removes), key=lambda v: not v.leftover
            ):
                errors[verdict.path] = remove_folder(verdict, delete)
    return PruneReport(
        tuple(PruneRow(v, errors.get(v.path)) for v in verdicts), dry_run
    )
