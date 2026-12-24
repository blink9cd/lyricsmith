"""The ``--changed-list`` codec, atomic save helpers, and sweep union.

A downstream tool that makes a music player reread tags reads the list file: UTF-8, one
absolute path per line, each line ended by a linefeed, so a file a writer stopped in the
middle of is told apart from a whole one.

`format_changed_list` writes only lines that contract accepts and hands back refused paths
with reasons. `parse_changed_list` is the strict read-back a sweep uses on each child's
list. `save_changed_list` and `write_changed_list` replace the list atomically with Ctrl-C
held. `ChangedUnion` and `changed_union` maintain the running union across a sweep's
children, parameterized by `ToolLayout` for scratch-folder naming and fallback track
discovery. Nothing here prints.
"""

from __future__ import annotations

import errno
import os
import tempfile
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

import ak_album
import ak_delete
import ak_files
from ak_errors import AlbumKitError
from ak_layout import ToolLayout
from ak_run_folders import is_link_or_junction
from ak_summary import spell_unsafe

#: The option naming the list of saved tracks, as album tools and sweeps take it.
CHANGED_FLAG = "--changed-list"

#: Why a path is left out of the list, one per rule of the reader's contract.
REASON_LINEFEED = "holds a linefeed, which would split it into two lines"
REASON_CR = "ends in a carriage return, which reads as a CRLF line ending"
REASON_NUL = "holds a NUL"
REASON_NOT_UTF8 = "is not UTF-8"
REASON_RELATIVE = "is not an absolute path"

_LINEFEED, _LINEFEED_BYTE = "\n", b"\n"
_CR, _NUL, _NUL_BYTE, _ENCODING = "\r", "\x00", b"\x00", "utf-8"

#: The largest existing list read: a bound on what a swapped-in file can hold in memory.
MAX_CHANGED_LIST_BYTES = 64 * 1024 * 1024
_CHILD_SUFFIX = ".list"
_NO_LIST = "the album tool left no readable list of what it changed"
_NOT_STARTED = "the album tool could not start"


@dataclass(frozen=True)
class LeftOut:
    """A path the list cannot hold, as it was given, and why."""

    path: str
    reason: str


def refusal(path: str) -> str | None:
    """Why the reader could not read *path* back from a list line, or None when it can."""
    if _LINEFEED in path:
        return REASON_LINEFEED
    if _NUL in path:
        return REASON_NUL
    if path.endswith(_CR):
        return REASON_CR
    try:
        path.encode(_ENCODING)
    except UnicodeEncodeError:
        return REASON_NOT_UTF8
    if not Path(path).is_absolute():
        return REASON_RELATIVE
    return None


def format_changed_list(paths: Iterable[str]) -> tuple[bytes, tuple[LeftOut, ...]]:
    """The list file's bytes for *paths*, and each path left out of it, with why.

    Each path is normalized lexically, as the reader normalizes what it reads, so
    every written line reads back as itself; it is written once, where first named.
    A path left out is named once too. No paths make an empty file.
    """
    lines: dict[str, None] = {}
    left: dict[str, LeftOut] = {}
    for path in paths:
        normal = os.path.normpath(path)
        reason = refusal(normal)
        if reason is None:
            lines[normal] = None
        else:
            left.setdefault(path, LeftOut(path, reason))
    data = "".join(f"{line}{_LINEFEED}" for line in lines).encode(_ENCODING)
    return data, tuple(left.values())


def _strict_line(raw: bytes) -> str | None:
    """One terminated line's path, normalized; '' for a blank line, None when refused."""
    if _NUL_BYTE in raw:
        return None
    try:
        text = raw.decode(_ENCODING)
    except UnicodeDecodeError:
        return None
    if not text.strip():
        return ""
    if text.endswith(_CR) or not Path(text).is_absolute():
        return None
    return os.path.normpath(text)


