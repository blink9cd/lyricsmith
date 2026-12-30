"""In-app preflight doctor check for the lyricsmith Dock app.

Checks Python runtime, core dependencies, ``config.toml`` syntax, permissions, and
``XDG_CONFIG_HOME`` alignment with the Dock Secret Entry Sheet, Genius and MusicBrainz
secrets, ``roles.json`` and sync's PyTorch environment, ``ffmpeg`` and ``whisper-cli``,
pinned transcribe (including size and SHA-256) and sync models, ``history.jsonl`` size,
the music library folder, and optional ``tag_refresh`` discovery.

Prints one human-readable line per check, the summary line matching
``lyricsmith.dock.json``'s ``doctor`` rule, and a schema-1 ``dock-record:`` JSON line
with inline remediation actions.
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

_READER_DIR = str(Path(__file__).resolve().parents[2] / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(entry for entry in sys.path if entry != _READER_DIR)]

import lyricsmith_project  # noqa: E402 - import follows the sys.path bootstrap above

lyricsmith_project.add_shared_libraries()

import dock_kit  # noqa: E402, F401 - puts dock_kit/src on sys.path
import dk_roles  # noqa: E402 - dock_kit module
import dk_spool  # noqa: E402 - dock_kit module
import ld_config_admin  # noqa: E402 - sibling src/ module
import ld_doctor_probes  # noqa: E402 - sibling src/ module
import ld_record  # noqa: E402 - sibling src/ module
import ld_tag_refresh  # noqa: E402 - sibling src/ module
import stdio_utf8  # noqa: E402 - import follows add_shared_libraries above

Status = Literal["ok", "warn", "fail"]

#: Core Python packages required for ``lyricsmith album``.
CORE_DEPENDENCIES: Final[tuple[str, ...]] = ld_config_admin.CORE_DEPENDENCIES
#: Environment variable that can also supply the Genius client access token.
GENIUS_TOKEN_ENV: Final = "GENIUS_ACCESS_TOKEN"
#: Permission bits that make a secrets file readable or writable by group or others.
_SHARED_PERM_BITS: Final = stat.S_IRGRP | stat.S_IROTH | stat.S_IWGRP | stat.S_IWOTH
#: Re-exported history warn threshold for tests and callers.
_HISTORY_WARN_BYTES: Final = ld_doctor_probes.HISTORY_WARN_BYTES


@dataclass(frozen=True)
class CheckResult:
    """One doctor preflight finding with an optional inline Dock remediation action."""

    status: Status
    name: str
    detail: str
    action: ld_record.ActionDict | None = None


@dataclass(frozen=True)
class DoctorSeams:
    """Injectable environment and probe seams for `run_doctor`."""

    environ: Mapping[str, str]
    find_spec: Callable[[str], object | None]
    which: Callable[[str], str | None]
    transcribe_model_problems: Callable[[], tuple[str, ...]]
    sync_model_problems: Callable[[], tuple[str, ...]]
    find_tag_refresh: Callable[[Path | None], list[str] | None]
    read_roles: Callable[[Path], Mapping[str, str]] = dk_roles.read_roles
    probe_sync_python: Callable[[str], tuple[str, ...]] = (
        ld_config_admin.probe_sync_interpreter
    )
    large_model_problems: Callable[[], tuple[str, ...]] = lambda: ()


def real_seams() -> DoctorSeams:  # pragma: no cover - live host seam
    """Return `DoctorSeams` wired to the live environment and filesystem."""
    return DoctorSeams(
        environ=os.environ,
        find_spec=importlib.util.find_spec,
        which=shutil.which,
        transcribe_model_problems=ld_doctor_probes.default_transcribe_problems,
        sync_model_problems=ld_doctor_probes.default_sync_problems,
        find_tag_refresh=ld_tag_refresh.find_tag_refresh,
        read_roles=dk_roles.read_roles,
        probe_sync_python=ld_config_admin.probe_sync_interpreter,
        large_model_problems=ld_doctor_probes.default_large_model_problems,
    )


_home_dir = ld_doctor_probes.home_dir
_default_library = ld_doctor_probes.default_library
_is_executable_file = ld_doctor_probes.is_executable_file


def _check_config_and_secrets(
    environ: Mapping[str, str],
) -> tuple[list[CheckResult], Path | None]:
    """Validate ``config.toml``, XDG alignment, permissions, and secret entries."""
    results: list[CheckResult] = []
    config_path = ld_tag_refresh.default_config_path(environ)
    home_config = _home_dir(environ) / ".config" / ld_tag_refresh.CONFIG_RELPATH
    if config_path != home_config:
        results.append(
            CheckResult(
                "warn",
                "config.toml location",
                f"XDG_CONFIG_HOME selects {config_path}, while Settings -> Secrets writes {home_config}",
                ld_record.reveal("Reveal config dir", str(config_path.parent)),
            )
        )
    document: Mapping[str, object] = {}
    try:
        loaded = ld_tag_refresh.read_regular_config(config_path)
    except OSError as error:
        results.append(
            CheckResult(
                "fail",
                "config.toml",
                f"{config_path} cannot be read ({type(error).__name__})",
                ld_record.run_global("Repair config", "repair-config"),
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
                    ld_record.run_global("Repair config", "repair-config"),
                )
            )
            return results, None
        results.append(
            CheckResult(
                "ok",
                "config.toml",
                f"readable at {config_path}",
                ld_record.reveal("Reveal", str(config_path)),
            )
        )
        if os.name == "posix" and (mode & _SHARED_PERM_BITS):  # pragma: only-on posix
            results.append(
                CheckResult(
                    "warn",
                    "config.toml permissions",
                    f"mode {mode:o} is accessible to other users; use Fix config mode in Setup to enforce 0600",
                    ld_record.run_global("Fix mode (0600)", "fix-config-permissions"),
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
                ld_record.open_secret("Set token", "genius_access_token"),
            )
        )

    mb_action = ld_record.open_secret("Set contact", "musicbrainz_contact")
    mb_table = document.get("musicbrainz")
    if mb_table is None or (
        isinstance(mb_table, Mapping) and "contact" not in mb_table
    ):
        results.append(
            CheckResult(
                "warn",
                "MusicBrainz contact",
                "not configured (optional; set in Settings -> Secrets)",
                mb_action,
            )
        )
    else:
        raw_contact = mb_table.get("contact") if isinstance(mb_table, Mapping) else None
        if ld_doctor_probes.is_valid_mb_contact(raw_contact):
            results.append(
                CheckResult("ok", "MusicBrainz contact", "configured in config.toml")
            )
        else:
            results.append(
                CheckResult(
                    "fail",
                    "MusicBrainz contact",
                    f"invalid in config.toml (must be 1-{ld_doctor_probes.MAX_CONTACT_CHARS} printable ASCII characters without parentheses)",
                    mb_action,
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


def _check_sync_env(seams: DoctorSeams, sync_python: Path | None) -> list[CheckResult]:
    """Validate ``roles.json``'s ``sync`` interpreter and its PyTorch stem stack."""
    state = dk_spool.state_dir("lyricsmith", _home_dir(seams.environ))
    open_sync = ld_record.open_settings("Set sync Python", "sync_python")
    try:
        roles = seams.read_roles(state)
    except dk_roles.RolesError as error:
        detail = f"roles.json is invalid ({error}); fix or remove it, then run Apply sync Python"
        reveal_roles = ld_record.reveal(
            "Reveal roles.json", str(state / dk_roles.ROLES_FILE)
        )
        return [CheckResult("fail", "sync interpreter", detail, reveal_roles)]
    sync_path = roles.get("sync")
    if not sync_path:
        action = (
            ld_record.run_global("Apply sync Python", "apply-sync-python")
            if sync_python is not None
            else open_sync
        )
        detail = "sync role not set in roles.json (configure Sync Python in Settings)"
        return [CheckResult("warn", "sync interpreter", detail, action)]
    results: list[CheckResult] = []
    sync_role_path = Path(sync_path)
    if not ld_doctor_probes.safe_is_file(sync_role_path):
        results.append(
            CheckResult(
                "warn",
                "sync interpreter",
                f"sync role points to missing file: {sync_path}",
                open_sync,
            )
        )
    elif not _is_executable_file(sync_role_path):  # pragma: only-on posix
        results.append(
            CheckResult(
                "warn",
                "sync interpreter",
                f"sync role is not executable: {sync_path}",
                open_sync,
            )
        )
    else:
        missing = seams.probe_sync_python(sync_path)
        if missing:
            results.append(
                CheckResult(
                    "warn",
                    "sync interpreter",
                    f"sync environment issue ({', '.join(missing)}) at {sync_path}",
                    open_sync,
                )
            )
        else:
            results.append(
                CheckResult("ok", "sync interpreter", f"ready at {sync_path}")
            )
    if sync_python is not None and str(sync_python.expanduser()) != sync_path:
        results.append(
            CheckResult(
                "warn",
                "sync interpreter setting",
                f"Settings specifies {sync_python.expanduser()}, which differs from roles.json ({sync_path}); run Apply sync Python to update",
                ld_record.run_global("Apply sync Python", "apply-sync-python"),
            )
        )
    return results


