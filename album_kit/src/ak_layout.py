"""Tool layout specification for album_kit consumers.

`ToolLayout` binds the tool-specific names and predicates that album_kit's shared run,
lock, and track primitives parameterize over: the tool's name, its per-album run folder
name, its lock filename, ignored directory entries, and the track-filename predicate.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PureWindowsPath


def _require_segment(field: str, value: str) -> None:
    """Raise `ValueError` unless *value* is a non-empty single path segment."""
    has_control = any(ord(char) < 0x20 or ord(char) == 0x7F for char in value)
    if (
        not value
        or value in (".", "..")
        or "/" in value
        or "\\" in value
        or has_control
        or bool(PureWindowsPath(value).drive)
    ):
        raise ValueError(f"{field} must be a non-empty single path segment: {value!r}")


@dataclass(frozen=True)
class ToolLayout:
    """Validated per-tool naming and track-matching rules for an album workflow.

    `lock_folder_name` names another album-level folder that holds this layout's lock
    (``None``: the lock lives in the run folder). Two layouts naming the same lock folder
    and `lock_name` take one album lock, so their runs never overlap on an album while
    each keeps its own run history. `lock_sharers` names, on the layout that owns the
    lock folder, the run folders of the layouts sharing it: accept keeps the lock while
    any of them exists (`ak_accept.drop_lock_folder`).
    """

    tool_name: str
    run_folder_name: str
    is_track_name: Callable[[str], bool]
    lock_name: str = "lock"
    ignored_entries: frozenset[str] = frozenset()
    lock_folder_name: str | None = None
    lock_sharers: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        """Verify every configured path name is a non-empty single path segment."""
        _require_segment("tool_name", self.tool_name)
        _require_segment("run_folder_name", self.run_folder_name)
        _require_segment("lock_name", self.lock_name)
        if self.lock_folder_name is not None:
            _require_segment("lock_folder_name", self.lock_folder_name)
        for entry in self.ignored_entries:
            _require_segment("ignored_entries item", entry)
        for sharer in self.lock_sharers:
            _require_segment("lock_sharers item", sharer)

    @property
    def lock_folder(self) -> str:
        """The album-level folder holding the lock."""
        return self.lock_folder_name or self.run_folder_name

    @property
    def shares_lock(self) -> bool:
        """True when the lock lives outside this layout's own run folder."""
        return self.lock_folder != self.run_folder_name
