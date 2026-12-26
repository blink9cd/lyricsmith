"""Library triage scanner for low-confidence, not-sung, flagged, and errored tracks.

Scans each album's newest plain ``.lyricsmith/<run_id>/manifest.json`` and
``.lyricsmith/sync/<run_id>/record.json`` without following symlinks or reparse points,
skips undone manifests and tracks, prints escaped summary lines, and emits a schema-1
``dock-record:`` JSON record with per-track ``reveal`` actions on POSIX hosts.

Entry point assumptions: importable alone after ``lyricsmith_project.add_shared_libraries``.
"""

from __future__ import annotations

import json
import os
import stat
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Final, TextIO

_READER_DIR = str(Path(__file__).resolve().parents[2] / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(entry for entry in sys.path if entry != _READER_DIR)]

import lyricsmith_project  # noqa: E402 - import follows the sys.path bootstrap above

lyricsmith_project.add_shared_libraries()

import atomic_write  # noqa: E402 - shared library
import ld_record  # noqa: E402 - sibling module
import stdio_utf8  # noqa: E402 - shared library

#: Run folder name created inside each album by ``lyricsmith album`` and ``sync``.
_RUN_DIR_NAME: Final = ".lyricsmith"
#: Outcome label written by ``sync`` when alignment confidence is too low.
_LOW_CONFIDENCE_OUTCOME: Final = "low confidence: time by hand"
#: Outcome label written by ``sync`` when vocals do not match the untimed text.
_NOT_SUNG_OUTCOME: Final = "not sung: left untimed"
#: Default music library location matching ``library_walk.DEFAULT_LIBRARY``.
_DEFAULT_LIBRARY_RELPATH: Final = Path("Music") / "Albums"
#: Maximum bytes read from any single triage JSON record (16 MiB).
MAX_TRIAGE_JSON_BYTES: Final = 16 * 1024 * 1024


@dataclass(frozen=True)
class _TriageItem:
    """One track needing manual review during library triage."""

    category: str
    album: str
    track: str
    detail: str
    album_dir: Path


def _is_plain_dir(path: Path) -> bool:
    """Return True when *path* is a real directory, not a symlink or reparse point."""
    if "\x00" in str(path):
        return False
    try:
        info = path.lstat()
    except OSError:
        return False
    if atomic_write.is_link_like(info.st_mode, getattr(info, "st_file_attributes", 0)):
        return False
    return stat.S_ISDIR(info.st_mode)


def _is_plain_file(path: Path) -> bool:
    """Return True when *path* is a regular file, not a symlink or reparse point."""
    if "\x00" in str(path):
        return False
    try:
        info = path.lstat()
    except OSError:
        return False
    if atomic_write.is_link_like(info.st_mode, getattr(info, "st_file_attributes", 0)):
        return False
    return stat.S_ISREG(info.st_mode)


def _safe_terminal(text: str) -> str:
    """Escape control characters, BiDi overrides, and lone surrogates for terminal output."""
    return stdio_utf8.printable(stdio_utf8.spell_unsafe(text))


def _newest_json(folder: Path, filename: str) -> Path | None:
    """Return the lexicographically newest plain ``<run_id>/<filename>`` under *folder*."""
    if not _is_plain_dir(folder):
        return None
    try:
        entries = list(folder.iterdir())
    except OSError:
        return None
    candidates = sorted(
        entry / filename
        for entry in entries
        if _is_plain_dir(entry) and _is_plain_file(entry / filename)
    )
    return candidates[-1] if candidates else None


def _load_schema1_doc(
    path: Path, max_bytes: int = MAX_TRIAGE_JSON_BYTES
) -> Mapping[str, object] | None:
    """Load a bounded, non-link schema-1 JSON object; ``None`` if unreadable."""
    try:
        loaded = atomic_write.read_bytes_nofollow(path, max_bytes=max_bytes)
        data = json.loads(loaded.data.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, Mapping) or data.get("schema") != 1:
        return None
    if not isinstance(data.get("tracks"), list):
        return None
    return data


