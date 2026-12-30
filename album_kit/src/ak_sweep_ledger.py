"""Generic atomic JSONL ledger I/O and field readers for album-tool sweeps.

Each library gets its own ledger under
``<state_root>/<layout.tool_name>/sweep/ledger-<sha256[:16]>.jsonl`` where the hash is
the SHA-256 of the resolved library path (`ledger_path`).

Reads go through `ak_files.read_regular` with ``follow=False`` and a hard size cap
(`MAX_LEDGER_BYTES`), refusing symlinks, FIFOs, devices, and oversized files immediately.
Appends rewrite the ledger atomically through `ak_state.write_state_file` (mode ``0o600``
inside ``0o700`` folders), preserving existing bytes. `read_jsonl` skips blank lines and
reports malformed or non-UTF-8 lines by 1-based line number.

`field`, `optional`, `member`, and `count` validate decoded JSON objects and raise
`LedgerLineError` on any unexpected shape (including booleans passed where an ``int`` is
expected). Nothing here prints.
"""

from __future__ import annotations

import errno
import hashlib
import math
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final, TypeVar

from ak_files import NotRegularFileError, read_regular
from ak_layout import ToolLayout
from ak_state import state_root, write_state_file

_R = TypeVar("_R")
_T = TypeVar("_T")

#: The largest ledger read: a bound on what a swapped-in file can hold in memory.
MAX_LEDGER_BYTES: int = 256 * 1024 * 1024
#: The subfolder under ``<state_root>/<tool_name>/`` holding sweep ledgers.
_SWEEP_SUBDIR: Final = "sweep"
#: Hex digits of the library path's SHA-256 used in the ledger filename.
_HASH_DIGITS: Final = 16
_ENCODING: Final = "utf-8"


class LedgerTooLargeError(OSError):
    """A ledger past `MAX_LEDGER_BYTES`: refused, as one that cannot be read is."""


class LedgerLineError(ValueError):
    """A ledger line that is not one the tool's parser accepts."""


def ledger_path(library: Path, layout: ToolLayout, environ: Mapping[str, str]) -> Path:
    """Return the ledger file of *library* for *layout* under *environ*'s state directory."""
    digest = hashlib.sha256(os.fsencode(os.path.realpath(library))).hexdigest()
    return (
        state_root(environ)
        / layout.tool_name
        / _SWEEP_SUBDIR
        / f"ledger-{digest[:_HASH_DIGITS]}.jsonl"
    )


def read_unlinked(path: Path, limit: int) -> bytes:
    """Read at most *limit* bytes of the regular file at *path*, never through a link.

    Converts a POSIX ``ELOOP`` caused by a symlink at *path* into `NotRegularFileError`
    naming *path* as a symbolic link, while preserving any other ``ELOOP`` (such as a
    symlink loop in a parent directory).
    """
    try:
        return read_regular(path, limit, follow=False)
    except OSError as error:
        if error.errno == errno.ELOOP and path.is_symlink():
            raise NotRegularFileError(f"{path.name} is a symbolic link") from error
        raise


def ledger_bytes(path: Path) -> bytes:
    """Return the bytes of the ledger at *path*, or ``b""`` when absent.

    A link, FIFO pipe, or device raises `NotRegularFileError` (an `OSError`), and a
    ledger past `MAX_LEDGER_BYTES` raises `LedgerTooLargeError` before reading past the
    cap.
    """
    try:
        data = read_unlinked(path, MAX_LEDGER_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        return b""
    if len(data) > MAX_LEDGER_BYTES:
        raise LedgerTooLargeError(f"{path.name} is more than {MAX_LEDGER_BYTES} bytes")
    return data


def _encode_line(line: str) -> bytes:
    """Encode a single JSONL *line* with trailing LF; reject embedded newlines."""
    if "\n" in line:
        raise ValueError("ledger line must not contain a newline")
    return line.encode(_ENCODING) + b"\n"


def _write_appended(path: Path, existing: bytes, encoded: bytes) -> None:
    """Write *existing* followed by *encoded* to *path*, adding a separating LF if needed."""
    if existing and not existing.endswith(b"\n"):
        existing += b"\n"
    write_state_file(path, existing + encoded)


def append_line(path: Path, line: str) -> None:
    """Append *line* to the ledger at *path*, rewriting the file atomically.

    Missing parent folders are created, and every existing byte is kept as it was.
    Raises `ValueError` if *line* contains a newline.
    """
    encoded = _encode_line(line)
    _write_appended(path, ledger_bytes(path), encoded)


def append_line_unless_last(path: Path, line: str) -> None:
    """Append *line* to the ledger at *path* unless it is already the file's last line.

    Makes a retried append after Ctrl-C idempotent whether or not the first attempt's
    atomic replace had already landed. Raises `ValueError` if *line* contains a newline.
    """
    encoded = _encode_line(line)
    existing = ledger_bytes(path)
    if existing == encoded or existing.endswith(b"\n" + encoded):
        return
    _write_appended(path, existing, encoded)


def _decode(raw: bytes) -> str:
    """Decode *raw* as UTF-8, raising `LedgerLineError` otherwise."""
    try:
        return raw.decode(_ENCODING)
    except UnicodeDecodeError as error:
        raise LedgerLineError("not UTF-8") from error


def read_jsonl(
    path: Path, parse: Callable[[str], _R]
) -> tuple[tuple[_R, ...], tuple[str, ...]]:
    """Read and parse every non-blank line of *path*; a missing file is empty.

    Returns ``(records, problems)`` where each problem is ``"line N: <reason>"`` for
    lines that are not UTF-8 or for which *parse* raises `LedgerLineError`. Raises
    `OSError` if the file itself cannot be read (`ledger_bytes`).
    """
    records: list[_R] = []
    problems: list[str] = []
    for number, raw in enumerate(ledger_bytes(path).split(b"\n"), start=1):
        if not raw.strip():
            continue
        try:
            records.append(parse(_decode(raw)))
        except (LedgerLineError, RecursionError) as error:
            problems.append(f"line {number}: {error}")
    return tuple(records), tuple(problems)


def field(document: Mapping[str, object], name: str, kind: type[_T]) -> _T:
    """Return *document*'s *name*, refused unless it is a *kind*; bool is never int."""
    value = document.get(name)
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise LedgerLineError(f"{name} is not {kind.__name__}")
    if kind is float and isinstance(value, float) and not math.isfinite(value):
        raise LedgerLineError(f"{name} is not a finite float")
    return value


def optional(document: Mapping[str, object], name: str, kind: type[_T]) -> _T | None:
    """Return *document*'s *name* when not null, refused unless it is a *kind*."""
    return None if document.get(name) is None else field(document, name, kind)


def member(value: str, enum: Callable[[str], _T]) -> _T:
    """Convert *value* through *enum*, raising `LedgerLineError` on `ValueError`."""
    try:
        return enum(value)
    except ValueError as error:
        raise LedgerLineError(f"unknown value {value!r}") from error


def count(document: Mapping[str, object], name: str) -> int:
    """Return *document*'s *name*, refused unless it is a whole number of 0 or more."""
    value = field(document, name, int)
    if value < 0:
        raise LedgerLineError(f"{name} is below 0")
    return value
