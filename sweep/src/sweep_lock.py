"""One sweep per library at a time: a lock held beside the ledger for the whole run.

Delegates `SweepLockError`, `lock_path`, and `held` to `ak_sweep_base` while forwarding
the `make_state_folder` test seam so existing tests patching this module reach
`ak_sweep_base`. Nothing here prints.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

import sweep_located  # noqa: F401 - puts album and the libraries on sys.path
import ak_sweep_base
from ak_sweep_base import SweepLockError as SweepLockError
from ak_sweep_base import held as held
from ak_sweep_base import lock_path as lock_path

if TYPE_CHECKING:  # pragma: no cover - static re-export for type checkers only
    from ak_sweep_base import make_state_folder as make_state_folder


class _MakeStateFolder(Protocol):
    """Protocol matching `ak_sweep_base.make_state_folder` for the test seam."""

    def __call__(self, folder: Path) -> None:
        """Create *folder* and missing parents with user-only permissions."""


#: Original `ak_sweep_base.make_state_folder` restored when a patch exits.
_ORIG_MAKE_STATE_FOLDER: Final[_MakeStateFolder] = ak_sweep_base.make_state_folder


class _LockModule(types.ModuleType):
    """Module proxy forwarding `make_state_folder` patches to `ak_sweep_base`."""

    @property
    def make_state_folder(self) -> _MakeStateFolder:
        """The state-folder creator used by `ak_sweep_base.held`."""
        return ak_sweep_base.make_state_folder

    @make_state_folder.setter
    def make_state_folder(self, value: _MakeStateFolder) -> None:
        ak_sweep_base.make_state_folder = value

    @make_state_folder.deleter
    def make_state_folder(self) -> None:
        ak_sweep_base.make_state_folder = _ORIG_MAKE_STATE_FOLDER


sys.modules[__name__].__class__ = _LockModule
