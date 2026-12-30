"""Per-track last-checked history stored outside the music library.

Maintains ``<state_root>/lyricsmith/checked.json`` (keyed by ``os.path.realpath`` of each
track) so ``lyricsmith sweep --mode rescan`` knows when a track missing synced lyrics was
last checked against providers and whether it was already classified as silent or
no-lyrics-expected.

Entry point assumptions: imported by ``album`` (after live provider runs) and ``sweep``
(during ``--mode rescan``). Writes are private (``0700`` dirs, ``0600`` file) and atomic
via ``lyrics_state.write_state_file``.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

import lyrics_located  # noqa: F401 - puts shared libraries on sys.path
import album_kit
import lyrics_files
import lyrics_state
import run_lock
from lyrics_options import DEFAULT_LANG
from lyrics_records import LyricsKind, ManifestTrack, OutcomeStatus

#: Schema version written into ``checked.json``.
SCHEMA: Final = 1
#: File name under ``<state_root>/lyricsmith/``.
CHECKED_FILENAME: Final = "checked.json"
#: Maximum bytes read from ``checked.json`` to bound memory use.
MAX_CHECKED_BYTES: Final = 16 * 1024 * 1024
#: Statuses skipped by rescan unless ``--ignore-history`` is given.
SKIPPED_STATUSES: Final = frozenset({"silent", "no lyrics expected"})
#: All valid ``status`` values persisted in ``checked.json``.
VALID_STATUSES: Final = frozenset(
    {"untimed", "not found", "silent", "no lyrics expected"}
)
#: Seconds per day for cooldown comparisons.
_SECONDS_PER_DAY: Final = 86400.0
#: Maximum non-blocking lock retries before giving up on updating ``checked.json`` (10s).
_LOCK_ATTEMPTS = 200
#: Sleep interval between lock retries when another ``album`` process holds the lock.
_LOCK_RETRY_S = 0.05


class CheckedError(OSError):
    """Raised when an existing ``checked.json`` cannot be read or parsed."""


@dataclass(frozen=True)
class CheckedRecord:
    """When a track was last checked against providers and its resulting status."""

    checked: datetime
    status: str


def checked_path(environ: Mapping[str, str]) -> Path:
    """Return the path to ``checked.json`` under lyricsmith's state directory."""
    return lyrics_state.state_root(environ) / "lyricsmith" / CHECKED_FILENAME


def checked_lock_path(path: Path) -> Path:
    """Return the sibling lock file guarding read-modify-write updates on *path*."""
    return path.with_suffix(".lock")


@contextlib.contextmanager
def _checked_lock(path: Path) -> Iterator[None]:
    """Acquire the sibling ``run_lock`` lock for *path*, retrying briefly on contention."""
    lock_file = checked_lock_path(path)
    lock: run_lock.Lock | None = None
    for attempt in range(_LOCK_ATTEMPTS):
        try:
            lock = run_lock.acquire(lock_file, private=True)
        except OSError as error:
            raise CheckedError(f"could not lock {path}: {error}") from error
        if lock is not None:
            break
        if attempt + 1 < _LOCK_ATTEMPTS:
            time.sleep(_LOCK_RETRY_S)
    if lock is None:
        raise CheckedError(f"timed out waiting for lock {lock_file}")
    with lock:
        yield


def track_key(track: Path, lang: str = DEFAULT_LANG) -> str:
    """Return the canonical ``(lang, realpath)`` key for *track*."""
    return f"{lang}\0{os.path.realpath(track)}"


def lookup_record(
    records: Mapping[str, CheckedRecord],
    track: Path,
    *,
    lang: str = DEFAULT_LANG,
) -> CheckedRecord | None:
    """Return the checked record for *(track, lang)*, falling back to legacy entries for default lang."""
    record = records.get(track_key(track, lang))
    if record is not None:
        return record
    if lang == DEFAULT_LANG:
        return records.get(os.path.realpath(track))
    return None


