"""In-app config, ``roles.json``, and ``history.jsonl`` maintenance for lyricsmith Dock.

Provides terminal-free recovery and configuration actions invoked through ``dock.py``'s
global toolbar commands; TOML section updates and ``run_apply_config_settings`` live in
``ld_config_toml`` and are re-exported here.
"""

from __future__ import annotations

import json
import os
import secrets
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Final, TextIO

_READER_DIR = str(Path(__file__).resolve().parents[2] / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(entry for entry in sys.path if entry != _READER_DIR)]

import lyricsmith_project  # noqa: E402 - import follows the sys.path bootstrap above

lyricsmith_project.add_shared_libraries()

import atomic_write  # noqa: E402 - shared library
import bounded_run  # noqa: E402 - shared library
import dock_kit  # noqa: E402, F401 - puts dock_kit/src on sys.path
import dk_roles  # noqa: E402 - dock_kit module
import dk_spool  # noqa: E402 - dock_kit module
import ld_config_toml  # noqa: E402 - sibling module
import ld_doctor_probes  # noqa: E402 - sibling module
import ld_record  # noqa: E402 - sibling module
import ld_tag_refresh  # noqa: E402 - sibling module
import run_lock  # noqa: E402 - shared library
from lyricsmith_stems import REQUIRED_STEM_MODULES  # noqa: E402 - shared module

# Re-export TOML config helpers so callers import a single maintenance module.
PRIVATE_FILE_MODE: Final = ld_config_toml.PRIVATE_FILE_MODE
update_toml_section = ld_config_toml.update_toml_section
run_apply_config_settings = ld_config_toml.run_apply_config_settings

#: Core Python packages required for ``lyricsmith album``.
CORE_DEPENDENCIES: Final[tuple[str, ...]] = (
    "mutagen",
    "requests",
    "urllib3",
    "lyricsgenius",
)
#: Core project modules also required inside a dedicated sync Python environment.
REQUIRED_SYNC_MODULES: Final[tuple[str, ...]] = (
    *REQUIRED_STEM_MODULES,
    *CORE_DEPENDENCIES,
)
#: Directory permission enforced when creating missing private parent folders.
PRIVATE_DIR_MODE: Final = 0o700
#: Timeout for probing a candidate sync Python interpreter.
PROBE_TIMEOUT_S: Final = 30.0
#: Wait timeout for ``history.lock`` matching ``dk_history.LOCK_WAIT_SECONDS``.
HISTORY_LOCK_WAIT_S: Final = 10.0
#: Module import probe executed inside the candidate sync Python interpreter.
_PROBE_CODE: Final = (
    "import importlib.util, json, sys; "
    "mods = json.loads(sys.argv[1]); "
    "missing = [m for m in mods if importlib.util.find_spec(m) is None]; "
    "print(json.dumps(missing))"
)


def _stamp(now: Callable[[], datetime] | None) -> str:
    """Return a compact UTC timestamp suitable for backup filenames."""
    current = datetime.now(timezone.utc) if now is None else now()
    return current.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _home_from_env(environ: Mapping[str, str]) -> Path:
    """Resolve HOME from *environ*, falling back to ``Path.home()``."""
    raw = environ.get("HOME")
    return Path(raw) if raw else Path.home()


