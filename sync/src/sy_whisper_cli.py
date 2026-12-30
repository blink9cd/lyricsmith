"""Locate ``whisper-cli`` and validate whisper hearing prerequisites for ``sync``."""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Callable

import sy_located  # noqa: F401 - puts the other tools and libraries on sys.path
import ak_summary
import at_engine
import at_models
import sy_models
from sy_types import Options

#: The program the child hears the vocals with, found on PATH when unconfigured.
WHISPER_CLI = "whisper-cli"
#: The transcribe tool's folder, whose name is its dispatcher command.
TRANSCRIBE_DIR = Path(at_engine.__file__).resolve().parents[1]


def find_whisper_cli(
    which: Callable[[str], str | None], configured: Path | None = None
) -> Path | None:
    """Return *configured* when it is an existing file, else ``whisper-cli`` on PATH."""
    if configured is not None:
        if not configured.is_file():
            return None
        if os.name == "posix" and not os.access(  # pragma: only-on posix
            configured, os.X_OK
        ):
            return None
        return configured.absolute()
    found = which(WHISPER_CLI)
    return None if found is None else Path(found).absolute()


def transcribe_prog(prog: Sequence[str]) -> tuple[str, ...]:
    """The transcribe tool's words: ``<dispatcher> transcribe``, else its file name."""
    name = TRANSCRIBE_DIR.name
    return (f"{name}.py",) if len(prog) < 2 else (*prog[:-1], name)


def whisper_problems(
    options: Options, whisper_cli: Path | None, prog: Sequence[str]
) -> list[str]:
    """Why the child could not hear the vocals: no whisper-cli, or a whisper model."""
    problems = []
    if whisper_cli is None:
        problems.append(
            f"--whisper-cli not found: {options.whisper_cli}"
            if options.whisper_cli is not None
            else f"{WHISPER_CLI} is not on PATH: brew install whisper.cpp"
        )
    hears_with = options.whisper_model or at_models.WHISPER_MODEL_NAME
    models = sy_models.model_problems(
        options.whisper_model_dir, at_models.run_models(hears_with)
    )
    if models:
        words = [
            *transcribe_prog(prog),
            "--mode",
            "fetch-models",
            "--model-dir",
            str(options.whisper_model_dir),
        ]
        if hears_with != at_models.WHISPER_MODEL_NAME:
            words += ["--whisper-model", hears_with]
        problems += [*models, f"fetch them: {ak_summary.quote_command(words)}"]
    return problems
