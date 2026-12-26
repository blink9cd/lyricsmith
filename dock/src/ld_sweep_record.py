"""Parse ``sweep`` stdout into summary lines and schema-1 ``dock-record:`` payloads.

Pure parser module used by ``ld_global.run_sweep`` so ``sweep``, ``sweep-survey``, and
``sweep-silence`` produce per-album or per-artifact rows for the Dock app.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Final

_PROJECT_DIR = Path(__file__).resolve().parents[2]
_READER_DIR = str(_PROJECT_DIR / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(entry for entry in sys.path if entry != _READER_DIR)]

import lyricsmith_project  # noqa: E402 - import follows the sys.path bootstrap above

lyricsmith_project.add_shared_libraries()

_SWEEP_SRC_DIR = str(_PROJECT_DIR / "sweep" / "src")
sys.path[:] = [
    _SWEEP_SRC_DIR,
    *(entry for entry in sys.path if entry != _SWEEP_SRC_DIR),
]

import atomic_write  # noqa: E402 - shared library
import ld_record  # noqa: E402 - sibling module
from sweep_ledger import Outcome  # noqa: E402 - sweep/src inserted above

_LEFT_RE: Final = re.compile(r"; albums left: (\d+)$")
_TO_VISIT_RE: Final = re.compile(r"^albums a run would visit: (\d+)$")
_SILENCE_COUNT_RE: Final = re.compile(
    r"^(albums measured|tracks measured|silent|not measured|albums skipped): (\d+)$"
)
_GAP_RE: Final = re.compile(r"\s{2,}")
_EXIT_RE: Final = re.compile(r"^(?:-|-?\d+)$")
_SWEEP_OUTCOMES: Final = frozenset(member.value for member in Outcome)
_RUN_ROW_MIN_COLS: Final = 14
_ROW_TAIL_COLS: Final = 13


def _library_root(library: Path | None) -> Path:
    """Resolve the library root for building relative-album ``reveal`` targets."""
    if library is not None:
        return library
    home = os.environ.get("HOME")
    base = Path(home) if home else Path.home()
    return base / "Music" / "Albums"


def _safe_album_reveal(lib_root: Path, album_name: str) -> ld_record.ActionDict | None:
    """Build a ``reveal`` action when *album_name* stays inside *lib_root* without links."""
    if not album_name or "\x00" in album_name or "\x00" in str(lib_root):
        return None
    posix = PurePosixPath(album_name)
    win = PureWindowsPath(album_name)
    if (
        album_name.startswith(("/", "\\"))
        or posix.is_absolute()
        or win.is_absolute()
        or ".." in posix.parts
        or ".." in win.parts
    ):
        return None
    candidate = lib_root / album_name
    try:
        info = candidate.lstat()
    except OSError:
        info = None
    if info is not None and atomic_write.is_link_like(
        info.st_mode, getattr(info, "st_file_attributes", 0)
    ):
        return None
    try:
        resolved = candidate.resolve()
        base = lib_root.resolve()
    except (OSError, RuntimeError):  # pragma: no cover - symlink loop / OS error
        return None
    if not resolved.is_relative_to(base):
        return None
    return ld_record.reveal("Reveal", str(candidate))


def _left_count(lines: Sequence[str]) -> int:
    """Return the last ``; albums left: N`` count found in *lines*, or ``0``."""
    left = 0
    for line in lines:
        match = _LEFT_RE.search(line)
        if match:
            left = int(match.group(1))
    return left


def _split_run_row(line: str) -> tuple[str, str, str, list[str]] | None:
    """Parse one ``sweep --mode run`` table row into ``(album, exit, outcome, counts)``."""
    stripped = line.rstrip()
    cols = _GAP_RE.split(stripped)
    if len(cols) >= _RUN_ROW_MIN_COLS:
        album_name = "  ".join(cols[:-_ROW_TAIL_COLS])
        exit_str, outcome, *counts = cols[-(_ROW_TAIL_COLS - 1) :]
    else:
        parts = stripped.split()
        if len(parts) < _RUN_ROW_MIN_COLS:
            return None
        album_name = " ".join(parts[:-_ROW_TAIL_COLS])
        exit_str, outcome, *counts = parts[-(_ROW_TAIL_COLS - 1) :]
    if outcome not in _SWEEP_OUTCOMES or _EXIT_RE.match(exit_str) is None:
        return None
    return album_name, exit_str, outcome, counts


def _parse_survey(
    lines: Sequence[str], lib_root: Path, *, code: int
) -> tuple[str, str]:
    """Build summary and ``dock-record:`` for ``sweep --mode survey``."""
    to_visit = 0
    album_count = 0
    items: list[ld_record.ItemDict] = []
    for line in lines:
        visit_match = _TO_VISIT_RE.match(line)
        if visit_match:
            to_visit = int(visit_match.group(1))
            continue
        parts = line.split()
        if (
            len(parts) >= 5
            and parts[0] not in ("album", "total")
            and all(part.isdigit() for part in parts[-4:])
        ):
            album_name = " ".join(parts[:-4])
            synced, untimed, none, unreadable = parts[-4:]
            album_count += 1
            status: ld_record.Status = "warn" if int(unreadable) or int(none) else "ok"
            items.append(
                ld_record.make_item(
                    album_name,
                    status,
                    badge="visit" if int(untimed) or int(none) else "done",
                    detail=(
                        f"synced {synced}, untimed {untimed}, none {none}, "
                        f"unreadable {unreadable}"
                    ),
                    action=_safe_album_reveal(lib_root, album_name),
                )
            )
    if not items and code != 0:
        items.append(
            ld_record.make_item(
                "Survey library", "fail", badge=f"exit {code}", detail=f"exited {code}"
            )
        )
    summary = f"survey: {album_count} albums · {to_visit} to visit"
    return summary, ld_record.format_record("Survey library", summary, items)


def _parse_silence(lines: Sequence[str], left: int, *, code: int) -> tuple[str, str]:
    """Build summary and ``dock-record:`` for ``sweep --mode silence``."""
    counts: dict[str, int] = {}
    items: list[ld_record.ItemDict] = []
    for line in lines:
        found = _SILENCE_COUNT_RE.match(line)
        if found:
            counts[found.group(1)] = int(found.group(2))
        elif line.startswith(("list: ", "page: ")):
            label, target = line.split(": ", 1)
            items.append(
                ld_record.make_item(
                    f"Silence {label}",
                    "info",
                    badge=label,
                    detail=target,
                    action=ld_record.reveal("Reveal", target),
                )
            )
    albums_done = counts.get("albums measured", 0)
    silent_count = counts.get("silent", 0)
    unmeasured = counts.get("not measured", 0)
    summary = (
        f"silence: {albums_done} albums · {silent_count} silent · "
        f"{unmeasured} unmeasured · {left} left"
    )
    if not items:
        if code != 0:
            items.append(
                ld_record.make_item(
                    "Silence scan",
                    "fail",
                    badge=f"exit {code}",
                    detail=f"exited {code}",
                )
            )
        else:
            items.append(ld_record.make_item("Silence scan", "ok", detail=summary))
    return summary, ld_record.format_record("Check silence", summary, items)


def _parse_run(
    lines: Sequence[str], lib_root: Path, left: int, *, code: int
) -> tuple[str, str]:
    """Build summary and ``dock-record:`` for ``sweep --mode run``."""
    done_count = 0
    error_count = 0
    items: list[ld_record.ItemDict] = []
    for line in lines:
        if "  could not run: " in line:
            album_name, detail = line.split("  could not run: ", 1)
            error_count += 1
            items.append(
                ld_record.make_item(
                    album_name,
                    "fail",
                    badge="error",
                    detail=detail,
                    action=_safe_album_reveal(lib_root, album_name),
                )
            )
            continue
        parsed = _split_run_row(line)
        if parsed is None:
            continue
        album_name, exit_str, outcome, counts = parsed
        errs = int(counts[7]) if counts[7].isdigit() else 0
        flagged = int(counts[8]) if counts[8].isdigit() else 0
        if outcome == Outcome.DONE.value and exit_str == "0" and errs == 0:
            done_count += 1
            row_status: ld_record.Status = "warn" if flagged else "ok"
        else:
            error_count += 1 if (exit_str != "0" or errs > 0) else 0
            row_status = "fail" if (exit_str != "0" or errs > 0) else "warn"
        items.append(
            ld_record.make_item(
                album_name,
                row_status,
                badge=outcome,
                detail=f"exit {exit_str}, errors {errs}, flagged {flagged}",
                action=_safe_album_reveal(lib_root, album_name),
            )
        )
    if not items:
        if code != 0:
            items.append(
                ld_record.make_item(
                    "Sweep complete",
                    "fail",
                    badge=f"exit {code}",
                    detail=f"exited {code}",
                )
            )
        else:
            items.append(
                ld_record.make_item(
                    "Sweep complete",
                    "warn" if left else "ok",
                    badge=f"{left} left",
                    detail=f"{done_count} done, {error_count} errors, {left} albums left.",
                )
            )
    summary = f"sweep: {done_count} done · {error_count} errors · {left} left"
    return summary, ld_record.format_record("Sweep library", summary, items)


def sweep_record_and_summary(
    mode: str,
    lines: Sequence[str],
    library: Path | None,
    *,
    code: int = 0,
) -> tuple[str, str]:
    """Parse ``sweep`` stdout for *mode* into ``(summary_line, dock_record_line)``."""
    lib_root = _library_root(library)
    left = _left_count(lines)
    if mode == "survey":
        return _parse_survey(lines, lib_root, code=code)
    if mode == "silence":
        return _parse_silence(lines, left, code=code)
    return _parse_run(lines, lib_root, left, code=code)
