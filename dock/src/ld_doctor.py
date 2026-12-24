"""In-app preflight doctor check for the lyricsmith Dock app.

Checks Python runtime, core dependencies, ``~/.config/lyricsmith/config.toml`` syntax and
permissions, Genius and MusicBrainz secret configuration, ``ffmpeg`` and ``whisper-cli``,
pinned transcribe and sync models, the configured music library folder, and optional
``tag_refresh`` discovery. Prints one status line per check and closes with a summary
line matching ``lyricsmith.dock.json``'s ``doctor`` rule:

    doctor: <ok> ok · <warn> warn · <fail> fail

Entry point assumptions: importable alone; all external probes pass through `DoctorSeams`
so tests exercise every branch deterministically without touching the real host.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import stat
import sys
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, TextIO

import ld_tag_refresh

Status = Literal["ok", "warn", "fail"]

#: Core Python packages required for ``lyricsmith album``.
CORE_DEPENDENCIES: Final[tuple[str, ...]] = (
    "mutagen",
    "requests",
    "urllib3",
    "lyricsgenius",
)
#: Environment variable that can also supply the Genius client access token.
GENIUS_TOKEN_ENV: Final = "GENIUS_ACCESS_TOKEN"
#: Permission bits that make a secrets file readable or writable by group or others.
_SHARED_PERM_BITS: Final = stat.S_IRGRP | stat.S_IROTH | stat.S_IWGRP | stat.S_IWOTH
#: Default music library location matching ``library_walk.DEFAULT_LIBRARY``.
_DEFAULT_LIBRARY_RELPATH: Final = Path("Music") / "Albums"


@dataclass(frozen=True)
class CheckResult:
    """One doctor preflight finding."""

    status: Status
    name: str
    detail: str


@dataclass(frozen=True)
class DoctorSeams:
    """Injectable environment and probe seams for `run_doctor`."""

    environ: Mapping[str, str]
    find_spec: Callable[[str], object | None]
    which: Callable[[str], str | None]
    transcribe_model_problems: Callable[[], tuple[str, ...]]
    sync_model_problems: Callable[[], tuple[str, ...]]
    find_tag_refresh: Callable[[Path | None], list[str] | None]


def _default_transcribe_problems() -> tuple[
    str, ...
]:  # pragma: no cover - live model probe seam
    """Check transcribe's pinned models on disk."""
    project_dir = Path(__file__).resolve().parents[2]
    src_dir = str(project_dir / "transcribe" / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    import at_models

    model_dir = at_models.default_model_dir(sys.platform, os.environ, Path.home())
    problems: list[str] = []
    for entry in at_models.run_models(at_models.WHISPER_MODEL_NAME):
        if not (model_dir / entry.name).is_file():
            problems.append(f"{entry.name} missing in {model_dir}")
    return tuple(problems)


def _default_sync_problems() -> tuple[
    str, ...
]:  # pragma: no cover - live model probe seam
    """Check sync's pinned models on disk."""
    project_dir = Path(__file__).resolve().parents[2]
    for sub in ("transcribe", "sync"):
        src_dir = str(project_dir / sub / "src")
        if src_dir not in sys.path:
            sys.path.insert(0, src_dir)
    import sy_models

    model_dir = sy_models.default_model_dir(sys.platform, os.environ, Path.home())
    return tuple(sy_models.model_problems(model_dir, sy_models.MANIFEST))


def real_seams() -> DoctorSeams:  # pragma: no cover - live host seam
    """Return `DoctorSeams` wired to the live environment and filesystem."""
    return DoctorSeams(
        environ=os.environ,
        find_spec=importlib.util.find_spec,
        which=shutil.which,
        transcribe_model_problems=_default_transcribe_problems,
        sync_model_problems=_default_sync_problems,
        find_tag_refresh=ld_tag_refresh.find_tag_refresh,
    )


def _default_library(environ: Mapping[str, str]) -> Path:
    """Resolve the default Music library folder under *environ*'s ``HOME``."""
    home = environ.get("HOME")
    base = Path(home) if home else Path.home()
    return base / _DEFAULT_LIBRARY_RELPATH


def _check_config_and_secrets(
    environ: Mapping[str, str],
) -> tuple[list[CheckResult], Path | None]:
    """Validate ``config.toml``, its permissions, Genius token, and MusicBrainz contact."""
    results: list[CheckResult] = []
    config_path = ld_tag_refresh.default_config_path(environ)
    document: Mapping[str, object] = {}
    try:
        loaded = ld_tag_refresh.read_regular_config(config_path)
    except OSError as error:
        results.append(
            CheckResult(
                "fail",
                "config.toml",
                f"{config_path} cannot be read ({type(error).__name__})",
            )
        )
        return results, None
    if loaded is not None:
        data, mode = loaded
        try:
            document = tomllib.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
            results.append(
                CheckResult(
                    "fail",
                    "config.toml",
                    f"{config_path} cannot be parsed ({type(error).__name__})",
                )
            )
            return results, None
        results.append(CheckResult("ok", "config.toml", f"readable at {config_path}"))
        if os.name == "posix" and (mode & _SHARED_PERM_BITS):
            results.append(
                CheckResult(
                    "warn",
                    "config.toml permissions",
                    f"mode {mode:o} is accessible to other users; re-save in Settings to enforce 0600",
                )
            )
    else:
        results.append(
            CheckResult(
                "ok",
                "config.toml",
                "not created yet (optional; configure secrets in Settings)",
            )
        )

    genius_table = document.get("genius")
    genius_in_file = (
        isinstance(genius_table, Mapping)
        and isinstance(genius_table.get("access_token"), str)
        and bool(genius_table["access_token"].strip())
    )
    if environ.get(GENIUS_TOKEN_ENV, "").strip():
        results.append(
            CheckResult("ok", "Genius API access token", f"set via {GENIUS_TOKEN_ENV}")
        )
    elif genius_in_file:
        results.append(
            CheckResult("ok", "Genius API access token", "configured in config.toml")
        )
    else:
        results.append(
            CheckResult(
                "warn",
                "Genius API access token",
                "not configured (optional; set in Settings -> Secrets)",
            )
        )

    mb_table = document.get("musicbrainz")
    mb_contact = mb_table.get("contact") if isinstance(mb_table, Mapping) else None
    if isinstance(mb_contact, str) and mb_contact.strip():
        results.append(
            CheckResult("ok", "MusicBrainz contact", "configured in config.toml")
        )
    else:
        results.append(
            CheckResult(
                "warn",
                "MusicBrainz contact",
                "not configured (optional; set in Settings -> Secrets)",
            )
        )

    tr_cfg = ld_tag_refresh.read_tag_refresh_config(environ)
    return results, tr_cfg.script


def _check_dependencies(seams: DoctorSeams) -> list[CheckResult]:
    """Check each required core Python dependency."""
    results: list[CheckResult] = []
    for package in CORE_DEPENDENCIES:
        if seams.find_spec(package) is not None:
            results.append(CheckResult("ok", f"package {package}", "installed"))
        else:
            results.append(
                CheckResult(
                    "fail", f"package {package}", "missing from this Python environment"
                )
            )
    return results


def _check_binaries_and_models(seams: DoctorSeams) -> list[CheckResult]:
    """Check external binaries (``ffmpeg``, ``whisper-cli``) and pinned models."""
    results: list[CheckResult] = []
    for binary, purpose in (
        ("ffmpeg", "silence check and sync"),
        ("whisper-cli", "transcribe and sync vocal hearing"),
    ):
        found = seams.which(binary)
        if found:
            results.append(CheckResult("ok", binary, found))
        else:
            results.append(
                CheckResult("warn", binary, f"not on PATH (needed for {purpose})")
            )

    for label, problems in (
        ("transcribe models", seams.transcribe_model_problems()),
        ("sync models", seams.sync_model_problems()),
    ):
        if not problems:
            results.append(CheckResult("ok", label, "present"))
        else:
            results.append(
                CheckResult(
                    "warn",
                    label,
                    f"{len(problems)} missing (run Setup models in the toolbar)",
                )
            )
    return results


def run_doctor(
    *,
    library: Path | None = None,
    auto_tag_refresh: bool = False,
    seams: DoctorSeams | None = None,
    stream: TextIO | None = None,
) -> int:
    """Run all preflight checks, print findings and summary to *stream*, return 0 or 1."""
    active = real_seams() if seams is None else seams
    out = sys.stdout if stream is None else stream
    results: list[CheckResult] = [
        CheckResult(
            "ok",
            "Python",
            f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        )
    ]
    results.extend(_check_dependencies(active))
    config_results, configured_script = _check_config_and_secrets(active.environ)
    results.extend(config_results)
    results.extend(_check_binaries_and_models(active))

    lib_path = (
        _default_library(active.environ) if library is None else library.expanduser()
    )
    if lib_path.is_dir():
        results.append(CheckResult("ok", "music library", str(lib_path)))
    else:
        results.append(
            CheckResult("fail", "music library", f"folder not found: {lib_path}")
        )

    tr_cfg = ld_tag_refresh.read_tag_refresh_config(active.environ)
    if ld_tag_refresh.should_auto_refresh(auto_tag_refresh, tr_cfg):
        found_tr = active.find_tag_refresh(configured_script)
        if found_tr:
            results.append(
                CheckResult("ok", "auto tag_refresh", f"ready ({found_tr[-1]})")
            )
        else:
            results.append(
                CheckResult(
                    "warn",
                    "auto tag_refresh",
                    "enabled, but tag_refresh was not found on PATH or beside this project",
                )
            )

    for item in results:
        print(f"{item.status:<4}  {item.name}: {item.detail}", file=out, flush=True)

    ok_count = sum(1 for item in results if item.status == "ok")
    warn_count = sum(1 for item in results if item.status == "warn")
    fail_count = sum(1 for item in results if item.status == "fail")
    print(
        f"doctor: {ok_count} ok · {warn_count} warn · {fail_count} fail",
        file=out,
        flush=True,
    )
    return 1 if fail_count else 0
