"""Accepted-run records outside the library, run-folder removal, and library accept walk.

Accept removes an album's tool run folder after preserving each run's manifest under the
user's state directory (`records_root`) beside an ``album.txt`` naming the album. The
run folder is renamed to ``<run_folder>.accepting`` first so an interrupted accept never
leaves a half-deleted folder that still reads as active runs.

Where a host refuses to rename a folder holding an open file (`RENAMES_HELD_FOLDERS`
false on Windows, while the album lock is held), entries other than the lock are moved
into a newly created ``.accepting`` folder and deleted there; `drop_lock_folder` then
removes the empty run folder after the lock is released. A layout that shares another's
lock keeps no lock in its run folder, so every entry is moved and the lock folder is
never touched; the layout owning a shared lock keeps it while a sharer's run folder
exists (`ToolLayout.lock_sharers`).

`AcceptTally`, `AlbumAcceptOutcome`, `refusal_reason`, `format_summary`, and
`accept_library` provide the shared library-level walker that skips linked albums,
isolates per-album failures, and accumulates counts.
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import ak_summary
from ak_album import LockHeldError
from ak_delete import (
    DeleteFolder,
    StatLike,
    TreeChangedError,
    chosen_delete,
    same_folder,
)
from ak_errors import AlbumKitError, ReadBackError
from ak_files import is_link_entry, read_regular, sync_folder
from ak_layout import ToolLayout
from ak_run_folders import (
    RUN_ID_FORMAT,
    RunFolderLinkError,
    is_link_or_junction,
    make_exclusive_dir,
    run_order,
)
from ak_state import STATE_FOLDER_MODE, make_state_folder, state_root, write_state_file
from ak_summary import spell_unsafe

#: How one record file is written; a test passes one that fails or writes wrong bytes.
Write = Callable[[Path, bytes], None]
#: How a folder's entries are flushed to disk; a test passes one that records the call.
Sync = Callable[[Path], None]
#: How a folder is deleted once renamed.
Delete = DeleteFolder

#: The suffix appended to a run folder while accept deletes it.
ACCEPTING_SUFFIX: Final = ".accepting"
#: The file naming the album the records came from.
ALBUM_FILE: Final = "album.txt"
#: Each run's manifest copy is named for its run id, with this suffix.
RECORD_SUFFIX: Final = ".json"
#: How many hex digits of the album path's sha256 name its records folder.
_HASH_DIGITS: Final = 16
_ENCODING: Final = "utf-8"
#: Whether this host renames a folder while a file inside it is open.
RENAMES_HELD_FOLDERS: Final = sys.platform != "win32"
#: Whether `drop_lock_folder` keeps a shared lock on POSIX so a sharer cannot race unlink.
_KEEP_SHARED_LOCK = os.name == "posix"
#: Why `drop_lock_folder` kept the run folder: it reads as another folder now.
KEPT_ANOTHER: Final = "it is another folder than the one accept held"
#: Why `drop_lock_folder` kept the run folder: it holds more than its lock.
KEPT_FILLED: Final = "it holds more than its lock"
#: What the library summary calls cleared vs. dry-run albums.
_CLEARED: Final = "cleared"
_WOULD_CLEAR: Final = "would clear"
_OTHER_REASON: Final = "could not start"


class RecordsReadBackError(ReadBackError):
    """A records file did not read back as the bytes it was copied from."""


class UnsafeAcceptingError(AlbumKitError):
    """The run folder or its ``.accepting`` sibling is a link, junction, or non-folder."""


class LeftoverAcceptingError(AlbumKitError):
    """A ``.accepting`` folder is already present: finish it before renaming again."""


@dataclass(frozen=True)
class RunRecord:
    """One run's identifier and raw manifest bytes to archive outside the library."""

    run_id: str
    manifest_bytes: bytes


# --- The records folder --------------------------------------------------------------


def records_root(layout: ToolLayout, environ: Mapping[str, str]) -> Path:
    """Return the root folder for *layout*'s accepted records under *environ*'s state dir."""
    return state_root(environ) / layout.tool_name / "accepted"