def _fchmod_private(path: Path) -> tuple[bool, str]:
    """Enforce mode ``0600`` on regular non-link *path* via FD-pinned ``fchmod``."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except FileNotFoundError:
        return False, "not found"
    except OSError as error:
        return False, f"cannot open ({type(error).__name__})"
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return False, "not a regular file"
        if sys.platform != "win32":  # pragma: only-on posix
            if info.st_uid != os.getuid():
                return False, "not owned by current user"
            os.fchmod(fd, PRIVATE_FILE_MODE)
    except OSError as error:
        return False, f"cannot update mode ({type(error).__name__})"
    finally:
        os.close(fd)
    return True, "mode set to 0600"


def run_fix_config_permissions(
    *, environ: Mapping[str, str] | None = None, stream: TextIO | None = None
) -> int:
    """Restrict ``config.toml`` permissions to ``0600`` and emit a ``dock-record:``."""
    env = os.environ if environ is None else environ
    out = sys.stdout if stream is None else stream
    config_path = ld_tag_refresh.default_config_path(env)
    fixed = 0
    failed = 0
    items: list[ld_record.ItemDict] = []
    if not os.path.lexists(config_path):
        items.append(
            ld_record.make_item(
                "config.toml",
                "ok",
                badge="absent",
                detail=f"{config_path} does not exist yet.",
            )
        )
    else:
        ok, detail = _fchmod_private(config_path)
        if ok:
            fixed += 1
            items.append(
                ld_record.make_item(
                    "config.toml",
                    "ok",
                    badge="0600",
                    detail=f"{config_path}: {detail}",
                    action=ld_record.reveal("Reveal", str(config_path)),
                )
            )
        else:
            failed += 1
            items.append(
                ld_record.make_item(
                    "config.toml",
                    "fail",
                    badge="error",
                    detail=f"{config_path}: {detail}",
                    action=ld_record.run_global("Repair config", "repair-config"),
                )
            )
    summary = f"config-mode: {fixed} fixed · {failed} failed"
    print(summary, file=out, flush=True)
    print(
        ld_record.format_record("Fix config permissions", summary, items),
        file=out,
        flush=True,
    )
    return 1 if failed else 0


def run_repair_config(
    *,
    environ: Mapping[str, str] | None = None,
    now: Callable[[], datetime] | None = None,
    stream: TextIO | None = None,
) -> int:
    """Move unreadable ``config.toml`` aside and create an empty mode-``0600`` file."""
    env = os.environ if environ is None else environ
    out = sys.stdout if stream is None else stream
    config_path = ld_tag_refresh.default_config_path(env)
    items: list[ld_record.ItemDict] = []
    repaired = 0
    failed = 0
    backup_path: Path | None = None
    try:
        ld_config_toml.ensure_private_parent(config_path.parent, PRIVATE_DIR_MODE)
        if os.path.lexists(config_path):
            if stat.S_ISDIR(os.lstat(config_path).st_mode):
                raise IsADirectoryError(f"{config_path} is a directory")
            backup_path = config_path.with_name(
                f"{config_path.name}.corrupt-{_stamp(now)}-{secrets.token_hex(4)}"
            )
            os.replace(config_path, backup_path)
        atomic_write.replace_bytes(config_path, b"", mode=PRIVATE_FILE_MODE)
        repaired = 1
    except OSError as error:
        failed = 1
        items.append(
            ld_record.make_item(
                "config.toml",
                "fail",
                badge="error",
                detail=f"Could not repair {config_path}: {type(error).__name__}",
            )
        )
    else:
        detail = f"Created empty {config_path} (mode 0600)."
        if backup_path is not None:
            detail = f"Moved previous entry to {backup_path.name}. {detail}"
        items.extend(
            [
                ld_record.make_item(
                    "config.toml",
                    "ok",
                    badge="repaired",
                    detail=detail,
                    action=ld_record.reveal("Reveal", str(config_path)),
                ),
                ld_record.make_item(
                    "Genius API access token",
                    "info",
                    detail="Re-enter your Genius token in Settings -> Secrets.",
                    action=ld_record.open_secret("Set token", "genius_access_token"),
                ),
                ld_record.make_item(
                    "MusicBrainz contact",
                    "info",
                    detail="Re-enter your MusicBrainz contact in Settings -> Secrets.",
                    action=ld_record.open_secret("Set contact", "musicbrainz_contact"),
                ),
            ]
        )
    summary = f"config-repair: {repaired} repaired · {failed} failed"
    print(summary, file=out, flush=True)
    print(
        ld_record.format_record("Repair config.toml", summary, items),
        file=out,
        flush=True,
    )
    return 1 if failed else 0


def probe_sync_interpreter(
    python_path: str,
) -> tuple[str, ...]:  # pragma: no cover - live subprocess probe seam
    """Return missing ``REQUIRED_SYNC_MODULES`` for *python_path*, or an error tuple."""
    argv = [
        python_path,
        "-I",
        "-c",
        _PROBE_CODE,
        json.dumps(list(REQUIRED_SYNC_MODULES)),
    ]
    try:
        done = bounded_run.run_bounded(argv, timeout=PROBE_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        return (f"error: {type(error).__name__}",)
    if done.returncode != 0:
        return (f"error: exit {done.returncode}",)
    try:
        parsed = json.loads(done.stdout)
    except ValueError:
        return ("error: invalid probe output",)
    return (
        tuple(str(name) for name in parsed)
        if isinstance(parsed, list)
        else ("error: invalid probe output",)
    )


def _is_valid_sync_path(path: Path) -> bool:
    """Return True when *path* is an existing absolute file executable on POSIX."""
    if "\x00" in str(path):
        return False
    if os.name == "posix":  # pragma: only-on posix
        if not PurePosixPath(str(path)).is_absolute():
            return False
    elif not path.is_absolute():
        return False
    return ld_doctor_probes.is_executable_file(path)


def _fail_sync_python(out: TextIO, badge: str, summary: str, detail: str) -> int:
    """Emit a failed ``sync-python`` summary and ``dock-record:`` and return 1."""
    item = ld_record.make_item(
        "sync interpreter",
        "fail",
        badge=badge,
        detail=detail,
        action=ld_record.open_settings("Open Settings", "sync_python"),
    )
    print("sync-python: failed", file=out, flush=True)
    print(
        ld_record.format_record("Apply sync Python", summary, [item]),
        file=out,
        flush=True,
    )
    return 1


def run_apply_sync_python(
    *,
    sync_python: Path | None,
    environ: Mapping[str, str] | None = None,
    probe: Callable[[str], tuple[str, ...]] = probe_sync_interpreter,
    stream: TextIO | None = None,
) -> int:
    """Validate *sync_python* and write ``roles.json``'s ``sync`` role atomically."""
    env = os.environ if environ is None else environ
    out = sys.stdout if stream is None else stream
    if sync_python is None:
        return _fail_sync_python(
            out,
            "unset",
            "Path not set",
            "Set Sync Python interpreter in Settings first.",
        )
    candidate = sync_python.expanduser()
    if not _is_valid_sync_path(candidate):
        return _fail_sync_python(
            out,
            "invalid",
            "Invalid interpreter",
            f"Not an absolute executable file: {candidate}",
        )
    missing = probe(str(candidate))
    if missing:
        detail = f"Missing packages or probe error: {', '.join(missing)}"
        return _fail_sync_python(out, "missing", detail, detail)
    state = dk_spool.state_dir("lyricsmith", _home_from_env(env))
    try:
        dk_spool.make_private_dir(state)
        roles = dk_roles.read_roles(state)
        roles["sync"] = str(candidate)
        dk_roles.write_roles(state, roles)
    except dk_roles.RolesError as error:
        item = ld_record.make_item(
            "roles.json",
            "fail",
            badge="corrupt",
            detail=(
                f"Existing roles.json is invalid ({error}); "
                "fix or remove it before applying sync Python"
            ),
            action=ld_record.reveal(
                "Reveal roles.json", str(state / dk_roles.ROLES_FILE)
            ),
        )
        print("sync-python: failed", file=out, flush=True)
        print(
            ld_record.format_record("Apply sync Python", "Invalid roles.json", [item]),
            file=out,
            flush=True,
        )
        return 1
    except OSError as error:
        item = ld_record.make_item(
            "roles.json",
            "fail",
            badge="error",
            detail=f"Could not write roles.json: {type(error).__name__}",
        )
        print("sync-python: failed", file=out, flush=True)
        print(
            ld_record.format_record("Apply sync Python", "Write failed", [item]),
            file=out,
            flush=True,
        )
        return 1
    item = ld_record.make_item(
        "sync interpreter",
        "ok",
        badge="saved",
        detail=f"Registered sync role: {candidate}",
        action=ld_record.reveal("Reveal roles.json", str(state / dk_roles.ROLES_FILE)),
    )
    print("sync-python: ok", file=out, flush=True)
    print(
        ld_record.format_record("Apply sync Python", "Registered sync role", [item]),
        file=out,
        flush=True,
    )
    return 0


