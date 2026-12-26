"""Optional post-write ``tag_refresh`` integration for the lyricsmith Dock dispatcher.

Reads the optional ``[tag_refresh]`` table from ``~/.config/lyricsmith/config.toml``
(honoring an absolute ``XDG_CONFIG_HOME``), combines it with the ``--auto-tag-refresh``
toggle from the Dock app's Settings window, discovers ``tag_refresh`` at runtime without
hardcoded machine paths, and invokes it with ``--tracks-from <changed-list>`` when any
track's lyrics were written or restored.

Entry point assumptions: pure helper module imported by ``ld_dispatch`` and ``ld_global``
(and importable alone). Real subprocess execution lives behind an injectable runner.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

#: Environment variable for the XDG configuration base directory.
_XDG_ENV_NAME: Final = "XDG_CONFIG_HOME"
_HOME_ENV_NAME: Final = "HOME"
_HOME_CONFIG_DIR: Final = ".config"
#: Relative config file location under the configuration base directory.
CONFIG_RELPATH: Final = Path("lyricsmith") / "config.toml"
#: The optional TOML table controlling automatic post-write tag refresh.
TAG_REFRESH_TABLE: Final = "tag_refresh"
#: Maximum seconds allowed for a single ``tag_refresh`` invocation.
TAG_REFRESH_TIMEOUT_S: Final = 300.0
#: Maximum bytes read from ``config.toml`` to avoid unbounded memory use.
MAX_CONFIG_BYTES: Final = 1_048_576
#: POSIX group/world write bits that disqualify a config or script from auto-execution.
_GROUP_WORLD_WRITE: Final = stat.S_IWGRP | stat.S_IWOTH
#: Genius token variable never forwarded to the external ``tag_refresh`` helper.
GENIUS_TOKEN_ENV: Final = "GENIUS_ACCESS_TOKEN"
#: Default sibling discovery root: the project root two levels above ``dock/src/``.
DEFAULT_SEARCH_ROOT: Final = Path(__file__).resolve().parents[2]


if sys.platform == "win32":

    def _current_uid() -> int:  # pragma: only-on win32
        """No POSIX UID on Windows; POSIX checks are skipped on non-POSIX hosts."""
        return -1

else:  # pragma: only-on posix

    def _current_uid() -> int:
        """Return the running process's real POSIX user ID."""
        return os.getuid()


@dataclass(frozen=True)
class TagRefreshConfig:
    """User configuration from ``[tag_refresh]`` in ``config.toml``."""

    auto: bool = False
    script: Path | None = None


def default_config_path(environ: Mapping[str, str]) -> Path:
    """Return ``lyricsmith/config.toml`` under ``XDG_CONFIG_HOME`` or ``~/.config``."""
    xdg = environ.get(_XDG_ENV_NAME, "")
    if xdg and Path(xdg).is_absolute():
        return Path(xdg) / CONFIG_RELPATH
    home = environ.get(_HOME_ENV_NAME)
    base = Path(home) if home else Path.home()
    return base / _HOME_CONFIG_DIR / CONFIG_RELPATH