def make_records_folder(
    root: Path, album: Path, now: datetime, *, sync: Sync = sync_folder
) -> Path:
    """Create and return an exclusive records folder for *album* under *root*.

    Named ``<UTC run_id>-<16-hex sha256 of resolved album path>``, created exclusively
    with mode ``0o700`` (as are any missing parents of *root*), and *root* is synced
    through *sync* before returning.
    """
    make_state_folder(root)
    digest = hashlib.sha256(os.fsencode(os.path.realpath(album))).hexdigest()
    stamp = now.astimezone(UTC).strftime(RUN_ID_FORMAT)
    folder = make_exclusive_dir(
        root, f"{stamp}-{digest[:_HASH_DIGITS]}", mode=STATE_FOLDER_MODE
    )
    sync(root)
    return folder


def write_records(
    folder: Path,
    album: Path,
    runs: Iterable[RunRecord],
    *,
    write: Write = write_state_file,
) -> None:
    """Write ``album.txt`` and each run's manifest into *folder*, then confirm all.

    Validates each `RunRecord.run_id` with `run_order` and rejects duplicate run ids.
    Every file is written via *write* and then read back without following links.
    Raises `RecordsReadBackError` if any file's bytes differ from its source.
    """
    sources: dict[Path, bytes] = {
        folder / ALBUM_FILE: os.fsencode(os.path.realpath(album)) + b"\n"
    }
    seen_ids: set[str] = set()
    for run in runs:
        if run_order(run.run_id) is None:
            raise ValueError(f"invalid run id: {run.run_id!r}")
        if run.run_id in seen_ids:
            raise ValueError(f"duplicate run id: {run.run_id!r}")
        seen_ids.add(run.run_id)
        sources[folder / f"{run.run_id}{RECORD_SUFFIX}"] = run.manifest_bytes
    for target, data in sources.items():
        write(target, data)
    for target, data in sources.items():
        if read_regular(target, len(data) + 1, follow=False) != data:
            raise RecordsReadBackError(f"{target} did not read back as copied")


# --- Removing the run folder ---------------------------------------------------------


def _accepting_name(layout: ToolLayout) -> str:
    """Return the ``.accepting`` sibling name for *layout*'s run folder."""
    return f"{layout.run_folder_name}{ACCEPTING_SUFFIX}"


def refuse_unsafe_accepting(path: Path) -> None:
    """Raise `UnsafeAcceptingError` when *path* is a link, junction, or non-folder."""
    try:
        status = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return
    if is_link_entry(status) or not stat.S_ISDIR(status.st_mode):
        raise UnsafeAcceptingError(
            f"{path.name} in {path.parent} is a symbolic link or junction, or not a "
            "folder; it is not deleted"
        )


def remove_run_folder(
    album: Path,
    layout: ToolLayout,
    delete: Delete | None = None,
    *,
    rename_whole: bool | None = None,
) -> str | None:
    """Rename *album*'s run folder to its ``.accepting`` sibling, then delete it.

    Returns the `OSError`'s text when renaming or deleting fails, or None when gone.
    Raises `LeftoverAcceptingError` if a ``.accepting`` folder already exists, and
    `UnsafeAcceptingError` for a link or non-folder at either name. When *rename_whole*
    is False, entries other than `layout.lock_name` are moved into a new ``.accepting``
    folder and deleted, leaving the run folder holding only its lock for
    `drop_lock_folder`. A layout that shares its lock keeps no lock here, so every entry
    is moved.
    """
    delete = chosen_delete() if delete is None else delete
    if rename_whole is None:
        rename_whole = RENAMES_HELD_FOLDERS
    accepting = _accepting_name(layout)
    folder, renamed = album / layout.run_folder_name, album / accepting
    refuse_unsafe_accepting(renamed)
    if os.path.lexists(renamed):
        raise LeftoverAcceptingError(
            f"{accepting} in {album} is left by an earlier accept; finish it first"
        )
    refuse_unsafe_accepting(folder)
    try:
        if rename_whole:
            folder.rename(renamed)
        else:
            decided = os.lstat(folder)
            keep = None if layout.shares_lock else layout.lock_name
            _move_entries(folder, renamed, decided=decided, keep=keep)
        delete(renamed)
    except OSError as error:
        return str(error)
    return None


def _confirm_folder(folder: Path, decided: StatLike) -> None:
    """Raise `TreeChangedError` unless *folder* still matches *decided*."""
    if not same_folder(os.lstat(folder), decided):
        msg = "is a link, not a folder, or another folder than the one checked"
        raise TreeChangedError(errno.ENOTDIR, msg, str(folder))