def _triage_album_manifest(
    album_label: str,
    album_dir: Path,
    path: Path,
    max_bytes: int = MAX_TRIAGE_JSON_BYTES,
) -> list[_TriageItem]:
    """Extract active flagged and errored tracks, skipping undone manifests and tracks."""
    doc = _load_schema1_doc(path, max_bytes=max_bytes)
    if doc is None or doc.get("state") == "undone":
        return []
    raw_tracks = doc["tracks"]
    assert isinstance(raw_tracks, list)  # checked by _load_schema1_doc
    items: list[_TriageItem] = []
    for track in raw_tracks:
        if not isinstance(track, Mapping) or track.get("undone") is True:
            continue
        track_name = str(track.get("path", "<unknown>"))
        after = track.get("after")
        if not isinstance(after, Mapping):
            continue
        status = after.get("status")
        if status == "error":
            err = after.get("error")
            if isinstance(err, Mapping) and err.get("exc_type") == "KeyboardInterrupt":
                continue
            detail = (
                f"{err.get('stage', '?')}: {err.get('message', '?')}"
                if isinstance(err, Mapping)
                else "error"
            )
            items.append(
                _TriageItem("error", album_label, track_name, detail, album_dir)
            )
            continue
        check = after.get("check")
        flags = check.get("flags") if isinstance(check, Mapping) else None
        if isinstance(flags, list) and flags:
            reasons = [
                f"{flag.get('rule', '?')} ({flag.get('detail', '?')})"
                for flag in flags
                if isinstance(flag, Mapping)
            ]
            items.append(
                _TriageItem(
                    "flagged", album_label, track_name, "; ".join(reasons), album_dir
                )
            )
    return items


def _triage_sync_record(
    album_label: str,
    album_dir: Path,
    path: Path,
    max_bytes: int = MAX_TRIAGE_JSON_BYTES,
) -> list[_TriageItem]:
    """Extract low-confidence, not-sung, and errored tracks from a sync ``record.json``."""
    doc = _load_schema1_doc(path, max_bytes=max_bytes)
    if doc is None:
        return []
    raw_tracks = doc["tracks"]
    assert isinstance(raw_tracks, list)  # checked by _load_schema1_doc
    items: list[_TriageItem] = []
    for track in raw_tracks:
        if not isinstance(track, Mapping):
            continue
        track_name = str(track.get("path", "<unknown>"))
        outcome = str(track.get("outcome", ""))
        reason_list = track.get("reason")
        detail = ""
        if isinstance(reason_list, list):
            parts = [
                str(entry.get("line", ""))
                for entry in reason_list
                if isinstance(entry, Mapping) and entry.get("line")
            ]
            detail = "; ".join(parts)
        if outcome == _LOW_CONFIDENCE_OUTCOME:
            items.append(
                _TriageItem(
                    "low_confidence",
                    album_label,
                    track_name,
                    detail or outcome,
                    album_dir,
                )
            )
        elif outcome == _NOT_SUNG_OUTCOME:
            items.append(
                _TriageItem(
                    "not_sung",
                    album_label,
                    track_name,
                    detail or outcome,
                    album_dir,
                )
            )
        elif outcome.startswith("ERROR"):
            items.append(
                _TriageItem(
                    "error", album_label, track_name, detail or outcome, album_dir
                )
            )
    return items


def _discover_run_roots(library: Path) -> list[Path]:
    """Find every album directory under *library* containing a plain ``.lyricsmith`` folder."""
    albums: list[Path] = []
    for dirpath, dirnames, _filenames in os.walk(library, followlinks=False):
        current = Path(dirpath)
        plain_dirs = [name for name in dirnames if _is_plain_dir(current / name)]
        if _RUN_DIR_NAME in plain_dirs:
            albums.append(current)
            plain_dirs.remove(_RUN_DIR_NAME)
        dirnames[:] = sorted(plain_dirs)
    return sorted(albums)


