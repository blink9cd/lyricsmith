"""State-folder resolution and private file/directory creation for album_kit tools.

One rule, held here alone: ``$XDG_STATE_HOME`` when it holds an absolute path, else
``.local/state`` under the home folder. Each missing folder created by
`make_state_folder` is created with mode ``0o700`` so state stays private to the user,
while folders that already exist keep whatever mode they have. `write_state_file`
creates any missing parent folders and writes state files atomically with mode ``0o600``.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Final

# The module, not the function: a test that wraps the confirmed write sees each call.
import ak_files

#: The variable naming the XDG state folder; a relative value is ignored.
STATE_ENV: Final = "XDG_STATE_HOME"
#: The home variable, read from the environment given before the process's own.
HOME_ENV: Final = "HOME"
#: The state folder under the home folder when the variable gives none.
HOME_STATE_DIR: Final = Path(".local") / "state"
#: A state file's mode, and a state folder's: readable by the user alone.
STATE_FILE_MODE: Final = 0o600
STATE_FOLDER_MODE: Final = 0o700


def state_root(environ: Mapping[str, str]) -> Path:
    """Return the state folder *environ* names: XDG_STATE_HOME when absolute, else under HOME.

    A relative or empty XDG_STATE_HOME is ignored, as the XDG convention asks, so the
    answer never depends on the working directory. HOME is read from *environ* too;
    the process's home folder stands in only when *environ* has none, or an empty one.
    """
    state = environ.get(STATE_ENV, "")
    if state and Path(state).is_absolute():
        return Path(state)
    home = environ.get(HOME_ENV)
    base = Path(home) if home else Path.home()
    return base / HOME_STATE_DIR


def make_state_folder(folder: Path) -> None:
    """Make *folder* and each missing folder above it, each 0o700; keep what exists.

    A folder already there, or a link to one, is left as it is, its mode included.
    A file in the way raises `FileExistsError`, and any other failure its `OSError`.
    """
    if folder.is_dir():
        return
    make_state_folder(folder.parent)
    # exist_ok: a folder another process made in the meantime is as good as ours.
    folder.mkdir(mode=STATE_FOLDER_MODE, exist_ok=True)


def write_state_file(path: Path, data: bytes) -> None:
    """Write *data* to the state file *path*, 0o600, atomically and confirmed.

    Its folder is made first (`make_state_folder`). Raises `OSError` or
    `ak_errors.ReadBackError` when the file cannot be written.
    """
    make_state_folder(path.parent)
    ak_files.write_confirmed(path, data, mode=STATE_FILE_MODE)
