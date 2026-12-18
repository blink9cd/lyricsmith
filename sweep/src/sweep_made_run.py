"""The run an album tool child made on an album, found and read: its id and its tally.

Delegates run discovery and Ctrl-C-safe tallying to `ak_sweep_run.tally_made_run` with
`LYRICSMITH_LAYOUT` bound, keeping lyricsmith's `tally_manifest` adapter and test seams.
Nothing here prints: each line goes to the caller's *progress*.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import sweep_located  # noqa: F401 - puts album and the libraries on sys.path
import ak_sweep_run
import lyrics_exit
import sweep_child
from ak_sweep_run import MadeRun as MadeRun
from lyrics_model import Source
from lyrics_run_folders import LYRICSMITH_LAYOUT
from sweep_tally import AlbumTally, tally_manifest


def tally_made_run(
    album: Path,
    name: str,
    before: frozenset[str],
    result: sweep_child.ChildResult,
    *,
    synced: frozenset[Source],
    progress: Callable[[str], None],
) -> MadeRun[AlbumTally]:
    """The run made on *album* since *before*, its tally, and the child's result.

    *name* is the album's name in a line said through *progress*. *synced* is the LRC
    providers whose synced step the child asked (`sweep_owed.synced_asked`), so the
    tally reads a refusal by each of them as every synced step's.
    """
    # Read `lyrics_exit.EXIT_CANNOT_RUN` at call time so tests rebinding it are followed.
    if result.exit_code == lyrics_exit.EXIT_CANNOT_RUN:
        return MadeRun(None, None, result)

    def _read_tally(target: Path, run_id: str) -> AlbumTally | None:
        manifest = sweep_child.read_run(target, run_id)
        if manifest is None:
            return None
        return tally_manifest(manifest, synced=synced)

    return ak_sweep_run.tally_made_run(
        album,
        name,
        before,
        result,
        layout=LYRICSMITH_LAYOUT,
        read_tally=_read_tally,
        progress=progress,
    )
