"""Argv builders for ``lyricsmith.py`` item actions dispatched from the Dock app.

Pure helpers imported and re-exported by ``ld_dispatch`` so every tool mode receives
only the options it accepts.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Final

import dk_roles
import dk_spool
import ld_doctor_probes

#: The project's main CLI dispatcher.
LYRICSMITH_SCRIPT: Final = Path(__file__).resolve().parents[2] / "lyricsmith.py"
#: Item-scoped sync dispatch modes accepted under ``--dispatch``.
SYNC_MODES: Final = ("sync", "words")
#: File suffixes treated as a single track rather than an album folder.
_TRACK_SUFFIXES: Final = frozenset({".mp3", ".flac", ".m4a", ".ogg", ".opus"})
#: Audio extensions passed to ``lyricsmith sync`` and ``transcribe``.
_AUDIO_EXTENSIONS: Final = "mp3,flac,m4a,ogg,opus"
#: Provider opt-out attributes mapped to CLI flags.
_SKIP_FLAGS: Final[tuple[tuple[str, str], ...]] = (
    ("no_genius", "--no-genius"),
    ("no_netease", "--no-netease"),
    ("no_bandcamp", "--no-bandcamp"),
    ("no_youtube_music", "--no-youtube-music"),
    ("no_tekstowo", "--no-tekstowo"),
)


def is_track_item(item: Path) -> bool:
    """Whether *item* names a single track file rather than an album folder."""
    if ld_doctor_probes.safe_is_dir(item):
        return False
    return ld_doctor_probes.safe_is_file(item) or item.suffix.lower() in _TRACK_SUFFIXES


def skip_flags(parsed: argparse.Namespace) -> tuple[str, ...]:
    """Return provider opt-out CLI flags enabled on *parsed*."""
    return tuple(flag for attr, flag in _SKIP_FLAGS if getattr(parsed, attr, False))


def resolve_sync_python() -> str | None:
    """Resolve the sync Python interpreter from ``roles.json``."""
    home = os.environ.get("HOME")
    base = Path(home) if home else Path.home()
    state = dk_spool.state_dir("lyricsmith", base)
    try:
        return dk_roles.read_roles(state).get("sync")
    except dk_roles.RolesError:
        return None


#: Settings flags not supported by ``rescan`` mode.
_RESCAN_UNSUPPORTED_FLAGS: Final[tuple[tuple[str, str], ...]] = (
    ("offline", "--offline"),
    ("only_providers", "--only-providers"),
    ("fresh", "--fresh"),
    ("refetch_untimed", "--refetch-untimed"),
    ("refetch_implausible", "--refetch-implausible"),
)


def validate_settings(parsed: argparse.Namespace) -> str | None:
    """Return an error message when conflicting Settings options are active."""
    mode = parsed.dispatch
    if mode in SYNC_MODES and parsed.heard_dir and not parsed.by_hand_list:
        return (
            "error: --heard-dir requires --by-hand-list "
            "(set By-hand skip list in Settings)"
        )
    if mode == "rescan":
        for attr, flag in _RESCAN_UNSUPPORTED_FLAGS:
            if getattr(parsed, attr, False):
                return f"error: {flag} is not supported by rescan"
    if mode in ("run", "sweep", "compare"):
        if parsed.offline and parsed.refetch_untimed:
            return "error: --offline cannot be combined with --refetch-untimed"
        if parsed.offline and parsed.refetch_implausible:
            return "error: --offline cannot be combined with --refetch-implausible"
    if mode in ("run", "compare"):
        if parsed.offline and parsed.fresh:
            return "error: --offline cannot be combined with --fresh"
        if parsed.offline and parsed.only_providers:
            return "error: --offline cannot be combined with --only-providers"
        if parsed.fresh and parsed.refetch_untimed:
            return "error: --fresh cannot be combined with --refetch-untimed"
        if parsed.fresh and parsed.refetch_implausible:
            return "error: --fresh cannot be combined with --refetch-implausible"
        if parsed.only_providers and skip_flags(parsed):
            return (
                "error: --only-providers cannot be combined with Skip provider switches"
            )
    return None


def _append_option(argv: list[str], flag: str, value: str) -> None:
    """Append ``flag`` and ``value`` after rejecting leading ``-`` option values."""
    if value.startswith("-"):
        raise ValueError(f"invalid value for {flag}: {value!r}")
    argv.extend([flag, value])


def _validate_whisper_model_name(name: str) -> str:
    """Validate *name* is a bare filename with no path separators, NULs, colons, or ``..``."""
    if (
        not name.strip()
        or "\x00" in name
        or ":" in name
        or "/" in name
        or "\\" in name
        or ".." in name
        or name == "."
    ):
        raise ValueError(f"invalid value for --whisper-model: {name!r}")
    return name


def album_argv(
    mode: str,
    item: Path,
    *,
    python: str = sys.executable,
    script: Path = LYRICSMITH_SCRIPT,
    changed_list: Path | None = None,
    parsed: argparse.Namespace | None = None,
) -> list[str]:
    """Build the ``lyricsmith.py album`` argv for *mode* on *item* (folder or track)."""
    album_modes = (
        "run",
        "undo",
        "accept",
        "accept-preview",
        "strip",
        "prune",
        "check",
        "compare",
    )
    if mode not in album_modes:
        raise ValueError(f"unsupported album dispatch mode: {mode}")
    cli_mode = "accept" if mode == "accept-preview" else mode
    single_track = is_track_item(item)
    album = item.parent if single_track else item
    argv = [python, str(script), "album", "--album", str(album)]
    if single_track and cli_mode in ("run", "undo", "strip", "check", "compare"):
        argv.extend(["--track", str(item)])
    argv.extend(["--mode", cli_mode])
    if mode == "run":
        argv.append("--progress-lines")
    elif mode == "accept":
        argv.append("--apply")
    if parsed is not None:
        if cli_mode in ("run", "compare"):
            argv.extend(skip_flags(parsed))
            if parsed.only_providers:
                _append_option(argv, "--only-providers", parsed.only_providers)
            if parsed.lang:
                _append_option(argv, "--lang", parsed.lang)
        if cli_mode == "run":
            if parsed.offline:
                argv.append("--offline")
            if parsed.fresh:
                argv.append("--fresh")
            if parsed.refetch_untimed:
                argv.append("--refetch-untimed")
            if parsed.refetch_implausible:
                argv.append("--refetch-implausible")
    if changed_list is not None and cli_mode in ("run", "undo", "strip"):
        argv.extend(["--changed-list", str(changed_list)])
    return argv


def sync_argv(
    mode: str,
    item: Path,
    *,
    python: str = sys.executable,
    script: Path = LYRICSMITH_SCRIPT,
    changed_list: Path | None = None,
    parsed: argparse.Namespace | None = None,
) -> list[str]:
    """Build the ``lyricsmith.py sync`` argv for ``sync`` or ``words`` on *item*."""
    if mode not in SYNC_MODES:
        raise ValueError(f"unsupported sync dispatch mode: {mode}")
    argv = [
        python,
        str(script),
        "sync",
        "--path",
        str(item),
        "--mode",
        "run",
        "--extensions",
        _AUDIO_EXTENSIONS,
        "--embed",
    ]
    if mode == "words":
        argv.append("--word-times")
    if parsed is not None:
        if parsed.sync_overwrite:
            argv.append("--overwrite")
        if parsed.by_hand_list:
            _append_option(argv, "--by-hand-list", str(parsed.by_hand_list))
        if parsed.heard_dir:
            _append_option(argv, "--heard-dir", str(parsed.heard_dir))
        if parsed.whisper_cli:
            _append_option(argv, "--whisper-cli", str(parsed.whisper_cli))
    argv.extend(["--progress-lines", "--record"])
    if changed_list is not None:
        argv.extend(["--changed-list", str(changed_list)])
    return argv


def default_whisper_model_dir() -> Path:  # pragma: no cover - live model path lookup
    """Resolve transcribe's per-user model folder."""
    src_dir = str(Path(__file__).resolve().parents[2] / "transcribe" / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    import at_models

    return at_models.default_model_dir(
        sys.platform, os.environ, ld_doctor_probes.home_dir(os.environ)
    )


def transcribe_argv(
    item: Path,
    *,
    python: str = sys.executable,
    script: Path = LYRICSMITH_SCRIPT,
    changed_list: Path | None = None,
    parsed: argparse.Namespace | None = None,
    model_dir_fn: object | None = None,
) -> list[str]:
    """Build the ``lyricsmith.py transcribe`` argv for *item*."""
    argv = [
        python,
        str(script),
        "transcribe",
        "--mode",
        "transcribe",
        "--path",
        str(item),
        "--extensions",
        _AUDIO_EXTENSIONS,
        "--embed",
    ]
    if parsed is not None:
        if parsed.language:
            _append_option(argv, "--language", parsed.language)
        if parsed.whisper_cli:
            _append_option(argv, "--whisper-cli", str(parsed.whisper_cli))
        if parsed.whisper_model:
            model_name = _validate_whisper_model_name(str(parsed.whisper_model))
            lookup = default_whisper_model_dir if model_dir_fn is None else model_dir_fn
            model_dir = lookup()  # type: ignore[operator]
            argv.extend(["--model", str(model_dir / model_name)])
        if parsed.vocals:
            argv.append("--vocals")
    if changed_list is not None:
        argv.extend(["--changed-list", str(changed_list)])
    return argv
