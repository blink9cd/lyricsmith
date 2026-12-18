"""`--mode prune`: which of an album's run folders nothing needs, and removing them.

Delegates pruning rules, scanning, folder removal, and locking to `ak_prune` with
`LYRICSMITH_LAYOUT` bound and an `InspectRun` adapter over `read_manifest` and
displaced-sidecar detection.
"""

from __future__ import annotations

import os
from pathlib import Path

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
import ak_prune
from ak_prune import PRUNING_SUFFIX as PRUNING_SUFFIX
from ak_prune import Delete as Delete
from ak_prune import Found as Found
from ak_prune import Kind as Kind
from ak_prune import Outcome as Outcome
from ak_prune import PruneReport as PruneReport
from ak_prune import PruneRow as PruneRow
from ak_prune import PruneRunInfo
from ak_prune import classify as classify
from ak_prune import judge as judge
from ak_prune import remove_folder as remove_folder
from lyrics_album import AcquireLock
from lyrics_manifest import read_manifest
from lyrics_records import Manifest
from lyrics_run_folders import LYRICSMITH_LAYOUT, is_link_or_junction, manifest_present
from lyrics_stages import ReadManifest
from lyrics_undo import UNDO_DIR


def _holds_displaced(run_dir: Path, manifest: Manifest) -> bool:
    """Whether undo set anything aside: a track lists one, or ``undo`` is not empty.

    An ``undo`` entry that is a link, a junction or a file is not a folder undo made, so
    it counts as holding something, and so does one that cannot be listed.
    """
    if any(track.displaced for track in manifest.tracks):
        return True
    undo = run_dir / UNDO_DIR
    if not os.path.lexists(undo):
        return False
    if is_link_or_junction(undo) or not undo.is_dir():
        return True
    try:
        return any(undo.iterdir())
    except OSError:
        return True


def _inspector(read: ReadManifest) -> ak_prune.InspectRun:
    """Build an `ak_prune.InspectRun` callback over *read* and displaced-sidecar checks."""

    def inspect(run_dir: Path) -> PruneRunInfo:
        if manifest_present is not ak_prune.manifest_present:
            manifest_present(run_dir)
        manifest = read(run_dir)
        return PruneRunInfo(manifest.state, _holds_displaced(run_dir, manifest))

    return inspect


def scan(parent: Path, read: ReadManifest) -> tuple[Found, ...]:
    """Each run-id entry of the run folder *parent*, a leftover ``.pruning`` too."""
    return ak_prune.scan(parent, _inspector(read), LYRICSMITH_LAYOUT)


def prune_album(
    album: Path,
    *,
    dry_run: bool,
    acquire_lock: AcquireLock,
    read: ReadManifest = read_manifest,
    delete: Delete | None = None,
) -> PruneReport:
    """Judge *album*'s run folders and remove the ones nothing needs, holding its lock."""
    return ak_prune.prune_album(
        album,
        layout=LYRICSMITH_LAYOUT,
        dry_run=dry_run,
        acquire_lock=acquire_lock,
        inspect=_inspector(read),
        delete=delete,
    )