def read_regular_config(path: Path) -> tuple[bytes, int] | None:
    """Read a regular, non-symlink ``config.toml`` up to `MAX_CONFIG_BYTES` bytes.

    Returns ``(data, mode)`` or ``None`` when *path* does not exist. Raises ``OSError``
    for symlinks, non-regular files (e.g. FIFOs), or files larger than `MAX_CONFIG_BYTES`.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except (FileNotFoundError, NotADirectoryError):
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):  # pragma: only-on posix
            raise OSError(f"{path} is not a regular file")
        if os.name == "posix" and info.st_uid != _current_uid():
            raise OSError(f"{path} is not owned by the current user")
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            data = handle.read(MAX_CONFIG_BYTES + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(data) > MAX_CONFIG_BYTES:
        raise OSError(f"{path} exceeds {MAX_CONFIG_BYTES} bytes")
    return data, stat.S_IMODE(info.st_mode)


def read_tag_refresh_config(environ: Mapping[str, str]) -> TagRefreshConfig:
    """Read ``[tag_refresh]`` from the default config file; return defaults on any error."""
    path = default_config_path(environ)
    try:
        loaded = read_regular_config(path)
    except OSError:
        return TagRefreshConfig()
    if loaded is None:
        return TagRefreshConfig()
    data, mode = loaded
    try:
        document = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return TagRefreshConfig()
    table = document.get(TAG_REFRESH_TABLE)
    if not isinstance(table, Mapping):
        return TagRefreshConfig()
    raw_auto = table.get("auto")
    auto = raw_auto if isinstance(raw_auto, bool) else False
    raw_script = table.get("script")
    # Refuse executable script paths from a group/world-writable config file.
    writable = os.name == "posix" and bool(mode & _GROUP_WORLD_WRITE)
    script = (
        Path(raw_script.strip()).expanduser()
        if not writable and isinstance(raw_script, str) and raw_script.strip()
        else None
    )
    return TagRefreshConfig(auto=auto, script=script)


def should_auto_refresh(flag: bool, config: TagRefreshConfig) -> bool:
    """Whether post-write ``tag_refresh`` is enabled by CLI flag or config."""
    return flag or config.auto


def _script_command(path: Path, python: str) -> list[str]:
    """Return the argv prefix to invoke *path* as a Python script or executable."""
    if path.suffix.lower() == ".py":
        return [python, str(path)]
    return [str(path)]


def _is_safe_parent_dir(parent: Path, uid: int) -> bool:
    """Return True when *parent* itself is a non-link dir private to *uid* (or root).

    Checks only the script's immediate parent directory (not higher ancestors such as
    shared system roots or sticky temp dirs) so a script inside a user-private folder
    cannot be swapped via directory rename.
    """
    try:
        info = parent.lstat()
    except OSError:
        return False
    if not stat.S_ISDIR(info.st_mode):
        return False
    if info.st_uid not in (uid, 0):
        return False
    return not (stat.S_IMODE(info.st_mode) & _GROUP_WORLD_WRITE)


def _is_safe_script(path: Path) -> bool:
    """Return True when *path* is a non-link regular file private to this POSIX user."""
    try:
        info = path.lstat()
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode):
        return False
    if os.name == "posix":
        uid = _current_uid()
        if info.st_uid != uid:
            return False
        if stat.S_IMODE(info.st_mode) & _GROUP_WORLD_WRITE:
            return False
        if not _is_safe_parent_dir(path.parent, uid):
            return False
    return True


def _discover_sibling_script(search_root: Path) -> Path | None:
    """Check *search_root* directly for a local ``tag_refresh/tag_refresh.py``."""
    direct = search_root / "tag_refresh" / "tag_refresh.py"
    return direct if _is_safe_script(direct) else None


def find_tag_refresh(
    config_script: Path | None,
    *,
    python: str = sys.executable,
    which: Callable[[str], str | None] = shutil.which,
    search_root: Path | None = None,
) -> list[str] | None:
    """Locate ``tag_refresh`` via config, ``PATH``, or direct sibling discovery."""
    if config_script is not None and _is_safe_script(config_script):
        return _script_command(config_script, python)
    on_path = which("tag_refresh")
    if on_path:
        return [on_path]
    root = DEFAULT_SEARCH_ROOT if search_root is None else search_root
    sibling = _discover_sibling_script(root)
    if sibling is not None:
        return [python, str(sibling)]
    return None


def _child_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of *environ* without ``GENIUS_ACCESS_TOKEN``."""
    return {name: value for name, value in environ.items() if name != GENIUS_TOKEN_ENV}


def _run_subprocess(
    argv: list[str],
) -> int:  # pragma: no cover - live subprocess seam swapped in tests
    """Run *argv* via ``bounded_run``, forwarding output to stderr so Dock summaries stay intact."""
    import bounded_run

    try:
        done = bounded_run.run_bounded(
            argv,
            timeout=TAG_REFRESH_TIMEOUT_S,
            env=_child_environment(os.environ),
        )
    except (subprocess.TimeoutExpired, OSError) as error:
        print(
            f"auto tag_refresh: failed to run tag_refresh ({type(error).__name__})",
            file=sys.stderr,
            flush=True,
        )
        return 1
    if done.stdout:
        print(done.stdout, end="", file=sys.stderr, flush=True)
    if done.stderr:
        print(done.stderr, end="", file=sys.stderr, flush=True)
    return done.returncode


def _default_notice(text: str) -> None:  # pragma: no cover - stderr writer seam
    """Write a single notice line to stderr."""
    print(text, file=sys.stderr, flush=True)


def run_tag_refresh(
    changed_list: Path,
    *,
    command_prefix: Sequence[str] | None,
    runner: Callable[[list[str]], int] = _run_subprocess,
    notice: Callable[[str], None] = _default_notice,
) -> int:
    """Run ``tag_refresh --tracks-from <changed_list>`` when *changed_list* has entries.

    Returns ``0`` when nothing changed or when ``tag_refresh`` is not installed (with a
    notice on stderr); otherwise returns ``tag_refresh``'s exit code.
    """
    if not changed_list.is_file():
        return 0
    lines = [
        line.strip()
        for line in changed_list.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not lines:
        return 0
    if not command_prefix:
        notice("auto tag_refresh: tag_refresh not found; skipping")
        return 0
    argv = [*command_prefix, "--tracks-from", str(changed_list)]
    code = runner(argv)
    if code != 0:
        notice(f"auto tag_refresh: tag_refresh exited with status {code} (exit {code})")
    return code


def refresh_if_enabled(
    changed_list: Path,
    *,
    environ: Mapping[str, str] | None = None,
    python: str = sys.executable,
    script_override: Path | None = None,
    runner: Callable[[list[str]], int] = _run_subprocess,
    notice: Callable[[str], None] = _default_notice,
) -> int:
    """Discover ``tag_refresh`` using *environ* config and run it on *changed_list*."""
    env = os.environ if environ is None else environ
    config = read_tag_refresh_config(env)
    chosen = script_override if script_override is not None else config.script
    prefix = find_tag_refresh(chosen, python=python)
    return run_tag_refresh(
        changed_list, command_prefix=prefix, runner=runner, notice=notice
    )