# fuzz-target
def parse_changed_list(data: bytes) -> tuple[str, ...] | None:
    """Every path in a list file's bytes, in order; None when any line is refused.

    The reader's rules, held strictly: each line ended by a linefeed, UTF-8, no NUL,
    no carriage return ending it, absolute; blank lines skipped. A list with one line
    the contract refuses, a last line with no linefeed among them, is no list at all.
    Never raises.
    """
    *terminated, tail = data.split(_LINEFEED_BYTE)
    if tail:
        return None
    paths: list[str] = []
    for raw in terminated:
        path = _strict_line(raw)
        if path is None:
            return None
        if path:
            paths.append(path)
    return tuple(paths)


def left_out_notice(left: LeftOut, *, flag: str = CHANGED_FLAG) -> str:
    """The stderr line naming a path left out of *flag*'s list, escaped as Python shows it."""
    return f"{flag}: left out {left.path!r}: {left.reason}"


def said_once(notice: Callable[[str], None]) -> Callable[[str], None]:
    """*notice*, passing each distinct line on once: a retried write says nothing twice."""
    said: set[str] = set()

    def _once(line: str) -> None:
        if line not in said:
            said.add(line)
            notice(line)

    return _once


def save_changed_list(
    target: Path | None,
    paths: Iterable[str],
    notice: Callable[[str], None],
    *,
    flag: str = CHANGED_FLAG,
) -> str | None:
    """Write the list of *paths* to *target*; why it could not be written, or None.

    Nothing is written when *target* is None. Each path left out is said once through
    *notice*, and every line names the list by *flag*. The file is replaced atomically
    with Ctrl-C held from choosing the lines until the replace has landed or failed.
    """
    if target is None:
        return None
    failure = None
    with ak_album.deferred_interrupt():
        data, left = format_changed_list(paths)
        for item in left:
            notice(left_out_notice(item, flag=flag))
        try:
            ak_files.replace_atomically(target, data)
        except OSError as error:
            failure = spell_unsafe(f"could not write {flag} {target}: {error}")
    return failure


def write_changed_list(
    path: Path | None,
    listed: Callable[[], Sequence[str]],
    notice: Callable[[str], None],
    *,
    flag: str = CHANGED_FLAG,
) -> tuple[str | None, bool]:
    """Write *flag*'s list to *path*: why it failed, and whether Ctrl-C came.

    A Ctrl-C landing while the list is chosen or written retries once so the list
    stands and its failure is still known, each notice still said once.
    """
    once = said_once(notice)
    try:
        return save_changed_list(path, listed(), once, flag=flag), False
    except KeyboardInterrupt:
        return save_changed_list(path, listed(), once, flag=flag), True


def joined(*written: tuple[str | None, bool]) -> tuple[str | None, bool]:
    """Several `write_changed_list` answers as one: every failure, and any Ctrl-C."""
    failures = [failure for failure, _late in written if failure is not None]
    return "; ".join(failures) or None, any(late for _failure, late in written)


# --- Sweep union ---------------------------------------------------------------------


def made_something() -> bool:
    """`ChangedUnion.absorb`'s default: the child is not known to have made nothing."""
    return False


@dataclass(frozen=True)
class ListKind:
    """Which list a union keeps: its option, and what an album with no list adds.

    *every_mp3* lists an album's every track when its child left no readable list;
    False adds none. *advice* closes the notice of an existing list the contract
    refuses, saying what to do with it.
    """

    flag: str
    every_mp3: bool
    advice: str


#: The default list kind for changed tracks across a sweep.
CHANGED = ListKind(
    CHANGED_FLAG,
    every_mp3=True,
    advice="refresh what it names, then remove it or name another file",
)


class ChangedListError(Exception):
    """The list could not be set up, so no album is visited."""


class ScratchFolderError(ChangedListError):
    """The private folder the children's lists go in could not be made."""


class ExistingListError(ChangedListError):
    """The list file a resumed sweep would add to could not be read; it is left as it was."""


@dataclass(frozen=True)
class _Pending:
    """A child's list not yet absorbed: its file, and the album's name in a notice."""

    path: Path
    name: str


