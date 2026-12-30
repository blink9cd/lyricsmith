"""Parent-side helpers for `transcribe --vocals`: setup checks, bounds, and child run.

Full-mix runs never call anything here, and importing this module never imports PyTorch.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import at_located  # noqa: F401 - puts shared libraries on sys.path
import album_kit  # noqa: F401 - puts album_kit/src on sys.path
import ak_summary
import at_engine
import at_models
import bounded_run
import lyricsmith_stems
from at_types import ENGINE_STEM, TEMP_PREFIX, TXT_SUFFIX
from lyricsmith_stems import (
    CAP_FRACTION,
    CHILD_BASE_S,
    CHILD_MEMORY_BASE,
    CHILD_MEMORY_PER_SECOND,
    DEMUCS_FILES,
    MAX_TRACK_S,
    REQUIRED_STEM_MODULES,
    SEPARATE_PER_SECOND,
)

CHILD: Final = Path(__file__).resolve().with_name("at_vocals_child.py")
STEM_WAV: Final = "vocals.wav"
FFMPEG: Final = "ffmpeg"
SYNC_SUBFOLDER: Final = "sync"
SYNC_REQUIREMENTS: Final = (
    Path(__file__).resolve().parents[2] / "sync" / "requirements-sync.txt"
)
SYNC_VENV_HINT: Final = "~/.local/share/lyricsmith/venv-sync/bin/python"


@dataclass(frozen=True)
class SeparateRun:
    """One vocal-separation child call's result."""

    ok: bool
    wav: Path
    detail: tuple[str, ...] = ()


def separate_timeout(seconds: float | None = None) -> float:
    """Time bound for separating *seconds* of audio (worst case `MAX_TRACK_S` if None)."""
    length = MAX_TRACK_S if seconds is None else min(seconds, MAX_TRACK_S)
    return CHILD_BASE_S + SEPARATE_PER_SECOND * length


def separate_memory_limit(
    seconds: float | None = None, *, physical: int | None = None
) -> int:
    """Memory bound in bytes for separating *seconds* of audio, capped at `CAP_FRACTION`."""
    length = MAX_TRACK_S if seconds is None else min(seconds, MAX_TRACK_S)
    formula = int(CHILD_MEMORY_BASE + CHILD_MEMORY_PER_SECOND * length)
    machine = lyricsmith_stems.physical_memory() if physical is None else physical
    return formula if machine is None else min(formula, int(machine * CAP_FRACTION))


def _sync_prog(words: Sequence[str]) -> tuple[str, ...]:
    """The sync tool's command words matching *words*."""
    return ("sync.py",) if len(words) < 2 else (*words[:-1], "sync")


def demucs_model_problems(model_dir: Path) -> list[str]:
    """Each pinned htdemucs file missing from *model_dir* or failing its digest check."""
    problems: list[str] = []
    for pinned in DEMUCS_FILES:
        path = model_dir / pinned.name
        try:
            is_file = path.is_file()
            matches = (
                is_file
                and path.stat().st_size == pinned.size
                and at_models.file_digest(path) == pinned.sha256
            )
        except OSError as error:
            problems.append(f"model {pinned.name} cannot be read: {error}")
            continue
        if not is_file:
            problems.append(f"missing model {pinned.name}")
        elif not matches:
            problems.append(f"model {pinned.name} does not match its pinned digest")
    return problems


def vocals_setup(
    sync_model_dir: Path,
    *,
    prog: Sequence[str],
    find_spec: Callable[[str], object | None],
    which: Callable[[str], str | None],
) -> tuple[list[str], list[str]]:
    """Setup lines and problems for `--vocals`: sync stack, ffmpeg, and htdemucs models."""
    lines: list[str] = []
    problems: list[str] = []
    missing = [name for name in REQUIRED_STEM_MODULES if find_spec(name) is None]
    if missing:
        lines.append(f"{'sync stack':<12} missing ({', '.join(missing)})")
        install = ak_summary.quote_command(
            ["pip", "install", "-r", str(SYNC_REQUIREMENTS)]
        )
        problems.append(
            f"the sync install is missing {', '.join(missing)}: run transcribe with "
            f"sync's interpreter (for example {SYNC_VENV_HINT}), or install with {install}"
        )
    else:
        lines.append(f"{'sync stack':<12} present")
    ffmpeg = which(FFMPEG)
    if ffmpeg is None:
        lines.append(f"{'ffmpeg':<12} not found")
        problems.append("ffmpeg is not on PATH")
    else:
        lines.append(f"{'ffmpeg':<12} {ffmpeg}")
    models = demucs_model_problems(sync_model_dir)
    if models:
        lines.append(f"{'stem models':<12} {sync_model_dir} (incomplete)")
        fetch = ak_summary.quote_command(
            [
                *_sync_prog(prog),
                "--mode",
                "fetch-models",
                "--model-dir",
                str(sync_model_dir),
            ]
        )
        problems += [*models, f"fetch them: {fetch}"]
    else:
        lines.append(f"{'stem models':<12} {sync_model_dir} (present)")
    return lines, problems


def separate_one(
    audio: Path,
    sync_model_dir: Path,
    workdir: Path,
    *,
    run: at_engine.Runner,
    python: str = sys.executable,
) -> SeparateRun:
    """Run the bounded vocal-separation child into a private folder inside *workdir*."""
    stem_dir = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=workdir))
    out_wav = stem_dir / STEM_WAV
    argv = [
        python,
        str(CHILD),
        "--audio",
        str(audio),
        "--model-dir",
        str(sync_model_dir),
        "--out",
        str(out_wav),
    ]
    timeout = separate_timeout()
    memory = separate_memory_limit()
    try:
        done = run(argv, timeout=timeout, memory_limit=memory)
    except subprocess.TimeoutExpired as expired:
        return SeparateRun(
            False,
            out_wav,
            (
                f"vocal separation timed out after {timeout:g} s",
                *at_engine.stderr_tail(at_engine._decoded(expired.stderr)),
            ),
        )
    except (bounded_run.MemoryLimitExceeded, bounded_run.MemoryWatchFailed) as error:
        return SeparateRun(
            False,
            out_wav,
            (
                at_engine.memory_failure("vocal separation", error),
                *at_engine.stderr_tail(at_engine._decoded(error.stderr)),
            ),
        )
    except OSError as error:
        return SeparateRun(
            False, out_wav, (f"vocal separation could not start: {error}",)
        )
    if done.returncode != 0:
        return SeparateRun(
            False,
            out_wav,
            (
                f"vocal separation exited {done.returncode}",
                *at_engine.stderr_tail(done.stderr),
            ),
        )
    if not out_wav.is_file():
        return SeparateRun(
            False,
            out_wav,
            (
                "vocal separation left no vocal stem",
                *at_engine.stderr_tail(done.stderr),
            ),
        )
    return SeparateRun(True, out_wav)


def txt_word_count(workdir: Path) -> int:
    """Whitespace-separated word count of whisper-cli's plain transcript in *workdir*."""
    txt = workdir / f"{ENGINE_STEM}{TXT_SUFFIX}"
    if not txt.is_file():
        return 0
    return len(txt.read_text(encoding="utf-8", errors="replace").split())
