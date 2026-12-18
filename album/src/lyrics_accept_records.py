"""`--mode accept`'s records outside the library, and the removal of ``.lyricsmith``.

Delegates record archival, run-folder removal, held-folder fallback, lock-folder drop,
and leftover cleanup to `ak_accept` with `LYRICSMITH_LAYOUT` bound, while keeping
lyricsmith's capped manifest-copy reader and existing public signatures.
"""

from __future__ import annotations

import os as os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Final

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
import ak_accept
from ak_accept import ALBUM_FILE as ALBUM_FILE
from ak_accept import KEPT_ANOTHER as KEPT_ANOTHER
from ak_accept import KEPT_FILLED as KEPT_FILLED
from ak_accept import RECORD_SUFFIX as RECORD_SUFFIX
from ak_accept import RENAMES_HELD_FOLDERS as RENAMES_HELD_FOLDERS
from ak_accept import LeftoverAcceptingError as LeftoverAcceptingError
from ak_accept import RecordsReadBackError as RecordsReadBackError
from ak_accept import RunRecord
from ak_accept import Sync as Sync
from ak_accept import UnsafeAcceptingError as UnsafeAcceptingError
from ak_accept import Write as Write
from ak_accept import make_records_folder as make_records_folder
from ak_accept import refuse_unsafe_accepting as refuse_unsafe_accepting
from lyrics_accept_judge import RunEntry
from lyrics_delete import StatLike
from lyrics_files import inside_run_folder, read_regular
from lyrics_manifest import MAX_MANIFEST_BYTES
from lyrics_model import ManifestSchemaError
from lyrics_prune import Delete, Kind
from lyrics_records import MANIFEST_NAME
from lyrics_run_folders import LYRICSMITH_LAYOUT, RUN_FOLDER_NAME
from lyrics_state import write_state_file

#: The records' place inside the state folder (`lyrics_state.state_root`).
RECORDS_DIR_NAME: Final = Path("lyricsmith") / "accepted"
#: The run-id kinds whose folder holds a manifest file, read or not.
_WITH_MANIFEST: Final = frozenset({Kind.RUN, Kind.UNREADABLE})


def records_root(environ: Mapping[str, str]) -> Path:
    """The folder every accept's records go under, by the state directory *environ* names."""
    return ak_accept.records_root(LYRICSMITH_LAYOUT, environ)


def _manifest_copy(run_dir: Path) -> bytes:
    """*run_dir*'s manifest bytes, read again as the judgment read them, and capped."""
    path = inside_run_folder(run_dir, MANIFEST_NAME)
    data = read_regular(path, MAX_MANIFEST_BYTES + 1, follow=False)
    if len(data) > MAX_MANIFEST_BYTES:
        raise ManifestSchemaError(
            f"{run_dir.name}/{MANIFEST_NAME} is too large to copy: "
            f"over {MAX_MANIFEST_BYTES} bytes"
        )
    return data


def write_records(
    folder: Path,
    album: Path,
    runs: Iterable[RunEntry],
    *,
    write: Write = write_state_file,
) -> None:
    """Write ``album.txt`` and every run's manifest copy into *folder*, then check all."""
    records = [
        RunRecord(run.name, _manifest_copy(album / RUN_FOLDER_NAME / run.name))
        for run in runs
        if run.kind in _WITH_MANIFEST
    ]
    ak_accept.write_records(folder, album, records, write=write)


def remove_lyricsmith(
    album: Path, delete: Delete | None = None, *, rename_whole: bool | None = None
) -> str | None:
    """Rename *album*'s ``.lyricsmith`` to ``.lyricsmith.accepting``, then delete it."""
    effective_rename = RENAMES_HELD_FOLDERS if rename_whole is None else rename_whole
    return ak_accept.remove_run_folder(
        album, LYRICSMITH_LAYOUT, delete, rename_whole=effective_rename
    )


def drop_lock_folder(album: Path, decided: StatLike) -> str | None:
    """Remove ``.lyricsmith`` once it holds nothing but its lock, after the lock is let go."""
    return ak_accept.drop_lock_folder(album, LYRICSMITH_LAYOUT, decided)


def finish_leftover(album: Path, delete: Delete | None = None) -> str | None:
    """Delete the ``.lyricsmith.accepting`` an earlier, stopped accept left in *album*."""
    return ak_accept.finish_leftover(album, LYRICSMITH_LAYOUT, delete)