@dataclass
class ChangedUnion:
    """The union of the albums' lists so far, and where it is written.

    *folder* holds each child's own list; *notice* takes each stderr line; *layout*
    governs fallback track discovery; *kind* is which list it keeps.
    """

    target: Path
    folder: Path
    notice: Callable[[str], None]
    layout: ToolLayout
    kind: ListKind = CHANGED
    #: Every path listed so far, in visit order, each once.
    paths: dict[str, None] = field(default_factory=dict)
    #: Why the last write failed, or None when it landed.
    error: str | None = None
    _pending: dict[Path, _Pending] = field(default_factory=dict)
    #: How many child lists were handed out, which numbers the next one.
    _handed: int = 0

    def child_list(self, album: Path, name: str) -> Path:
        """A fresh list file for *album*'s child, named *name* in notices; now pending."""
        if is_link_or_junction(self.folder):
            msg = "scratch folder is a link or junction"
            raise OSError(errno.ELOOP, msg, str(self.folder))
        self.folder.mkdir(parents=True, exist_ok=True)
        self._handed += 1
        path = self.folder / f"{self._handed}{_CHILD_SUFFIX}"
        self._pending[album] = _Pending(path, name)
        return path

    def absorb(
        self,
        album: Path,
        *,
        started: bool = True,
        made_nothing: Callable[[], bool] = made_something,
    ) -> None:
        """Merge *album*'s child's list, or its every track, then rewrite the union.

        *started* is False for a child whose album tool could not start. *made_nothing*
        is asked only when a non-fallback list is unread: True when the child exited 0
        having made no run, so nothing is said. Held against Ctrl-C until the write lands.
        """
        pending = self._pending.get(album)
        if pending is None:
            return
        with ak_album.deferred_interrupt():
            listed = self._read_child(
                album, pending, started=started, made_nothing=made_nothing
            )
            self._add(listed)
            self.write()
            del self._pending[album]
            self._remove_child(pending)

    def _remove_child(self, pending: _Pending) -> None:
        """Remove an absorbed child's list; one that will not go is said, not raised."""
        try:
            pending.path.unlink(missing_ok=True)
        except OSError as error:
            msg = f"{pending.name}: could not remove the album tool's list {pending.path}: {error}"
            self.notice(spell_unsafe(msg))

    def write(self) -> None:
        """Replace the list file with the union so far; keep why, when it fails."""
        data, _left = format_changed_list(self.paths)
        try:
            ak_files.replace_atomically(self.target, data)
        except OSError as error:
            msg = f"could not write {self.kind.flag} {self.target}: {error}"
            self.error = spell_unsafe(msg)
        else:
            self.error = None

    def close(self) -> None:
        """Absorb every list still pending, write the union, remove the folder."""
        try:
            for album in list(self._pending):
                self.absorb(album)
            with ak_album.deferred_interrupt():
                self.write()
        finally:
            try:
                ak_delete.chosen_delete()(self.folder)
            except FileNotFoundError:
                pass
            except OSError as error:
                msg = f"could not remove scratch folder {self.folder}: {error}"
                self.notice(spell_unsafe(msg))

    def _discover_tracks(self, album: Path) -> ak_album.Discovery:
        """Discover tracks in *album* under `self.layout`."""
        return ak_album.discover_tracks(album, self.layout)

    def _read_child_list(self, path: Path) -> tuple[str, ...] | None:
        """Read and parse one child list without following links or exceeding the cap."""
        try:
            raw = ak_files.read_regular(path, MAX_CHANGED_LIST_BYTES + 1, follow=False)
        except OSError:
            return None
        return None if len(raw) > MAX_CHANGED_LIST_BYTES else parse_changed_list(raw)

    def _read_child(
        self,
        album: Path,
        pending: _Pending,
        *,
        started: bool,
        made_nothing: Callable[[], bool],
    ) -> Iterable[str]:
        """The paths *album*'s child listed, or the album's every track when unknown."""
        listed = self._read_child_list(pending.path)
        if listed is not None:
            return listed
        why = _NO_LIST if started else _NOT_STARTED
        safe_name = spell_unsafe(pending.name)
        if not self.kind.every_mp3:
            if not (started and made_nothing()):
                self.notice(self._none_added(safe_name, started=started))
            return ()
        try:
            if is_link_or_junction(album):
                raise AlbumKitError(f"{album} is a symbolic link or junction")
            found = self._discover_tracks(ak_album.resolve_album(album))
        except (AlbumKitError, OSError) as error:
            msg = f"{safe_name}: {why}, and the album's tracks could not be listed: {error}"
            self.notice(spell_unsafe(msg))
            return ()
        self.notice(
            f"{safe_name}: every track of the album is listed in {self.kind.flag}, as {why}"
        )
        return (str(track) for track in found.tracks)

    def _none_added(self, name: str, *, started: bool) -> str:
        """The notice for album *name*, its child's list unread, adding no track."""
        flag = self.kind.flag
        why = (
            f"the album tool left no readable {flag} list" if started else _NOT_STARTED
        )
        return spell_unsafe(
            f"{name}: {why}, so none of the album's tracks is added to {flag}"
        )

    def _add(self, paths: Iterable[str]) -> None:
        """Add each path the list can hold, normalized; say each it cannot."""
        for path in paths:
            normal = os.path.normpath(path)
            reason = refusal(normal)
            if reason is None:
                self.paths.setdefault(normal, None)
            else:
                left = LeftOut(path, reason)
                self.notice(left_out_notice(left, flag=self.kind.flag))


