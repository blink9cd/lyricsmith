"""Live model probe helpers for ``ld_doctor``.

Checks default transcribe and sync pinned models using ``sy_models.model_problems``
(existence, size, and SHA-256) and checks optional ``ggml-large-v3.bin`` only when it is
already present on disk.

Entry point assumptions: called only on live host probes; unit tests inject seams.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Final, Literal

import dock_kit  # noqa: F401 - puts dock_kit/src on sys.path
import dk_history
import library_walk

#: Maximum MusicBrainz contact length (matching ``lyrics_config.MAX_CONTACT_CHARS``).
MAX_CONTACT_CHARS: Final = 200
#: Allowed MusicBrainz contact characters: printable ASCII excluding parentheses.
_CONTACT_CHARS: Final = frozenset(map(chr, range(ord(" "), ord("~") + 1))) - frozenset(
    "()"
)
#: Warn before ``history.jsonl`` hits ``dk_history.MAX_HISTORY_BYTES``.
HISTORY_WARN_BYTES: Final = (dk_history.MAX_HISTORY_BYTES * 4) // 5


def home_dir(environ: Mapping[str, str]) -> Path:
    """Resolve HOME from *environ*, falling back to ``Path.home()``."""
    home = environ.get("HOME")
    return Path(home) if home else Path.home()


def default_library(environ: Mapping[str, str]) -> Path:
    """Resolve the default Music library folder under *environ*'s ``HOME``."""
    rel = library_walk.DEFAULT_LIBRARY.removeprefix("~/")
    return home_dir(environ) / Path(rel)


def safe_is_file(path: Path) -> bool:
    """Return True when *path* is an existing file, False on OS or path errors."""
    try:
        return path.is_file()
    except (OSError, ValueError):
        return False


def safe_is_dir(path: Path) -> bool:
    """Return True when *path* is an existing directory, False on OS or path errors."""
    try:
        return path.is_dir()
    except (OSError, ValueError):
        return False


def is_executable_file(path: Path) -> bool:
    """Return True when *path* is an existing file executable on POSIX."""
    if "\x00" in str(path):
        return False
    try:
        if not path.is_file():
            return False
        if os.name == "posix":  # pragma: only-on posix
            return os.access(path, os.X_OK)
    except (OSError, ValueError):
        return False
    return True


def is_valid_mb_contact(raw: object) -> bool:
    """Return True when *raw* matches ``lyrics_config._contact_in``'s rules."""
    text = raw.strip() if isinstance(raw, str) else ""
    return 0 < len(text) <= MAX_CONTACT_CHARS and set(text) <= _CONTACT_CHARS


def history_size_finding(
    state: Path, *, warn_bytes: int = HISTORY_WARN_BYTES
) -> tuple[Literal["warn", "fail"], str] | None:
    """Return ``(status, detail)`` when ``history.jsonl`` approaches or exceeds 256 MiB."""
    history = state / "history.jsonl"
    if not os.path.lexists(history):
        return None
    try:
        info = history.lstat()
    except OSError:
        return None
    if info.st_size > dk_history.MAX_HISTORY_BYTES:
        mb = info.st_size / (1024 * 1024)
        return "fail", f"{mb:.1f} MiB exceeds 256 MiB limit; use Trim history in Setup"
    if info.st_size >= warn_bytes:
        mb = info.st_size / (1024 * 1024)
        return (
            "warn",
            f"{mb:.1f} MiB is nearing the 256 MiB limit; consider Trim history in Setup",
        )
    return None


def _load_model_modules() -> tuple[
    object, object
]:  # pragma: no cover - live import seam
    """Add ``transcribe/src`` and ``sync/src`` and return ``(at_models, sy_models)``."""
    project_dir = Path(__file__).resolve().parents[2]
    for sub in ("transcribe", "sync"):
        src_dir = str(project_dir / sub / "src")
        if src_dir not in sys.path:
            sys.path.insert(0, src_dir)
    import at_models
    import sy_models

    return at_models, sy_models


def default_transcribe_problems() -> tuple[
    str, ...
]:  # pragma: no cover - live model probe seam
    """Check transcribe's default pinned models by existence, size, and SHA-256."""
    at_models, sy_models = _load_model_modules()
    home = home_dir(os.environ)
    model_dir = at_models.default_model_dir(sys.platform, os.environ, home)  # type: ignore[attr-defined]
    manifest = at_models.run_models(at_models.WHISPER_MODEL_NAME)  # type: ignore[attr-defined]
    return tuple(sy_models.model_problems(model_dir, manifest))  # type: ignore[attr-defined]


def default_large_model_problems() -> tuple[
    str, ...
]:  # pragma: no cover - live model probe seam
    """Check optional ``ggml-large-v3.bin`` only when it already exists on disk."""
    at_models, sy_models = _load_model_modules()
    home = home_dir(os.environ)
    model_dir = at_models.default_model_dir(sys.platform, os.environ, home)  # type: ignore[attr-defined]
    large_name = at_models.LARGE_MODEL_NAME  # type: ignore[attr-defined]
    if not os.path.lexists(model_dir / large_name):
        return ()
    entries = tuple(
        entry
        for entry in at_models.MANIFEST  # type: ignore[attr-defined]
        if entry.name == large_name
    )
    return tuple(sy_models.model_problems(model_dir, entries))  # type: ignore[attr-defined]


def default_sync_problems() -> tuple[
    str, ...
]:  # pragma: no cover - live model probe seam
    """Check sync's pinned models on disk by existence, size, and SHA-256."""
    _at_models, sy_models = _load_model_modules()
    home = home_dir(os.environ)
    model_dir = sy_models.default_model_dir(sys.platform, os.environ, home)  # type: ignore[attr-defined]
    return tuple(sy_models.model_problems(model_dir, sy_models.MANIFEST))  # type: ignore[attr-defined]