def _safe_track_reveal(album_dir: Path, track: str) -> str:
    """Return *track* under *album_dir* when safe and non-link, else *album_dir*."""
    if not track or "\x00" in track or "\x00" in str(album_dir):
        return str(album_dir)
    posix = PurePosixPath(track)
    win = PureWindowsPath(track)
    if (
        track.startswith(("/", "\\"))
        or posix.is_absolute()
        or win.is_absolute()
        or ".." in posix.parts
        or ".." in win.parts
    ):
        return str(album_dir)
    track_path = album_dir / track
    try:
        info = track_path.lstat()
    except OSError:
        return str(album_dir)
    if atomic_write.is_link_like(
        info.st_mode, getattr(info, "st_file_attributes", 0)
    ) or not stat.S_ISREG(info.st_mode):
        return str(album_dir)
    try:
        base = album_dir.resolve()
        resolved = track_path.resolve()
    except (OSError, RuntimeError):  # pragma: no cover - symlink loop / OS error
        return str(album_dir)
    if not resolved.is_relative_to(base):
        return str(album_dir)
    return str(track_path)


def _record_item(item: _TriageItem) -> ld_record.ItemDict:
    """Convert one `_TriageItem` into a schema-1 global-record row."""
    status: ld_record.Status = "fail" if item.category == "error" else "warn"
    badges = {
        "low_confidence": "low conf",
        "not_sung": "not sung",
        "flagged": "flagged",
        "error": "error",
    }
    reveal_target = _safe_track_reveal(item.album_dir, item.track)
    return ld_record.make_item(
        f"{item.album} / {item.track}",
        status,
        badge=badges[item.category],
        detail=item.detail,
        action=ld_record.reveal("Reveal", reveal_target),
    )


def run_triage(
    *,
    library: Path | None = None,
    environ: Mapping[str, str] | None = None,
    stream: TextIO | None = None,
    err_stream: TextIO | None = None,
    max_json_bytes: int = MAX_TRIAGE_JSON_BYTES,
) -> int:
    """Scan *library* for low-confidence, not-sung, flagged, and errored tracks."""
    env = os.environ if environ is None else environ
    out = sys.stdout if stream is None else stream
    err = sys.stderr if err_stream is None else err_stream
    if library is None:
        home = env.get("HOME")
        base = Path(home) if home else Path.home()
        root = base / _DEFAULT_LIBRARY_RELPATH
    else:
        root = library.expanduser()
    if not _is_plain_dir(root):
        safe_root = _safe_terminal(str(root))
        print(f"triage: library is not a folder: {safe_root}", file=err, flush=True)
        record_items = [
            ld_record.make_item(
                "Music library",
                "fail",
                badge="missing",
                detail=f"Not a folder: {root}",
                action=ld_record.open_settings("Choose library", "library_path"),
            )
        ]
        print(
            ld_record.format_record(
                "Triage low-confidence", "Library folder not found", record_items
            ),
            file=out,
            flush=True,
        )
        return 2

    albums = _discover_run_roots(root)
    items: list[_TriageItem] = []
    for album_dir in albums:
        label = album_dir.relative_to(root).as_posix()
        run_root = album_dir / _RUN_DIR_NAME
        manifest = _newest_json(run_root, "manifest.json")
        if manifest is not None:
            items.extend(
                _triage_album_manifest(label, album_dir, manifest, max_json_bytes)
            )
        sync_record = _newest_json(run_root / "sync", "record.json")
        if sync_record is not None:
            items.extend(
                _triage_sync_record(label, album_dir, sync_record, max_json_bytes)
            )

    for item in items:
        album = _safe_terminal(item.album)
        track = _safe_terminal(item.track)
        detail = _safe_terminal(item.detail)
        print(f"[{item.category}] {album} / {track}: {detail}", file=out, flush=True)

    low_count = sum(1 for item in items if item.category == "low_confidence")
    not_sung_count = sum(1 for item in items if item.category == "not_sung")
    flagged_count = sum(1 for item in items if item.category == "flagged")
    error_count = sum(1 for item in items if item.category == "error")
    summary = (
        f"triage: {len(albums)} albums · {low_count} low confidence · "
        f"{not_sung_count} not sung · {flagged_count} flagged · {error_count} errors"
    )
    print(summary, file=out, flush=True)
    record_items = (
        [_record_item(item) for item in items]
        if items
        else [
            ld_record.make_item(
                "Library clean",
                "ok",
                badge="clean",
                detail=f"Checked {len(albums)} albums; no tracks need review.",
            )
        ]
    )
    print(
        ld_record.format_record("Triage low-confidence", summary, record_items),
        file=out,
        flush=True,
    )
    return 0
