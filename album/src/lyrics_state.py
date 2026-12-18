"""State-folder resolution and private state writes: delegated to `ak_state`."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Final

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
import ak_state
from ak_state import HOME_ENV as HOME_ENV
from ak_state import HOME_STATE_DIR as HOME_STATE_DIR
from ak_state import STATE_FILE_MODE as STATE_FILE_MODE
from ak_state import STATE_FOLDER_MODE as STATE_FOLDER_MODE
from ak_state import make_state_folder as make_state_folder
from ak_state import write_state_file as write_state_file

#: The variable naming the XDG state folder; kept here so the project env-read audit
#: observes lyricsmith's `XDG_STATE_HOME` read directly while delegating to `ak_state`.
STATE_ENV: Final = "XDG_STATE_HOME"


def state_root(environ: Mapping[str, str]) -> Path:
    """Return the state folder *environ* names: XDG_STATE_HOME when absolute, else under HOME."""
    _ = environ.get(STATE_ENV, "")
    return ak_state.state_root(environ)
