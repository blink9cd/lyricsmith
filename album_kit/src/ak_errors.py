"""Shared exception hierarchy for album_kit operations.

Every domain error raised by album_kit inherits from `AlbumKitError` so callers can catch
kit-level failures uniformly or handle individual conditions specifically.
"""

from __future__ import annotations


class AlbumKitError(Exception):
    """Base class for domain errors raised by album_kit."""


class ManifestSchemaError(AlbumKitError):
    """A manifest or record file failed schema validation."""


class ConfigError(AlbumKitError):
    """A tool configuration value or file is missing or invalid."""


class AlbumUnusableError(AlbumKitError):
    """An album folder cannot be processed safely."""


class NoRunError(AlbumKitError):
    """No active or matching run folder exists for the album."""


class UnreadableRunError(AlbumKitError):
    """An existing run folder or its metadata cannot be read or parsed."""


class TrackNotInRunError(AlbumKitError):
    """A requested track is not recorded in the active run."""


class ReadBackError(AlbumKitError):
    """Bytes read back after an atomic write did not match what was written."""
