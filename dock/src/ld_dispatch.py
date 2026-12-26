"""Dispatch item and global Dock actions to ``lyricsmith.py`` and companion helpers.

Called internally by ``dock.py`` when invoked with ``--dispatch <mode>`` from
``lyricsmith.dock.json``. Item modes (``run``, ``undo``, ``accept``, ``accept-preview``,
``strip``, ``prune``, ``check``, ``compare``, ``sync``, ``words``, and ``transcribe``) run
against ``--item`` (an album folder or single supported audio track). Global modes
(``doctor``, ``setup-models``, ``fetch-large-model``, ``sweep``, ``sweep-survey``,
``sweep-silence``, ``rescan``, ``triage``, ``fix-config-permissions``, ``repair-config``,
``apply-sync-python``, ``apply-config-settings``, and ``trim-history``) take no ``--item``.

Optional settings from the Dock app's Settings window are accepted on every dispatched
mode that carries ``{settings}`` and forwarded only to the tools and modes that accept
them. When ``--auto-tag-refresh`` is on (or ``[tag_refresh] auto = true`` in
``config.toml``), write modes pass a temporary ``--changed-list`` file and invoke
``tag_refresh`` afterward if any tracks changed.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, TextIO

import help_formatter
import ld_argv
import ld_config_admin
import ld_doctor
import ld_global
import ld_tag_refresh
import stdio_utf8
import dk_settings_values
import dk_spool

#: Re-exported argv constants and builders so callers import a single module.
LYRICSMITH_SCRIPT: Final = ld_argv.LYRICSMITH_SCRIPT
SYNC_MODES: Final = ld_argv.SYNC_MODES
_is_track_item = ld_argv.is_track_item
_skip_flags = ld_argv.skip_flags
album_argv = ld_argv.album_argv
sync_argv = ld_argv.sync_argv
_default_whisper_model_dir = ld_argv.default_whisper_model_dir


def transcribe_argv(
    item: Path,
    *,
    python: str = sys.executable,
    script: Path = LYRICSMITH_SCRIPT,
    changed_list: Path | None = None,
    parsed: argparse.Namespace | None = None,
) -> list[str]:
    """Delegate to ``ld_argv.transcribe_argv`` honoring ``_default_whisper_model_dir``."""
    return ld_argv.transcribe_argv(
        item,
        python=python,
        script=script,
        changed_list=changed_list,
        parsed=parsed,
        model_dir_fn=_default_whisper_model_dir,
    )


#: Item-scoped dispatch modes accepted under ``--dispatch``.
ITEM_MODES: Final = (
    "run",
    "undo",
    "accept",
    "accept-preview",
    "strip",
    "prune",
    "check",
    "compare",
    *SYNC_MODES,
    "transcribe",
)
#: Global library/maintenance dispatch modes accepted under ``--dispatch``.
GLOBAL_MODES: Final = (
    "doctor",
    "setup-models",
    "fetch-large-model",
    "sweep",
    "sweep-survey",
    "sweep-silence",
    "rescan",
    "triage",
    "fix-config-permissions",
    "repair-config",
    "apply-sync-python",
    "apply-config-settings",
    "trim-history",
)
#: All dispatch modes accepted under ``--dispatch``.
DISPATCH_MODES: Final = (*ITEM_MODES, *GLOBAL_MODES)
#: Timeout for an item-scoped child process when post-write tag_refresh is enabled.
_ITEM_TIMEOUT_S: Final = 3600.0
#: Timeout for a sync/words child process (matches ``lyricsmith.dock.json``).
_SYNC_TIMEOUT_S: Final = 7200.0


def _parser() -> argparse.ArgumentParser:
    """Argument parser for internal ``--dispatch`` invocations from the dock manifest."""
    parser = argparse.ArgumentParser(
        prog=os.path.basename(sys.argv[0]),
        description="Dispatch a Dock item or global action to lyricsmith.",
        formatter_class=help_formatter.RawNoneHidingFormatter,
    )
    parser.add_argument("--dispatch", required=True, choices=DISPATCH_MODES)
    parser.add_argument("--item", type=Path, default=None)
    parser.add_argument("--library", type=Path, default=None)
    parser.add_argument("--auto-tag-refresh", action="store_true", default=False)
    parser.add_argument("--tag-refresh-script", default=None)
    parser.add_argument(
        "--clear-tag-refresh-script", action="store_true", default=False
    )
    parser.add_argument("--no-genius", action="store_true", default=False)
    parser.add_argument("--no-netease", action="store_true", default=False)
    parser.add_argument("--no-bandcamp", action="store_true", default=False)
    parser.add_argument("--no-youtube-music", action="store_true", default=False)
    parser.add_argument("--no-tekstowo", action="store_true", default=False)
    parser.add_argument("--only-providers", default=None)
    parser.add_argument("--no-lyrics-genres", default=None)
    parser.add_argument("--clear-no-lyrics-genres", action="store_true", default=False)
    parser.add_argument("--refetch-untimed", action="store_true", default=False)
    parser.add_argument("--refetch-implausible", action="store_true", default=False)
    parser.add_argument("--fresh", action="store_true", default=False)
    parser.add_argument("--offline", action="store_true", default=False)
    parser.add_argument("--lang", default=None)
    parser.add_argument("--sync-python", type=Path, default=None)
    parser.add_argument("--whisper-cli", type=Path, default=None)
    parser.add_argument("--sync-overwrite", action="store_true", default=False)
    parser.add_argument("--by-hand-list", type=Path, default=None)
    parser.add_argument("--heard-dir", type=Path, default=None)
    parser.add_argument("--whisper-model", default=None)
    parser.add_argument("--language", default=None)
    parser.add_argument("--vocals", action="store_true", default=False)
    parser.add_argument("--rescan-days", type=int, default=None)
    parser.add_argument("--rescan-kinds", default=None)
    parser.add_argument("--ignore-history", action="store_true", default=False)
    parser.add_argument("--dry-run", action="store_true", default=False)
    return parser


def _exec_argv(
    argv: list[str],
) -> int:  # pragma: no cover - replaces process via os.execv
    """Replace this process with *argv* so dock_kit signals reach lyricsmith directly."""
    os.execv(argv[0], argv)
    return 0


def _run_child_argv(
    argv: list[str], *, timeout: float = _ITEM_TIMEOUT_S
) -> int:  # pragma: no cover - live subprocess seam swapped in tests
    """Run *argv* as a child process so post-write tag_refresh can execute afterward."""
    return ld_global.run_graceful_child(argv, timeout=timeout)


def _run_accept_with_refusals(
    argv: list[str],
    *,
    stream_runner: Callable[[list[str]], tuple[int, list[str]]],
    err_stream: TextIO | None = None,
) -> int:
    """Run ``accept`` and mirror stdout ``refused:`` lines to stderr on exit 2."""
    code, lines = stream_runner(argv)
    if code == 2:
        err = sys.stderr if err_stream is None else err_stream
        specific = [
            line
            for line in lines
            if line.startswith("refused: ") and line != "refused: nothing was removed"
        ]
        fallback = [line for line in lines if line.startswith("refused: ")]
        error_lines = [line for line in lines if line.startswith("ERROR: ")]
        for line in specific or fallback or error_lines:
            print(line, file=err, flush=True)
    return code


def _default_accept_stream(
    argv: list[str],
) -> tuple[int, list[str]]:  # pragma: no cover - live subprocess seam
    """Run ``accept`` streaming stdout live and capturing bounded stdout lines."""
    code, lines, _stderr = ld_global.run_streaming_child(argv, timeout=_ITEM_TIMEOUT_S)
    return code, lines


def _item_argv(
    mode: str,
    item: Path,
    *,
    changed_list: Path | None = None,
    parsed: argparse.Namespace | None = None,
) -> list[str]:
    """Build the child argv for any item-scoped dispatch mode."""
    if mode in SYNC_MODES:
        return sync_argv(mode, item, changed_list=changed_list, parsed=parsed)
    if mode == "transcribe":
        return transcribe_argv(item, changed_list=changed_list, parsed=parsed)
    return album_argv(mode, item, changed_list=changed_list, parsed=parsed)


def _dispatch_item(
    parsed: argparse.Namespace,
    *,
    auto_refresh: bool,
    runner: Callable[[list[str]], int] | None,
    refresh_fn: Callable[[Path], int],
    accept_runner: Callable[[list[str]], tuple[int, list[str]]] | None = None,
) -> int:
    """Dispatch an item-scoped action."""
    if parsed.item is None:
        print("error: --item is required for item dispatch actions", file=sys.stderr)
        return 2
    mode = parsed.dispatch
    if mode in ("accept", "accept-preview") and runner is None:
        stream_fn = _default_accept_stream if accept_runner is None else accept_runner
        return _run_accept_with_refusals(
            _item_argv(mode, parsed.item, parsed=parsed), stream_runner=stream_fn
        )
    if auto_refresh and mode in ("run", "undo", "strip", *SYNC_MODES, "transcribe"):
        timeout = _SYNC_TIMEOUT_S if mode in SYNC_MODES else _ITEM_TIMEOUT_S
        child_runner: Callable[[list[str]], int] = (
            (lambda argv: _run_child_argv(argv, timeout=timeout))
            if runner is None
            else runner
        )
        with tempfile.TemporaryDirectory(prefix="lyricsmith-item-") as tmp:
            changed_list = Path(tmp) / "changed.txt"
            code = child_runner(
                _item_argv(mode, parsed.item, changed_list=changed_list, parsed=parsed)
            )
            refresh_code = refresh_fn(changed_list)
        return code if code != 0 else refresh_code
    exec_runner = _exec_argv if runner is None else runner
    return exec_runner(_item_argv(mode, parsed.item, parsed=parsed))


def _optional_path(value: str | None) -> Path | None:
    """Convert a non-empty string option into a ``Path``, else ``None``."""
    return Path(value) if value else None


def _read_dock_settings() -> dict[str, object] | None:
    """Return stored ``tool-settings.json`` values when present and valid, else ``None``."""
    home = os.environ.get("HOME")
    base = Path(home) if home else Path.home()
    state = dk_spool.state_dir("lyricsmith", base)
    if not (state / dk_settings_values.SETTINGS_FILE).exists():
        return None
    try:
        return dict(dk_settings_values.read_values(state))
    except dk_settings_values.SettingsFileError:
        return None


def _resolve_setting_for_apply(
    cli_value: str | None,
    clear_flag: bool,
    stored: dict[str, object] | None,
    key: str,
) -> str | None:
    """Resolve one clearable string setting from CLI flags or ``tool-settings.json``."""
    if clear_flag:
        return ""
    if cli_value is not None:
        return cli_value
    if stored is None:
        return None
    value = stored.get(key)
    return value if isinstance(value, str) else ""


def _dispatch_maintenance(parsed: argparse.Namespace) -> int | None:
    """Handle config, roles, and history maintenance global modes; ``None`` otherwise."""
    mode = parsed.dispatch
    if mode == "fix-config-permissions":
        return ld_config_admin.run_fix_config_permissions()
    if mode == "repair-config":
        return ld_config_admin.run_repair_config()
    if mode == "apply-sync-python":
        return ld_config_admin.run_apply_sync_python(sync_python=parsed.sync_python)
    if mode == "apply-config-settings":
        need_store = (
            parsed.no_lyrics_genres is None and not parsed.clear_no_lyrics_genres
        ) or (parsed.tag_refresh_script is None and not parsed.clear_tag_refresh_script)
        stored = _read_dock_settings() if need_store else None
        no_lyrics = _resolve_setting_for_apply(
            parsed.no_lyrics_genres,
            bool(parsed.clear_no_lyrics_genres),
            stored,
            "no_lyrics_genres",
        )
        script_val = _resolve_setting_for_apply(
            parsed.tag_refresh_script,
            bool(parsed.clear_tag_refresh_script),
            stored,
            "tag_refresh_script",
        )
        return ld_config_admin.run_apply_config_settings(
            no_lyrics_genres=no_lyrics,
            auto_tag_refresh=bool(parsed.auto_tag_refresh),
            tag_refresh_script=script_val,
        )
    if mode == "trim-history":
        return ld_config_admin.run_trim_history()
    return None


def _dispatch_global(
    parsed: argparse.Namespace,
    *,
    auto_refresh: bool,
    runner: Callable[[list[str]], int] | None,
    refresh_fn: Callable[[Path], int],
) -> int:
    """Dispatch a global action."""
    if parsed.item is not None:
        print(
            "error: --item is not allowed for global dispatch actions", file=sys.stderr
        )
        return 2
    handled = _dispatch_maintenance(parsed)
    if handled is not None:
        return handled
    mode = parsed.dispatch
    skip = _skip_flags(parsed)
    if mode == "doctor":
        return ld_doctor.run_doctor(
            library=parsed.library,
            auto_tag_refresh=auto_refresh,
            whisper_cli=parsed.whisper_cli,
            tag_refresh_script=_optional_path(parsed.tag_refresh_script),
            sync_python=parsed.sync_python,
        )
    if mode == "setup-models":
        return ld_global.run_setup_models()
    if mode == "fetch-large-model":
        return ld_global.run_setup_models(whisper_model=ld_global.LARGE_MODEL_NAME)
    if mode in ("sweep", "sweep-survey", "sweep-silence"):
        sweep_mode = "run" if mode == "sweep" else mode.removeprefix("sweep-")
        if runner is None:  # pragma: no cover - live subprocess path
            return ld_global.run_sweep(
                mode=sweep_mode,
                library=parsed.library,
                auto_tag_refresh=auto_refresh,
                lang=parsed.lang,
                refetch_untimed=parsed.refetch_untimed,
                refetch_implausible=parsed.refetch_implausible,
                offline=parsed.offline,
                skip_flags=skip,
                refresh_fn=refresh_fn,
            )
        return ld_global.run_sweep(
            mode=sweep_mode,
            library=parsed.library,
            auto_tag_refresh=auto_refresh,
            lang=parsed.lang,
            refetch_untimed=parsed.refetch_untimed,
            refetch_implausible=parsed.refetch_implausible,
            offline=parsed.offline,
            skip_flags=skip,
            runner=runner,
            refresh_fn=refresh_fn,
        )
    if mode == "rescan":
        if runner is None:  # pragma: no cover - live subprocess path
            return ld_global.run_rescan(
                library=parsed.library,
                auto_tag_refresh=auto_refresh,
                rescan_days=parsed.rescan_days,
                rescan_kinds=parsed.rescan_kinds,
                ignore_history=parsed.ignore_history,
                dry_run=parsed.dry_run,
                lang=parsed.lang,
                skip_flags=skip,
                refresh_fn=refresh_fn,
            )
        return ld_global.run_rescan(
            library=parsed.library,
            auto_tag_refresh=auto_refresh,
            rescan_days=parsed.rescan_days,
            rescan_kinds=parsed.rescan_kinds,
            ignore_history=parsed.ignore_history,
            dry_run=parsed.dry_run,
            lang=parsed.lang,
            skip_flags=skip,
            runner=runner,
            refresh_fn=refresh_fn,
        )
    return ld_global.run_triage(library=parsed.library)


def main(
    argv: Sequence[str],
    *,
    runner: Callable[[list[str]], int] | None = None,
    refresh_fn: Callable[[Path], int] | None = None,
    accept_runner: Callable[[list[str]], tuple[int, list[str]]] | None = None,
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
    active_refresh: Callable[[Path], int] = (
        refresh_fn
        if refresh_fn is not None
        else (
            lambda path: ld_tag_refresh.refresh_if_enabled(
                path, script_override=_optional_path(parsed.tag_refresh_script)
            )
        )
    )
    if parsed.dispatch in ITEM_MODES:
        return _dispatch_item(
            parsed,
            auto_refresh=auto_refresh,
            runner=runner,
            refresh_fn=active_refresh,
            accept_runner=accept_runner,
        )
    return _dispatch_global(
        parsed,
        auto_refresh=auto_refresh,
        runner=runner,
        refresh_fn=active_refresh,
    )
