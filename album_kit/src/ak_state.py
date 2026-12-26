"""State-folder resolution and private file/directory creation for album_kit tools.

One rule, held here alone: ``$XDG_STATE_HOME`` when it holds an absolute path, else
``.local/state`` under the home folder. Each missing folder created by
`make_state_folder` is created with mode ``0o700`` so state stays private to the user,
while folders that already exist keep whatever mode they have. `write_state_file`
creates any missing parent folders and writes state files atomically with mode ``0o600``.
"""

from __future__ import annotations

import errno
import os
import stat
import sys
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


#: Group and other permission bits that a private state directory must never carry.
_SHARED_BITS: Final = 0o077


def _verify_created_dir(path: Path) -> None:
    """Confirm *path* is a real directory owned by the running user with no 0o077 bits."""
    status = os.lstat(path)
    if ak_files.is_link_entry(status) or not stat.S_ISDIR(status.st_mode):
        raise OSError(
            errno.ENOTDIR, "state folder is a link or not a directory", str(path)
        )
    if sys.platform == "win32":  # pragma: only-on win32
        return
    else:  # pragma: only-on posix
        if status.st_uid != os.geteuid():
            raise PermissionError(
                errno.EACCES, "state folder is not owned by this user", str(path)
            )
        if status.st_mode & _SHARED_BITS:
            raise PermissionError(
                errno.EACCES, "state folder is accessible to other users", str(path)
            )


def make_state_folder(folder: Path) -> None:
    """Make *folder* and each missing folder above it, each 0o700; keep what exists.

    An existing real folder at *folder* is left as it is, its mode included. A symbolic
    link or junction at *folder* raises an `OSError` (`ELOOP`), a non-directory file
    raises `FileExistsError`, and every newly created or raced directory is verified
    via `os.lstat` (non-link directory, caller UID, no group/other bits on POSIX).
    """
    to_create: list[Path] = []
    current = folder
    while True:
        try:
            status = os.lstat(current)
        except FileNotFoundError:
            parent = current.parent
            if parent == current:
                raise
            to_create.append(current)
            current = parent
        else:
            if current == folder:
                if ak_files.is_link_entry(status):
                    raise OSError(
                        errno.ELOOP,
                        "state folder is a symbolic link or junction",
                        str(current),
                    )
                if not stat.S_ISDIR(status.st_mode):
                    raise FileExistsError(
                        errno.EEXIST, os.strerror(errno.EEXIST), str(current)
                    )
                return
            break
    for part in reversed(to_create):
        try:
            part.mkdir(mode=STATE_FOLDER_MODE)
        except FileExistsError:
            pass
        _verify_created_dir(part)


def write_state_file(path: Path, data: bytes) -> None:
    """Write *data* to the state file *path*, 0o600, atomically and confirmed.

    Its folder is made first (`make_state_folder`). Raises `OSError` or
    `ak_errors.ReadBackError` when the file cannot be written.
    """
    make_state_folder(path.parent)
    ak_files.write_confirmed(path, data, mode=STATE_FILE_MODE)
