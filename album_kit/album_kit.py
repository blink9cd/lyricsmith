"""album_kit: shared album-run, file-safety, state, and sweep primitives for album tools.

The kit knows no specific audio tool or tag format. Each consumer supplies a `ToolLayout`
naming its tool, per-album run folder, lock file, ignored entries, and track-filename
predicate; the kit provides the shared Layer 1 primitives (file safety, pinned-path
guards, deletion, user state folders, run-folder management, album discovery and locking,
manifest fields, exit codes, ``--changed-list`` codec and union, summary formatting, and
sweep base/child/ledger helpers) and Layer 2 lifecycle engines (`ak_recorder`, `ak_undo`,
`ak_prune`, `ak_accept`, `ak_sweep_run`, with `ak_progress` timing its progress
line). See ``album_kit.md``.

Importing this module puts ``src/`` and the sibling standard-library utilities
(``run_lock``, ``library_walk``, ``stdio_utf8``) on ``sys.path`` via a portable upward
search that resolves both nested (``<repo>/utilities/<name>/``) and flattened
(``<root>/<name>/``) layouts. It has no command line of its own.

Entry point assumptions: imported only, with this folder on ``sys.path``.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Final

#: The kit's private modules folder, beside this file.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"

#: Sibling stdlib utilities resolved relative to this file in nested or flattened layouts.
_LIBRARIES: Final = ("run_lock", "library_walk", "stdio_utf8")
#: Cap upward search so a misplaced file cannot walk out to unrelated ancestors.
_MAX_ANCESTOR_DEPTH: Final = 4


def _sibling_library_dirs(start: Path) -> list[str]:
    """Return the nearest directory for each sibling utility above *start*."""
    return [
        nearest
        for name in _LIBRARIES
        for nearest in [
            str(folder)
            for ancestor in start.parents[:_MAX_ANCESTOR_DEPTH]
            for folder in (ancestor / "utilities" / name, ancestor / name)
            if (folder / f"{name}.py").is_file()
        ][:1]
    ]


sys.path += [] if str(SRC_DIR) in sys.path else [str(SRC_DIR)]
sys.path += [
    folder
    for folder in _sibling_library_dirs(Path(__file__).resolve())
    if folder not in sys.path
]

# Re-exported modules and ToolLayout follow the sys.path bootstrap above.
import ak_accept as ak_accept  # noqa: E402
import ak_album as ak_album  # noqa: E402
import ak_changed as ak_changed  # noqa: E402
import ak_delete as ak_delete  # noqa: E402
import ak_errors as ak_errors  # noqa: E402
import ak_exit as ak_exit  # noqa: E402
import ak_files as ak_files  # noqa: E402
import ak_layout as ak_layout  # noqa: E402
import ak_manifest_fields as ak_manifest_fields  # noqa: E402
import ak_pinned as ak_pinned  # noqa: E402
import ak_progress as ak_progress  # noqa: E402
import ak_prune as ak_prune  # noqa: E402
import ak_recorder as ak_recorder  # noqa: E402
import ak_run_folders as ak_run_folders  # noqa: E402
import ak_state as ak_state  # noqa: E402
import ak_summary as ak_summary  # noqa: E402
import ak_sweep_base as ak_sweep_base  # noqa: E402
import ak_sweep_child as ak_sweep_child  # noqa: E402
import ak_sweep_ledger as ak_sweep_ledger  # noqa: E402
import ak_sweep_run as ak_sweep_run  # noqa: E402
import ak_undo as ak_undo  # noqa: E402
from ak_layout import ToolLayout as ToolLayout  # noqa: E402

__all__ = [
    "ToolLayout",
    "ak_layout",
    "ak_errors",
    "ak_pinned",
    "ak_files",
    "ak_delete",
    "ak_state",
    "ak_run_folders",
    "ak_album",
    "ak_manifest_fields",
    "ak_exit",
    "ak_changed",
    "ak_summary",
    "ak_sweep_base",
    "ak_sweep_child",
    "ak_sweep_ledger",
    "ak_recorder",
    "ak_undo",
    "ak_prune",
    "ak_accept",
    "ak_sweep_run",
    "ak_progress",
]