def existing_paths(target: Path, kind: ListKind = CHANGED) -> tuple[str, ...]:
    """The paths the list file *target* already holds; none when there is no file.

    Raises `ExistingListError` for a file that cannot be read, is not a regular file,
    exceeds `MAX_CHANGED_LIST_BYTES`, or fails the list file contract.
    """
    flag = kind.flag
    try:
        data = ak_files.read_regular(target, MAX_CHANGED_LIST_BYTES + 1, follow=False)
    except (FileNotFoundError, NotADirectoryError):
        return ()
    except OSError as error:
        raise ExistingListError(f"could not read {flag} {target}: {error}") from error
    if len(data) > MAX_CHANGED_LIST_BYTES:
        raise ExistingListError(
            f"{flag} {target} is more than {MAX_CHANGED_LIST_BYTES} bytes, "
            "so it is left as it was"
        )
    paths = parse_changed_list(data)
    if paths is None:
        raise ExistingListError(
            f"{flag} {target} is not a readable list, so it is left as it "
            f"was: {kind.advice}"
        )
    return paths


_U = TypeVar("_U", bound="ChangedUnion")


@contextmanager
def open_changed_union(
    target: Path | None,
    notice: Callable[[str], None],
    *,
    layout: ToolLayout,
    union_cls: type[_U],
    restart: bool = False,
    kind: ListKind = CHANGED,
) -> Iterator[_U | None]:
    """Open a *union_cls* writing to *target* for the block, closed however it ends.

    Starts from `existing_paths` unless *restart* is True, and writes at once so a
    sweep stopped before its first album still leaves a list.
    """
    if target is None:
        yield None
        return
    earlier = () if restart else existing_paths(target, kind)
    try:
        folder = Path(tempfile.mkdtemp(prefix=f"{layout.tool_name}-sweep-changed-"))
    except OSError as error:
        raise ScratchFolderError(
            f"could not make the {kind.flag} scratch folder: {error}"
        ) from error
    union = union_cls(target, folder, notice, layout, kind)
    union.paths.update(dict.fromkeys(earlier))
    try:
        with ak_album.deferred_interrupt():
            union.write()
        yield union
    finally:
        union.close()


@contextmanager
def changed_union(
    target: Path | None,
    notice: Callable[[str], None],
    *,
    layout: ToolLayout,
    restart: bool = False,
    kind: ListKind = CHANGED,
) -> Iterator[ChangedUnion | None]:
    """A union writing to *target* for the block, closed however it ends; None for None."""
    with open_changed_union(
        target,
        notice,
        layout=layout,
        union_cls=ChangedUnion,
        restart=restart,
        kind=kind,
    ) as union:
        yield union


def list_errors(*unions: ChangedUnion | None) -> list[str]:
    """Why each of *unions* asked for failed its last write, in their order."""
    return [u.error for u in unions if u is not None and u.error is not None]