def _check_history_size(environ: Mapping[str, str]) -> list[CheckResult]:
    """Warn or fail when ``history.jsonl`` approaches or exceeds the 256 MiB cap."""
    state = dk_spool.state_dir("lyricsmith", _home_dir(environ))
    finding = ld_doctor_probes.history_size_finding(
        state, warn_bytes=_HISTORY_WARN_BYTES
    )
    if finding is None:
        return []
    status, detail = finding
    return [
        CheckResult(
            status,
            "history.jsonl",
            detail,
            ld_record.run_global("Trim history", "trim-history"),
        )
    ]


def _check_binaries_and_models(
    seams: DoctorSeams, whisper_cli: Path | None
) -> list[CheckResult]:
    """Check external binaries (``ffmpeg``, ``whisper-cli``) and pinned models."""
    results: list[CheckResult] = []
    ffmpeg_found = seams.which("ffmpeg")
    if ffmpeg_found:
        results.append(CheckResult("ok", "ffmpeg", ffmpeg_found))
    else:
        results.append(
            CheckResult(
                "warn", "ffmpeg", "not on PATH (needed for silence check and sync)"
            )
        )

    if whisper_cli is not None:
        resolved_whisper = whisper_cli.expanduser()
        if _is_executable_file(resolved_whisper):
            results.append(CheckResult("ok", "whisper-cli", str(resolved_whisper)))
        else:
            results.append(
                CheckResult(
                    "fail",
                    "whisper-cli",
                    f"configured path is missing or not executable: {resolved_whisper}",
                    ld_record.open_settings("Set whisper-cli path", "whisper_cli"),
                )
            )
    elif w_found := seams.which("whisper-cli"):
        results.append(CheckResult("ok", "whisper-cli", w_found))
    else:
        results.append(
            CheckResult(
                "warn",
                "whisper-cli",
                "not on PATH (needed for transcribe and sync vocal hearing)",
                ld_record.open_settings("Set whisper-cli path", "whisper_cli"),
            )
        )

    for label, problems in (
        ("transcribe models", seams.transcribe_model_problems()),
        ("sync models", seams.sync_model_problems()),
    ):
        if not problems:
            results.append(CheckResult("ok", label, "present and verified"))
        else:
            results.append(
                CheckResult(
                    "warn",
                    label,
                    f"{len(problems)} issue(s): {'; '.join(problems)} (use Setup models in Setup)",
                    ld_record.run_global("Setup models", "setup-models"),
                )
            )
    large_issues = seams.large_model_problems()
    if large_issues:
        results.append(
            CheckResult(
                "warn",
                "large-v3 model",
                "; ".join(large_issues),
                ld_record.run_global("Fetch large-v3", "fetch-large-model"),
            )
        )
    return results