def _move_entries(
    folder: Path, renamed: Path, *, decided: StatLike, keep: str | None
) -> None:
    """Create *renamed* exclusively and move every entry of *folder* except *keep*."""
    os.mkdir(renamed)
    _confirm_folder(folder, decided)
    names = sorted((n for n in os.listdir(folder) if n != keep), key=_move_order)
    for name in names:
        _confirm_folder(folder, decided)
        os.rename(folder / name, renamed / name)


def _move_order(name: str) -> tuple[bool, tuple[str, int], str]:
    """Order entries so non-run-ids (e.g. ``.pruning``) move first, then runs oldest first."""
    order = run_order(name)
    return order is not None, order or ("", 0), name


def drop_lock_folder(album: Path, layout: ToolLayout, decided: StatLike) -> str | None:
    """Remove the run folder once it holds only its lock (a sharing layout: nothing).

    *decided* is the folder's `os.lstat` captured while the lock was held. Returns why
    the folder was kept (`KEPT_ANOTHER`, `KEPT_FILLED`, or an `OSError`'s text), or
    None when it was removed or already gone.

    The lock is released before this runs, so another tool sharing it may take it at
    once. While a sharer's run folder exists (`ToolLayout.lock_sharers`) the lock and
    its folder are kept, by design and not as an error: unlinking a lock another run
    holds would let a third run lock a new file beside it.
    """
    folder = album / layout.run_folder_name
    # A sharing layout's lock lives in another folder, which is never touched here, so
    # its run folder is removed once it is empty.
    expected = [] if layout.shares_lock else [layout.lock_name]
    if layout.lock_sharers and _KEEP_SHARED_LOCK:
        return None
    if any(os.path.lexists(album / sharer) for sharer in layout.lock_sharers):
        return None
    try:
        first = os.lstat(folder)
    except FileNotFoundError:
        return None
    except OSError as error:
        return str(error)
    try:
        if not same_folder(first, decided):
            return KEPT_ANOTHER
        if os.listdir(folder) != expected:
            return KEPT_FILLED
        state = _reads_as_decided(folder, decided)
        if state is not True:
            return _kept_unless_gone(state)
        if not layout.shares_lock:
            os.unlink(folder / layout.lock_name)
            state = _reads_as_decided(folder, decided)
            if state is not True:
                return _kept_unless_gone(state)
        os.rmdir(folder)
    except OSError as error:
        return str(error)
    return None


def _reads_as_decided(folder: Path, decided: StatLike) -> bool | None:
    """Return whether *folder* still matches *decided*, or None when it is already gone."""
    try:
        return same_folder(os.lstat(folder), decided)
    except FileNotFoundError:
        return None


def _kept_unless_gone(state: bool | None) -> str | None:
    """Return None when the folder vanished, else `KEPT_ANOTHER`."""
    return None if state is None else KEPT_ANOTHER


def finish_leftover(
    album: Path, layout: ToolLayout, delete: Delete | None = None
) -> str | None:
    """Delete a ``.accepting`` folder left by an earlier interrupted accept in *album*.

    Returns the `OSError`'s text on failure, or None when gone or absent. Raises
    `UnsafeAcceptingError` if the leftover path is a link, junction, or non-folder.
    """
    delete = chosen_delete() if delete is None else delete
    leftover = album / _accepting_name(layout)
    refuse_unsafe_accepting(leftover)
    if not os.path.lexists(leftover):
        return None
    try:
        delete(leftover)
    except OSError as error:
        return str(error)
    return None


# --- Generic library accept walker ---------------------------------------------------

#: Raised errors mapped to plain refusal reasons, subclasses before base classes.
_RAISED_REASONS: Final[tuple[tuple[type[Exception], str], ...]] = (
    (LockHeldError, "album locked"),
    (RunFolderLinkError, "linked run folder"),
    (UnsafeAcceptingError, "unsafe leftover"),
    (OSError, "unreadable"),
)


def refusal_reason(error: Exception) -> str:
    """Return the plain refusal reason for *error* when it stopped accepting an album."""
    return next(
        (words for kind, words in _RAISED_REASONS if isinstance(error, kind)),
        _OTHER_REASON,
    )


@dataclass(frozen=True)
class AlbumAcceptOutcome:
    """What accepting one album produced, as the library walker counts it."""

    found: bool
    refusals: frozenset[str] = frozenset()
    errors: int = 0
    at_risk: int = 0
    section: str | None = None

    @property
    def refused(self) -> bool:
        """Whether the album was refused before changing anything."""
        return bool(self.refusals)


#: Per-album callback invoked by `accept_library`.
AcceptOne = Callable[[Path], AlbumAcceptOutcome]


