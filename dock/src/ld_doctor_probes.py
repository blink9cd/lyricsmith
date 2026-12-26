"""Live model probe helpers for ``ld_doctor``.

Checks default transcribe and sync pinned models using ``sy_models.model_problems``
(existence, size, and SHA-256) and checks optional ``ggml-large-v3.bin`` only when it is
already present on disk.

Entry point assumptions: called only on live host probes; unit tests inject seams.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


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
    model_dir = at_models.default_model_dir(sys.platform, os.environ, Path.home())  # type: ignore[attr-defined]
    manifest = at_models.run_models(at_models.WHISPER_MODEL_NAME)  # type: ignore[attr-defined]
    return tuple(sy_models.model_problems(model_dir, manifest))  # type: ignore[attr-defined]


def default_large_model_problems() -> tuple[
    str, ...
]:  # pragma: no cover - live model probe seam
    """Check optional ``ggml-large-v3.bin`` only when it already exists on disk."""
    at_models, sy_models = _load_model_modules()
    model_dir = at_models.default_model_dir(sys.platform, os.environ, Path.home())  # type: ignore[attr-defined]
    large_name = at_models.LARGE_MODEL_NAME  # type: ignore[attr-defined]
    if not (model_dir / large_name).exists():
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
    model_dir = sy_models.default_model_dir(sys.platform, os.environ, Path.home())  # type: ignore[attr-defined]
    return tuple(sy_models.model_problems(model_dir, sy_models.MANIFEST))  # type: ignore[attr-defined]
