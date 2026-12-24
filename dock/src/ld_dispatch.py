"""Dispatch item and global Dock actions to ``lyricsmith.py`` and companion helpers.

Called internally by ``dock.py`` when invoked with ``--dispatch <mode>`` from
``lyricsmith.dock.json``. Item modes (``run``, ``undo``, ``accept``, ``sync``, ``words``)
require ``--item`` and resolve whether it is an album folder or a single supported audio
track; global modes (``doctor``, ``setup-models``, ``sweep``, ``triage``) take no
``--item``.

Optional ``--library`` and ``--auto-tag-refresh`` settings from the Dock app's Settings
window are accepted cleanly on every dispatched mode that carries ``{settings}``. When
``--auto-tag-refresh`` is on (or ``[tag_refresh] auto = true`` in
``~/.config/lyricsmith/config.toml``), ``run``, ``undo``, ``sync``, ``words``, and
``sweep`` pass a temporary ``--changed-list`` file and invoke ``tag_refresh`` afterward if
any tracks changed.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

import help_formatter
import ld_doctor
import ld_global
import ld_tag_refresh
import stdio_utf8

#: The project's main CLI dispatcher, invoked for album runs, undo, accept, and sweep.
LYRICSMITH_SCRIPT: Final = Path(__file__).resolve().parents[2] / "lyricsmith.py"
#: Item-scoped sync dispatch modes accepted under ``--dispatch``.
SYNC_MODES: Final = ("sync", "words")
#: Item-scoped dispatch modes accepted under ``--dispatch``.
ITEM_MODES: Final = ("run", "undo", "accept", *SYNC_MODES)
#: Global library/maintenance dispatch modes accepted under ``--dispatch``.
GLOBAL_MODES: Final = ("doctor", "setup-models", "sweep", "triage")
#: All dispatch modes accepted under ``--dispatch``.
DISPATCH_MODES: Final = (*ITEM_MODES, *GLOBAL_MODES)
#: File suffixes treated as a single track rather than an album folder.
_TRACK_SUFFIXES: Final = frozenset({".mp3", ".flac", ".m4a", ".ogg", ".opus"})
#: Audio extensions passed to ``lyricsmith sync`` so non-MP3 album folders are timed too.
_SYNC_EXTENSIONS: Final = "mp3,flac,m4a,ogg,opus"
#: Timeout for an item-scoped child process when post-write tag_refresh is enabled.
_ITEM_TIMEOUT_S: Final = 3600.0
#: Timeout for a sync/words child process (matches ``lyricsmith.dock.json``).
_SYNC_TIMEOUT_S: Final = 7200.0


def _is_track_item(item: Path) -> bool:
    """Whether *item* names a single track file rather than an album folder."""
    if item.is_dir():
        return False
    return item.is_file() or item.suffix.lower() in _TRACK_SUFFIXES


def album_argv(
    mode: str,
    item: Path,
    *,
    python: str = sys.executable,
    script: Path = LYRICSMITH_SCRIPT,
    changed_list: Path | None = None,
) -> list[str]:
    """Build the ``lyricsmith.py album`` argv for *mode* on *item* (folder or track).

    For a single supported audio track, ``--album`` points at its parent folder and
    ``run``/``undo`` also pass ``--track``. ``accept`` always targets the whole album
    folder. When *changed_list* is provided on ``run`` or ``undo``, ``--changed-list``
    is appended so ``tag_refresh`` can refresh changed tracks afterward.
    """
    if mode not in ("run", "undo", "accept"):
        raise ValueError(f"unsupported album dispatch mode: {mode}")
    single_track = _is_track_item(item)
    album = item.parent if single_track else item
    argv = [python, str(script), "album", "--album", str(album)]
    if single_track and mode in ("run", "undo"):
        argv.extend(["--track", str(item)])
    argv.extend(["--mode", mode])
    if mode == "run":
        argv.append("--progress-lines")
    elif mode == "accept":
        argv.append("--apply")
    if changed_list is not None and mode in ("run", "undo"):
        argv.extend(["--changed-list", str(changed_list)])
    return argv


def sync_argv(
    mode: str,
    item: Path,
    *,
    python: str = sys.executable,
    script: Path = LYRICSMITH_SCRIPT,
    changed_list: Path | None = None,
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
        _SYNC_EXTENSIONS,
        "--embed",
    ]
    if mode == "words":
        argv.append("--word-times")
    argv.extend(["--progress-lines", "--record"])
    if changed_list is not None:
        argv.extend(["--changed-list", str(changed_list)])
    return argv


def _parser() -> argparse.ArgumentParser:
    """Argument parser for internal ``--dispatch`` invocations from the dock manifest."""
    parser = argparse.ArgumentParser(
        prog=os.path.basename(sys.argv[0]),
        description="Dispatch a Dock item or global action to lyricsmith.",
        formatter_class=help_formatter.RawNoneHidingFormatter,
    )
    parser.add_argument(
        "--dispatch",
        required=True,
        choices=DISPATCH_MODES,
        help="Dock action to dispatch.",
    )
    parser.add_argument(
        "--item",
        type=Path,
        default=None,
        help="Dropped album folder or supported audio track path (item actions only).",
    )
    parser.add_argument(
        "--library",
        type=Path,
        default=None,
        help="Music library folder (used by doctor, sweep, and triage; ignored on item actions).",
    )
    parser.add_argument(
        "--auto-tag-refresh",
        action="store_true",
        default=False,
        help="Automatically run tag_refresh after lyrics are written or restored.",
    )
    return parser


def _exec_argv(
    argv: list[str],
) -> int:  # pragma: no cover - replaces process via os.execv
    """Replace this process with *argv* so dock_kit signals reach lyricsmith directly."""
    os.execv(argv[0], argv)
    return 0


def _run_child_argv(
    argv: list[str],
    *,
    timeout: float = _ITEM_TIMEOUT_S,
) -> int:  # pragma: no cover - live subprocess seam swapped in tests
    """Run *argv* as a child process so post-write tag_refresh can execute afterward."""
    completed = subprocess.run(argv, check=False, timeout=timeout)
    return completed.returncode


def _item_argv(mode: str, item: Path, *, changed_list: Path | None = None) -> list[str]:
    """Build the child argv for any item-scoped dispatch mode."""
    if mode in SYNC_MODES:
        return sync_argv(mode, item, changed_list=changed_list)
    return album_argv(mode, item, changed_list=changed_list)


def _dispatch_item(
    parsed: argparse.Namespace,
    *,
    auto_refresh: bool,
    runner: Callable[[list[str]], int] | None,
    refresh_fn: Callable[[Path], int],
) -> int:
    """Dispatch an item-scoped action (``run``, ``undo``, ``accept``, ``sync``, ``words``)."""
    if parsed.item is None:
        print("error: --item is required for item dispatch actions", file=sys.stderr)
        return 2
    if auto_refresh and parsed.dispatch in ("run", "undo", *SYNC_MODES):
        timeout = _SYNC_TIMEOUT_S if parsed.dispatch in SYNC_MODES else _ITEM_TIMEOUT_S
        child_runner: Callable[[list[str]], int] = (
            (lambda argv: _run_child_argv(argv, timeout=timeout))
            if runner is None
            else runner
        )
        with tempfile.TemporaryDirectory(prefix="lyricsmith-item-") as tmp:
            changed_list = Path(tmp) / "changed.txt"
            code = child_runner(
                _item_argv(parsed.dispatch, parsed.item, changed_list=changed_list)
            )
            refresh_code = refresh_fn(changed_list)
        return code if code != 0 else refresh_code
    exec_runner = _exec_argv if runner is None else runner
    return exec_runner(_item_argv(parsed.dispatch, parsed.item))


def _dispatch_global(
    parsed: argparse.Namespace,
    *,
    auto_refresh: bool,
    runner: Callable[[list[str]], int] | None,
    refresh_fn: Callable[[Path], int],
) -> int:
    """Dispatch a global action (``doctor``, ``setup-models``, ``sweep``, or ``triage``)."""
    if parsed.item is not None:
        print(
            "error: --item is not allowed for global dispatch actions", file=sys.stderr
        )
        return 2
    mode = parsed.dispatch
    if mode == "doctor":
        return ld_doctor.run_doctor(
            library=parsed.library, auto_tag_refresh=auto_refresh
        )
    if mode == "setup-models":
        return ld_global.run_setup_models()
    if mode == "sweep":
        if runner is None:  # pragma: no cover - live subprocess path
            return ld_global.run_sweep(
                library=parsed.library,
                auto_tag_refresh=auto_refresh,
                refresh_fn=refresh_fn,
            )
        return ld_global.run_sweep(
            library=parsed.library,
            auto_tag_refresh=auto_refresh,
            runner=runner,
            refresh_fn=refresh_fn,
        )
    return ld_global.run_triage(library=parsed.library)


def main(
    argv: Sequence[str],
    *,
    runner: Callable[[list[str]], int] | None = None,
    refresh_fn: Callable[[Path], int] = ld_tag_refresh.refresh_if_enabled,
) -> int:
    """Parse ``--dispatch`` arguments and invoke the matching item or global action."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    try:
        parsed = _parser().parse_args(list(argv))
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    tr_config = ld_tag_refresh.read_tag_refresh_config(os.environ)
    auto_refresh = ld_tag_refresh.should_auto_refresh(
        bool(parsed.auto_tag_refresh), tr_config
    )
    if parsed.dispatch in ITEM_MODES:
        return _dispatch_item(
            parsed, auto_refresh=auto_refresh, runner=runner, refresh_fn=refresh_fn
        )
    return _dispatch_global(
        parsed, auto_refresh=auto_refresh, runner=runner, refresh_fn=refresh_fn
    )
