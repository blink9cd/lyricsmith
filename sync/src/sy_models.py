"""The pinned models this tool reads, the folder they live in, and the check before a run.

The fetch itself is the transcribe tool's (`at_models.fetch_models`): a download into a
temporary file beside the target, hashed as it is written and kept only when its size and
SHA-256 match. A run never downloads; it checks every file here first.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

import sy_located  # noqa: F401 - puts the other tools and libraries on sys.path
import at_models
from at_models import ModelFile
from lyricsmith_stems import DEMUCS_FILES
from sy_types import (
    DEMUCS_BAG as DEMUCS_BAG,
    DEMUCS_WEIGHTS as DEMUCS_WEIGHTS,
    WAV2VEC2_FILE,
)

#: This tool's folder inside lyricsmith's model folder.
SUBFOLDER: Final = "sync"
MANIFEST: Final[tuple[ModelFile, ...]] = (
    ModelFile(
        WAV2VEC2_FILE,
        f"https://download.pytorch.org/torchaudio/models/{WAV2VEC2_FILE}",
        377664473,
        "488fd4f16de84438ffc945334278c1b9fb9b7159a806c1080b16111a958c945d",
    ),
    *(ModelFile(f.name, f.url, f.size, f.sha256) for f in DEMUCS_FILES),
)


def default_model_dir(platform: str, env: Mapping[str, str], home: Path) -> Path:
    """This tool's model folder: lyricsmith's per-user model folder, then ``sync``."""
    return at_models.default_model_dir(platform, env, home) / SUBFOLDER


def model_problems(
    model_dir: Path, manifest: Sequence[ModelFile] = MANIFEST
) -> list[str]:
    """Each model missing from *model_dir*, or not matching its pinned size and digest."""
    problems = []
    for pinned in manifest:
        path = model_dir / pinned.name
        if not path.is_file():
            problems.append(f"missing model {pinned.name}")
            continue
        try:
            matches = (
                path.stat().st_size == pinned.size
                and at_models.file_digest(path) == pinned.sha256
            )
        except OSError as exc:
            problems.append(f"could not read model {pinned.name}: {exc}")
            continue
        if not matches:
            problems.append(f"model {pinned.name} does not match its pinned digest")
    return problems
