"""The errors one album module raises and another acts on.

Re-exports shared album_kit errors with `LyricsError` aliased to `ak_errors.AlbumKitError`,
while defining lyricsmith-specific errors (`TagVersionError`, `SidecarDecodeError`,
`FrameTooLargeError`, `ExpandedTooLargeError`). Pure: no I/O, no printing.
"""

from __future__ import annotations

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
from ak_errors import AlbumKitError
from ak_errors import AlbumUnusableError as AlbumUnusableError
from ak_errors import ConfigError as ConfigError
from ak_errors import ManifestSchemaError as ManifestSchemaError
from ak_errors import NoRunError as NoRunError
from ak_errors import ReadBackError as ReadBackError
from ak_errors import TrackNotInRunError as TrackNotInRunError
from ak_errors import UnreadableRunError as UnreadableRunError

#: Base of the errors one module raises and another acts on, aliased to album_kit's base.
LyricsError = AlbumKitError


class TagVersionError(LyricsError):
    """The file's ID3 version cannot be written back as it was (ID3v2.2)."""


class SidecarDecodeError(LyricsError):
    """A sidecar file is not UTF-8; it is never read with replacement characters."""


class FrameTooLargeError(LyricsError):
    """A track's lyrics frame is over the lyrics cap; it is reported, never used."""


class ExpandedTooLargeError(LyricsError):
    """An LRC text's stamps repeat its lines past the limit it was read under."""