def _record_item(result: CheckResult) -> ld_record.ItemDict:
    """Convert one `CheckResult` into a schema-1 record row."""
    return ld_record.make_item(
        result.name,
        result.status,
        badge=result.status,
        detail=result.detail,
        action=result.action,
    )


def run_doctor(
    *,
    library: Path | None = None,
    auto_tag_refresh: bool = False,
    whisper_cli: Path | None = None,
    tag_refresh_script: Path | None = None,
    sync_python: Path | None = None,
    seams: DoctorSeams | None = None,
    stream: TextIO | None = None,
) -> int:
    """Run all preflight checks, emit summary + ``dock-record:``, return 0 or 1."""
    active = real_seams() if seams is None else seams
    out = sys.stdout if stream is None else stream
    py_ver = (
        f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    )
    results: list[CheckResult] = [CheckResult("ok", "Python", py_ver)]
    results.extend(_check_dependencies(active))
    config_results, configured_script = _check_config_and_secrets(active.environ)
    results.extend(config_results)
    results.extend(_check_sync_env(active, sync_python))
    results.extend(_check_history_size(active.environ))
    results.extend(_check_binaries_and_models(active, whisper_cli))

    lib_path = (
        _default_library(active.environ) if library is None else library.expanduser()
    )
    if ld_doctor_probes.safe_is_dir(lib_path):
        results.append(
            CheckResult(
                "ok",
                "music library",
                str(lib_path),
                ld_record.reveal("Reveal", str(lib_path)),
            )
        )
    else:
        results.append(
            CheckResult(
                "fail",
                "music library",
                f"folder not found: {lib_path}",
                ld_record.open_settings("Choose library", "library_path"),
            )
        )

    tr_cfg = ld_tag_refresh.read_tag_refresh_config(active.environ)
    if ld_tag_refresh.should_auto_refresh(auto_tag_refresh, tr_cfg):
        chosen_script = (
            tag_refresh_script if tag_refresh_script is not None else configured_script
        )
        found_tr = active.find_tag_refresh(chosen_script)
        if found_tr:
            results.append(
                CheckResult("ok", "auto tag_refresh", f"ready ({found_tr[-1]})")
            )
        else:
            detail = (
                f"configured script is missing or unsafe: {chosen_script}"
                if chosen_script is not None
                else "enabled, but tag_refresh was not found in config.toml or on PATH"
            )
            results.append(
                CheckResult(
                    "warn",
                    "auto tag_refresh",
                    detail,
                    ld_record.open_settings("Set tag_refresh", "tag_refresh_script"),
                )
            )

    for item in results:
        safe_detail = stdio_utf8.printable(stdio_utf8.spell_unsafe(item.detail))
        print(f"{item.status:<4}  {item.name}: {safe_detail}", file=out, flush=True)
    ok_count = sum(1 for item in results if item.status == "ok")
    warn_count = sum(1 for item in results if item.status == "warn")
    fail_count = sum(1 for item in results if item.status == "fail")
    summary = f"doctor: {ok_count} ok · {warn_count} warn · {fail_count} fail"
    print(summary, file=out, flush=True)
    record_items = [_record_item(item) for item in results]
    print(
        ld_record.format_record("Doctor", summary, record_items), file=out, flush=True
    )
    return 1 if fail_count else 0
