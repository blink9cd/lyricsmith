"""Parse ``sweep`` stdout into summary lines and schema-1 ``dock-record:`` payloads.

Pure parser module used by ``ld_global.run_sweep`` so ``sweep``, ``sweep-survey``,
``sweep-silence``, and ``sweep-accept`` produce per-album or per-artifact rows for the
Dock app.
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
import ld_child  # noqa: E402 - sibling module
import ld_record  # noqa: E402 - sibling module
import library_walk  # noqa: E402 - shared library
from sweep_ledger import Outcome, state_root  # noqa: E402 - sweep/src inserted above

_LEFT_RE: Final = re.compile(r"; albums left: (\d+)$")
_TO_VISIT_RE: Final = re.compile(r"^albums a run would visit: (\d+)$")
_SURVEY_TOTAL_RE: Final = re.compile(r"^total \(\d+ albums?\)$")
_SILENCE_COUNT_RE: Final = re.compile(
    r"^(albums measured|tracks measured|silent|not measured|albums skipped): (\d+)$"
)
_ACCEPT_SUMMARY_RE: Final = re.compile(
    r"^albums (\d+) · (?:cleared|would clear) (\d+) · refused (\d+) · "
    r"holding at-risk tracks (\d+) · no run (\d+) · skipped (\d+) · errors (\d+)$"
)
_ESCAPED_SEQ_RE: Final = re.compile(
    r"\\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8})"
)
_GAP_RE: Final = re.compile(r"\s{2,}")
_EXIT_RE: Final = re.compile(r"^(?:-|-?\d+)$")
_SWEEP_OUTCOMES: Final = frozenset(member.value for member in Outcome)
_SWEEP_OUTCOME_WORDS: Final[tuple[tuple[str, list[str]], ...]] = tuple(
    (value, value.split())
    for value in sorted(_SWEEP_OUTCOMES, key=lambda s: (-len(s.split()), s))
)
_RUN_ROW_MIN_COLS: Final = 14
_ROW_TAIL_COLS: Final = 13
_COUNT_COLS: Final = _ROW_TAIL_COLS - 3


def _library_root(library: Path | None) -> Path:
    """Resolve the library root for building relative-album ``reveal`` targets."""
    if library is not None:
        return library
    home = os.environ.get("HOME")
    base = Path(home) if home else Path.home()
    rel = library_walk.DEFAULT_LIBRARY.removeprefix("~/")
    return base / Path(rel)


def _has_link_component(root: Path, parts: tuple[str, ...]) -> bool:
    """Return True when any path prefix under *root* through *parts* is link-like."""
    current = root
    for part in parts:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            return False
        except OSError:
            return True
        if atomic_write.is_link_like(
            info.st_mode, getattr(info, "st_file_attributes", 0)
        ):
            return True
    return False


def _safe_album_reveal(lib_root: Path, album_name: str) -> ld_record.ActionDict | None:
    """Build a ``reveal`` action when *album_name* stays inside *lib_root* without links."""
    if (
        not album_name
        or "\x00" in album_name
        or "\x00" in str(lib_root)
        or _ESCAPED_SEQ_RE.search(album_name)
    ):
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
    if _has_link_component(lib_root, posix.parts):
        return None
    candidate = lib_root / album_name
    try:
        resolved = candidate.resolve()
        base = lib_root.resolve()
    except (OSError, RuntimeError):  # pragma: no cover - symlink loop / OS error
        return None
    if not resolved.is_relative_to(base):
        return None
    return ld_record.reveal("Reveal", str(candidate))


def _safe_rescan_reveal(lib_root: Path, target: str) -> ld_record.ActionDict | None:
    """Build a ``reveal`` action for a ``due:`` path when unescaped and inside *lib_root*."""
    if (
        not target
        or "\x00" in target
        or "\x00" in str(lib_root)
        or _ESCAPED_SEQ_RE.search(target)
    ):
        return None
    if ".." in PurePosixPath(target).parts or ".." in PureWindowsPath(target).parts:
        return None
    candidate = Path(target)
    try:
        resolved = candidate.resolve()
        base = lib_root.resolve()
    except (OSError, RuntimeError):  # pragma: no cover - symlink loop / OS error
        return None
    if not resolved.is_relative_to(base):
        return None
    if candidate.is_relative_to(lib_root):
        walk_root, rel_parts = lib_root, candidate.relative_to(lib_root).parts
    elif candidate.is_relative_to(base):
        walk_root, rel_parts = base, candidate.relative_to(base).parts
    else:
        return None
    if _has_link_component(walk_root, rel_parts):
        return None
    return ld_record.reveal("Reveal", target)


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
        head_end = len(parts) - _COUNT_COLS
        counts = parts[head_end:]
        matched_outcome: str | None = None
        outcome_len = 0
        for value, words in _SWEEP_OUTCOME_WORDS:
            width = len(words)
            if head_end - width >= 3 and parts[head_end - width : head_end] == words:
                matched_outcome = value
                outcome_len = width
                break
        if matched_outcome is None:
            return None
        exit_idx = head_end - outcome_len - 1
        exit_str = parts[exit_idx]
        outcome = matched_outcome
        album_name = " ".join(parts[: exit_idx - 1])
    if outcome not in _SWEEP_OUTCOMES or _EXIT_RE.match(exit_str) is None:
        return None
    return album_name, exit_str, outcome, counts


_OS_ROOT_SYMLINKS: Final = frozenset({"/tmp", "/var", "/etc"})


def _safe_silence_reveal(target: str) -> ld_record.ActionDict | None:
    """Build a ``reveal`` action for a silence artifact path when unescaped and not a link."""
    if not target or "\x00" in target or _ESCAPED_SEQ_RE.search(target):
        return None
    posix = PurePosixPath(target)
    win = PureWindowsPath(target)
    if ".." in posix.parts or ".." in win.parts:
        return None
    candidate = Path(target)
    base = state_root(os.environ)
    stop_at = base if candidate.is_relative_to(base) else None
    for node in (candidate, *candidate.parents):
        if stop_at is not None and node == stop_at:
            break
        if node.parent == node or node.as_posix() in _OS_ROOT_SYMLINKS:
            continue
        try:
            info = node.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return None
        if atomic_write.is_link_like(
            info.st_mode, getattr(info, "st_file_attributes", 0)
        ):
            return None
    return ld_record.reveal("Reveal", target)


def _truncated_item() -> ld_record.ItemDict:
    """Return a warning item noting that captured child output was truncated."""
    return ld_record.make_item(
        "Output truncated",
        "warn",
        badge="truncated",
        detail="Captured output exceeded line limit; middle lines were omitted.",
    )


def _parse_survey(
    lines: Sequence[str], lib_root: Path, *, code: int
) -> tuple[str, str]:
    """Build summary and ``dock-record:`` for ``sweep --mode survey``."""
    to_visit = 0
    album_count = 0
    truncated = False
    in_table = True
    items: list[ld_record.ItemDict] = []
    for line in lines:
        if line == ld_child.TRUNCATION_MARKER:
            truncated = True
            continue
        visit_match = _TO_VISIT_RE.match(line)
        if visit_match:
            to_visit = int(visit_match.group(1))
            in_table = False
            continue
        stripped = line.rstrip()
        if not stripped:
            if album_count > 0:
                in_table = False
            continue
        if not in_table:
            continue
        cols = _GAP_RE.split(stripped)
        if len(cols) >= 5 and cols[0] == "album":
            continue
        if len(cols) >= 5 and _SURVEY_TOTAL_RE.match(cols[0]):
            in_table = False
            continue
        if len(cols) >= 5 and all(part.isdigit() for part in cols[-4:]):
            album_name = "  ".join(cols[:-4])
            synced, untimed, none, unreadable = cols[-4:]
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
    if truncated:
        items.append(_truncated_item())
    if not items and code != 0:
        items.append(
            ld_record.make_item(
                "Survey library", "fail", badge=f"exit {code}", detail=f"exited {code}"
            )
        )
    trunc_part = " · truncated" if truncated else ""
    summary = f"survey: {album_count} albums · {to_visit} to visit{trunc_part}"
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
                    action=_safe_silence_reveal(target),
                )
            )
    albums_done = counts.get("albums measured", 0)
    silent_count = counts.get("silent", 0)
    unmeasured = counts.get("not measured", 0)
    skipped = counts.get("albums skipped", 0)
    summary = (
        f"silence: {albums_done} albums · {silent_count} silent · "
        f"{unmeasured} unmeasured · {skipped} skipped · {left} left"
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
    offline_count = 0
    error_count = 0
    truncated = False
    items: list[ld_record.ItemDict] = []
    for line in lines:
        if line == ld_child.TRUNCATION_MARKER:
            truncated = True
            continue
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
        elif outcome == Outcome.OFFLINE.value and exit_str == "0" and errs == 0:
            offline_count += 1
            row_status = "warn"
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
    if truncated:
        items.append(_truncated_item())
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
    offline_part = f" · {offline_count} offline" if offline_count else ""
    trunc_part = " · truncated" if truncated else ""
    summary = (
        f"sweep: {done_count} done · {error_count} errors{offline_part}"
        f" · {left} left{trunc_part}"
    )
    return summary, ld_record.format_record("Sweep library", summary, items)


def _parse_accept(lines: Sequence[str], *, code: int) -> tuple[str, str]:
    """Build summary and ``dock-record:`` for ``sweep --mode accept --apply``."""
    cleared = 0
    refused = 0
    at_risk = 0
    errors = 0
    matched = False
    for line in lines:
        found = _ACCEPT_SUMMARY_RE.match(line.strip())
        if found:
            matched = True
            cleared = int(found.group(2))
            refused = int(found.group(3))
            at_risk = int(found.group(4))
            errors = int(found.group(7))
    if not matched and code != 0:
        errors = 1
    summary = (
        f"sweep-accept: {cleared} cleared · {refused} refused · "
        f"{at_risk} at risk · {errors} errors"
    )
    status: ld_record.Status = (
        "fail" if (code != 0 or errors or refused) else ("warn" if at_risk else "ok")
    )
    items = [
        ld_record.make_item(
            "Accept all backups",
            status,
            badge=f"exit {code}" if code != 0 else f"{cleared} cleared",
            detail=summary,
        )
    ]
    return summary, ld_record.format_record("Accept all backups", summary, items)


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
    if mode == "accept":
        return _parse_accept(lines, code=code)
    return _parse_run(lines, lib_root, left, code=code)