def _format_utc(moment: datetime) -> str:
    """Format *moment* as an ISO-8601 UTC timestamp with second precision."""
    utc = moment.astimezone(timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc(text: str, *, path: Path) -> datetime:
    """Parse an ISO-8601 UTC timestamp or raise `CheckedError`."""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise CheckedError(f"{path}: invalid timestamp {text!r}") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def load_checked(path: Path) -> dict[str, CheckedRecord]:
    """Load ``checked.json`` from *path*; return an empty dict when absent."""
    try:
        raw = album_kit.ak_files.read_regular(path, MAX_CHECKED_BYTES + 1, follow=False)
    except (FileNotFoundError, NotADirectoryError):
        return {}
    except OSError as error:
        raise CheckedError(f"could not read {path}: {error}") from error
    if len(raw) > MAX_CHECKED_BYTES:
        raise CheckedError(f"{path} exceeds {MAX_CHECKED_BYTES} bytes")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise CheckedError(f"{path} is not valid JSON: {error}") from error
    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        raise CheckedError(f"{path}: unsupported schema")
    raw_tracks = document.get("tracks")
    if not isinstance(raw_tracks, dict):
        raise CheckedError(f"{path}: 'tracks' must be an object")
    records: dict[str, CheckedRecord] = {}
    for key, value in raw_tracks.items():
        if (
            not isinstance(key, str)
            or not isinstance(value, dict)
            or not isinstance(value.get("checked"), str)
            or not isinstance(value.get("status"), str)
        ):
            raise CheckedError(f"{path}: malformed track entry for {key!r}")
        if value["status"] not in VALID_STATUSES:
            raise CheckedError(
                f"{path}: unknown status {value['status']!r} for {key!r}"
            )
        records[key] = CheckedRecord(
            checked=_parse_utc(value["checked"], path=path),
            status=value["status"],
        )
    return records


def save_checked(path: Path, records: Mapping[str, CheckedRecord]) -> None:
    """Write *records* atomically to *path* with private permissions."""
    payload = {
        "schema": SCHEMA,
        "tracks": {
            key: {"checked": _format_utc(record.checked), "status": record.status}
            for key, record in sorted(records.items())
        },
    }
    data = (json.dumps(payload, indent=2, sort_keys=False) + "\n").encode("utf-8")
    lyrics_state.write_state_file(path, data)


def _record_status(
    track: ManifestTrack, *, record_not_found: bool = True
) -> str | None:
    """Return the checked status to store for *track*, 'synced' to drop, or None to ignore."""
    after = track.after
    if after is None:
        return None
    if after.status in (OutcomeStatus.WRITTEN, OutcomeStatus.UNCHANGED):
        if after.kind is LyricsKind.SYNCED:
            return "synced"
        if after.kind is LyricsKind.UNSYNCED:
            return "untimed"
        return None
    if (
        after.status is OutcomeStatus.KEPT_EXISTING
        and after.refetch_untimed
        and not after.refusals
    ):
        return "untimed"
    if after.status is OutcomeStatus.NOT_FOUND:
        return "not found" if record_not_found and not after.refusals else None
    if after.status is OutcomeStatus.SILENT:
        return "silent"
    if after.status is OutcomeStatus.NO_LYRICS_EXPECTED:
        return "no lyrics expected"
    return None


def record_album_run(
    album: Path,
    tracks: Sequence[ManifestTrack],
    *,
    now: datetime,
    environ: Mapping[str, str],
    notice: Callable[[str], None],
    lang: str = DEFAULT_LANG,
    record_not_found: bool = True,
) -> None:
    """Update ``checked.json`` from a finished live ``album`` run; warn on any I/O error."""
    updates: list[tuple[Path, str]] = []
    for track in tracks:
        status = _record_status(track, record_not_found=record_not_found)
        if status is not None:
            updates.append((album / track.path, status))
    if not updates:
        return
    path = checked_path(environ)
    try:
        with _checked_lock(path):
            records = load_checked(path)
            changed = False
            utc_now = now.astimezone(timezone.utc)
            for track_path, status in updates:
                key = track_key(track_path, lang)
                if status == "synced":
                    if key in records:
                        del records[key]
                        changed = True
                    legacy = os.path.realpath(track_path)
                    if lang == DEFAULT_LANG and legacy in records:
                        del records[legacy]
                        changed = True
                else:
                    records[key] = CheckedRecord(checked=utc_now, status=status)
                    changed = True
            if not changed:
                return
            try:
                save_checked(path, records)
            except lyrics_files.RECORD_ERRORS as error:
                notice(f"checked history not saved: {error}")
    except CheckedError as error:
        notice(f"checked history not updated: {error}")


def is_due(
    record: CheckedRecord | None,
    *,
    now: datetime,
    since_days: float,
    ignore_history: bool = False,
) -> bool:
    """Whether a track with *record* is due for rescan at *now*."""
    if ignore_history or record is None:
        return True
    if record.status in SKIPPED_STATUSES:
        return False
    elapsed = (now.astimezone(timezone.utc) - record.checked).total_seconds()
    return elapsed >= since_days * _SECONDS_PER_DAY