@dataclass
class AcceptTally:
    """Per-library accept counts accumulated across albums."""

    apply: bool
    albums: int = 0
    cleared: int = 0
    at_risk: int = 0
    no_run: int = 0
    skipped: int = 0
    errors: int = 0
    refused: Counter[str] = field(default_factory=Counter)
    refused_albums: int = 0

    def add_outcome(self, outcome: AlbumAcceptOutcome) -> None:
        """Count one album's accept outcome."""
        self.albums += 1
        if not outcome.found:
            self.no_run += 1
        elif outcome.refused:
            self.add_refusal(set(outcome.refusals), counted=False)
        else:
            self.errors += bool(outcome.errors)
            self.cleared += not outcome.errors
            self.at_risk += bool(outcome.at_risk)

    def add_refusal(self, reasons: set[str], *, counted: bool = True) -> None:
        """Count one refused album, once under each distinct reason in *reasons*."""
        self.albums += counted
        self.refused_albums += 1
        self.refused.update(reasons)

    @property
    def failed(self) -> bool:
        """Whether any album was refused or failed during accept."""
        return bool(self.refused_albums or self.errors)


def format_summary(tally: AcceptTally, *, hint: str | None = None) -> str:
    """Format *tally*'s closing summary lines, with optional *hint* on dry-run passes."""
    lines = [
        ak_summary.counts_line(
            ("albums", tally.albums),
            (_CLEARED if tally.apply else _WOULD_CLEAR, tally.cleared),
            ("refused", tally.refused_albums),
            ("holding at-risk tracks", tally.at_risk),
            ("no run", tally.no_run),
            ("skipped", tally.skipped),
            ("errors", tally.errors),
        )
    ]
    if tally.refused:
        reasons = ak_summary.counts_line(*sorted(tally.refused.items()))
        lines.append(f"refused by reason: {reasons}")
    if not tally.apply and hint:
        lines.append(hint)
    return ak_summary.report_text(lines)


def _album_label(album: Path, library: Path) -> str:
    """Return *album* relative to *library* when contained, else its POSIX path."""
    if album.is_relative_to(library):
        return album.relative_to(library).as_posix()
    return album.as_posix()


def _is_linked_album(album: Path, library: Path) -> bool:
    """Return True when *album* is reached through a link/junction or escapes *library*.

    Uses `os.path.realpath` rather than `Path.resolve` because Python 3.12's `resolve`
    raises `RuntimeError` on a symlink loop whereas `realpath` stops at the loop.
    """
    root = Path(os.path.realpath(library))
    if album.is_relative_to(library):
        current = library
        parts = album.relative_to(library).parts
    elif album.is_relative_to(root):
        current = root
        parts = album.relative_to(root).parts
    else:
        return True
    for part in parts:
        current = current / part
        if is_link_or_junction(current):
            return True
    real_album = Path(os.path.realpath(album))
    return not real_album.is_relative_to(root) or is_link_or_junction(real_album)


def accept_library(
    library: Path,
    albums: Sequence[Path],
    accept_one: AcceptOne,
    *,
    apply: bool,
    emit: Callable[[str], None] | None = None,
    notice: Callable[[str], None] | None = None,
) -> AcceptTally:
    """Walk *albums* under *library*, skip linked ones, invoke *accept_one*, and tally.

    An album reached through a symbolic link or junction (or resolving outside
    *library*) is skipped and reported through *notice* if provided. Any `AlbumKitError`
    or `OSError` raised while checking links or invoking *accept_one* is recorded as
    that album's refusal so the walk continues through the remaining albums.
    """
    tally = AcceptTally(apply=apply)
    for album in albums:
        try:
            linked = _is_linked_album(album, library)
            outcome = None if linked else accept_one(album)
        except (AlbumKitError, OSError) as error:
            reason = refusal_reason(error)
            tally.add_refusal({reason})
            if emit is not None:
                label = _album_label(album, library)
                text = ak_summary.report_text([label, f"refused: {reason}: {error}"])
                emit(f"{text}\n")
            continue
        if outcome is None:
            tally.albums += 1
            tally.skipped += 1
            if notice is not None:
                label = spell_unsafe(_album_label(album, library))
                notice(
                    f"skipped album {label}: reached through a link or outside "
                    "the library; not run"
                )
            continue
        tally.add_outcome(outcome)
        if outcome.found and outcome.section and emit is not None:
            emit(outcome.section)
    return tally