def run_trim_history(
    *,
    environ: Mapping[str, str] | None = None,
    now: Callable[[], datetime] | None = None,
    stream: TextIO | None = None,
) -> int:
    """Move ``history.jsonl`` aside under ``history.lock`` so the Dock starts fresh."""
    env = os.environ if environ is None else environ
    out = sys.stdout if stream is None else stream
    state = dk_spool.state_dir("lyricsmith", _home_from_env(env))
    history = state / "history.jsonl"
    moved = 0
    failed = 0
    items: list[ld_record.ItemDict] = []
    if not os.path.lexists(history):
        items.append(
            ld_record.make_item(
                "history.jsonl",
                "ok",
                badge="absent",
                detail="No history.jsonl file exists yet.",
            )
        )
    else:
        try:
            info = history.lstat()
            if atomic_write.is_link_like(
                info.st_mode, getattr(info, "st_file_attributes", 0)
            ) or not stat.S_ISREG(info.st_mode):
                raise OSError("history.jsonl is not a regular file")
            lock_path = state / "history.lock"
            deadline = time.monotonic() + HISTORY_LOCK_WAIT_S
            lock = run_lock.acquire(lock_path, private=True)
            while lock is None and time.monotonic() < deadline:
                time.sleep(0.01)
                lock = run_lock.acquire(lock_path, private=True)
            if lock is None:
                raise TimeoutError("history.lock remained busy")
            with lock:
                info = history.lstat()
                if atomic_write.is_link_like(
                    info.st_mode, getattr(info, "st_file_attributes", 0)
                ) or not stat.S_ISREG(info.st_mode):
                    raise OSError("history.jsonl is not a regular file")
                backup = (
                    state / f"history.jsonl.bak-{_stamp(now)}-{secrets.token_hex(4)}"
                )
                os.replace(history, backup)
            moved = 1
            items.append(
                ld_record.make_item(
                    "history.jsonl",
                    "ok",
                    badge="trimmed",
                    detail=f"Moved previous history ({info.st_size} bytes) to {backup.name}.",
                    action=ld_record.reveal("Reveal backup", str(backup)),
                )
            )
        except (OSError, TimeoutError) as error:
            failed = 1
            items.append(
                ld_record.make_item(
                    "history.jsonl",
                    "fail",
                    badge="error",
                    detail=f"Could not move history.jsonl aside: {type(error).__name__}",
                )
            )
    summary = f"trim-history: {moved} moved · {failed} failed"
    print(summary, file=out, flush=True)
    print(
        ld_record.format_record("Trim history", summary, items),
        file=out,
        flush=True,
    )
    return 1 if failed else 0
