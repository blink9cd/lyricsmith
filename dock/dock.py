"""lyricsmith dock: run the album tool on folders or supported audio tracks from Finder and the Dock.

The entry point of the tool folder: the queue, the runs, the history, and the notifications
are the dock kit's, and what lyricsmith runs for each dropped folder, audio track, or global
toolbar action is the manifest beside this file (``lyricsmith.dock.json``). When invoked with
``--dispatch <run|undo|accept|sync|words|doctor|setup-models|sweep|triage>``, this script delegates to
``ld_dispatch`` in ``src/``; every other invocation goes straight to ``dock_kit.main``.

Entry point assumptions: run as a script by Python 3.12 or later, with the project's
folder layout intact; ``dock.md`` beside it covers installing the Quick Action and Dock app.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

# The project's manifest reader, in its own folder under the project root: it puts the
# shared libraries the project's pyproject.toml names on sys.path, or fails naming the
# one that is missing (lyricsmith_project/lyricsmith_project.md).
_PROJECT_DIR = Path(__file__).resolve().parents[1]
_READER_DIR = str(_PROJECT_DIR / "lyricsmith_project")
# Moved first on sys.path, so no same-named module can stand in for the reader.
sys.path[:] = [_READER_DIR, *(entry for entry in sys.path if entry != _READER_DIR)]
import lyricsmith_project  # noqa: E402 - import follows the sys.path bootstrap above

# Run as a script, a failure exits 2 naming it; imported, it raises.
lyricsmith_project.add_shared_libraries(exit_on_failure=__name__ == "__main__")

import dock_kit  # noqa: E402 - import follows the sys.path bootstrap above
import library_walk  # noqa: E402 - import follows the sys.path bootstrap above

if TYPE_CHECKING:  # pragma: no cover - annotations only
    from dk_expand import AlbumFinder  # the kit's src/, on sys.path once it is imported

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
import ld_dispatch  # noqa: E402 - sibling src/ inserted above

#: The dock manifest: what a drop accepts, the command run for it and its summary.
MANIFEST: Final = Path(__file__).resolve().parent / "lyricsmith.dock.json"


class _KitMain(Protocol):
    """The signature of ``dock_kit.main``, typed so tests can substitute a fake."""

    def __call__(
        self, argv: list[str], *, manifest: Path, entry: Path, albums: AlbumFinder
    ) -> int: ...


def main(
    argv: Sequence[str],
    *,
    runner: Callable[[list[str]], int] | None = None,
    kit_main: _KitMain = dock_kit.main,
) -> int:
    """Route ``--dispatch`` runs to ``ld_dispatch`` and everything else to ``dock_kit``."""
    args = list(argv)
    if "--dispatch" in args or any(arg.startswith("--dispatch=") for arg in args):
        if runner is None:  # pragma: no cover - live execv path exercised in dock_kit
            return ld_dispatch.main(args)
        return ld_dispatch.main(args, runner=runner)
    return kit_main(
        args,
        manifest=MANIFEST,
        entry=Path(__file__),
        albums=library_walk.dropped_albums,
    )


if __name__ == "__main__":  # pragma: no cover - the script's direct entry point
    sys.exit(main(sys.argv[1:]))
