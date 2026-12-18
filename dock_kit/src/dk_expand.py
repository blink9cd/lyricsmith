"""Folder expansion: a dropped folder queued as the files a tool takes, one job each.

A manifest whose `accepts.expand` is true treats a dropped folder as a container: it
queues one job for each regular file directly inside the folder whose lowercased name
ends with an accepted extension, sorted by name. Hidden names (a leading dot) and
subfolders are skipped, and a symlink counts only when it leads to a regular file. A
dropped file passes through as itself, and with `expand` false every item does. The
drainer's own `refusal_reason` re-checks each job when it runs, so a file that changes
after the drop is still refused there.

Entry point assumptions: imported with this folder on ``sys.path``; reads no
environment, and touches the file system only to list each dropped folder and ask what
kind of entry each name in it is.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Final, NamedTuple

from dk_manifest import Accepts

#: The notification a dropped folder holding no matching file posts, under its name.
EMPTY_NOTICE: Final = "nothing to queue: no matching file inside"
#: The most matching files one dropped folder may expand to. Not ``Final``: tests lower it.
MAX_EXPAND_ITEMS: int = 1000
#: A name starting with this is hidden, and never queued.
_HIDDEN_PREFIX: Final = "."


class ExpandLimitError(ValueError):
    """A dropped folder holds more matching files than ``MAX_EXPAND_ITEMS``."""


class Expanded(NamedTuple):
    """What a drop expands to."""

    #: What to queue, in drop order, each folder's files by name.
    items: list[Path]
    #: Dropped folders that held no matching file.
    empty: list[Path]


def expand_items(accepts: Accepts, items: Sequence[Path]) -> Expanded:
    """*items* with each dropped folder replaced by its matching files, when expanding.

    Raises OSError when a dropped folder cannot be listed; the caller refuses it.
    """
    if not accepts.expand:
        return Expanded(list(items), [])
    queued: list[Path] = []
    empty: list[Path] = []
    for item in items:
        if not item.is_dir():
            queued.append(item)
            continue
        files = _matching_files(accepts, item)
        queued.extend(files)
        if not files:
            empty.append(item)
    return Expanded(queued, empty)


def _matching_files(accepts: Accepts, folder: Path) -> list[Path]:
    """The regular files directly inside *folder* the tool takes, sorted by name.

    Raises ExpandLimitError once more than ``MAX_EXPAND_ITEMS`` matching files are found.
    """
    found: list[Path] = []
    for entry in folder.iterdir():
        if (
            not entry.name.startswith(_HIDDEN_PREFIX)
            and entry.name.lower().endswith(accepts.extensions)
            # is_file follows a symlink, so a link to a folder or to nothing is left out.
            and entry.is_file()
        ):
            found.append(entry)
            if len(found) > MAX_EXPAND_ITEMS:
                raise ExpandLimitError(
                    f"it holds more than {MAX_EXPAND_ITEMS} matching files"
                )
    return sorted(found, key=lambda path: path.name)


def empty_line(accepts: Accepts, folder: Path) -> str:
    """What stderr says about *folder*, a dropped folder holding no matching file."""
    kinds = " or ".join(accepts.extensions)
    return f"nothing to queue in {folder}: no {kinds} file directly inside"
