"""Dispatch item and global Dock actions to ``lyricsmith.py`` and companion helpers.

Called internally by ``dock.py`` via ``--dispatch <mode>`` from ``lyricsmith.dock.json``.
Item modes take ``--item`` (an album folder or supported audio track); global modes take
no ``--item``. Optional Settings values are forwarded only to modes that accept them.
When ``--auto-tag-refresh`` or ``[tag_refresh] auto = true`` is active, write modes pass
a temporary ``--changed-list`` file and run ``tag_refresh`` afterward if tracks changed.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

import help_formatter
import ld_argv
import ld_child
import ld_config_admin
import ld_config_toml
import ld_doctor
import ld_global
import ld_record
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
    "sweep-accept",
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
#: Default timeout for an item-scoped child process (under manifest 3600s).
_ITEM_TIMEOUT_S: Final = ld_child.budget_for_action("run").timeout
#: Timeout for a sync/words/transcribe child process (under manifest 7200s).
_SYNC_TIMEOUT_S: Final = ld_child.budget_for_action("sync").timeout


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
    parser.add_argument("--clear-auto-tag-refresh", action="store_true", default=False)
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


def _run_budgeted(argv: list[str], budget: ld_child.ChildBudget) -> int:
    """Run *argv* via ``_run_child_argv`` with *budget*'s timeout and grace limits."""
    return _run_child_argv(
        argv,
        timeout=budget.timeout,
        stop_grace_s=budget.stop_grace_s,
        kill_wait_s=budget.kill_wait_s,
    )


def _exec_argv(argv: list[str], *, budget: ld_child.ChildBudget | None = None) -> int:
    """Replace this process with *argv* on POSIX, or run a child process on Windows."""
    try:
        if sys.platform == "win32":
            return (
                _run_child_argv(argv) if budget is None else _run_budgeted(argv, budget)
            )
        os.execv(argv[0], argv)  # pragma: only-on posix
    except OSError as error:
        print(
            f"error: could not execute {argv[0]}: {type(error).__name__}",
            file=sys.stderr,
        )
        return 2
    return 0  # pragma: no cover - os.execv does not return on success


def _run_child_argv(
    argv: list[str],
    *,
    timeout: float = _ITEM_TIMEOUT_S,
    stop_grace_s: float = ld_child.STOP_GRACE_S,
    kill_wait_s: float = ld_child.KILL_WAIT_S,
) -> int:  # pragma: no cover - live subprocess seam swapped in tests
    """Run *argv* as a child process so post-write tag_refresh can execute afterward."""
    return ld_global.run_graceful_child(
        argv,
        timeout=timeout,
        stop_grace_s=stop_grace_s,
        kill_wait_s=kill_wait_s,
    )


_run_accept_with_refusals = ld_child.run_accept_with_refusals


def _default_accept_stream(
    argv: list[str],
    *,
    budget: ld_child.ChildBudget | None = None,
) -> tuple[int, list[str]]:  # pragma: no cover - live subprocess seam
    """Run ``accept`` streaming stdout live and capturing bounded stdout lines."""
    active = ld_child.budget_for_action("accept") if budget is None else budget
    try:
        code, lines, _stderr = ld_global.run_streaming_child(
            argv,
            timeout=active.timeout,
            stop_grace_s=active.stop_grace_s,
            kill_wait_s=active.kill_wait_s,
        )
    except OSError as error:
        print(f"error: could not run accept ({type(error).__name__})", file=sys.stderr)
        return 1, []
    return code, lines


def _item_argv(
    mode: str,
    item: Path,
    *,
    python: str = sys.executable,
    changed_list: Path | None = None,
    parsed: argparse.Namespace | None = None,
) -> list[str]:
    """Build the child argv for any item-scoped dispatch mode."""
    if mode in SYNC_MODES:
        return sync_argv(mode, item, changed_list=changed_list, parsed=parsed)
    if mode == "transcribe":
        return transcribe_argv(
            item, python=python, changed_list=changed_list, parsed=parsed
        )
    return album_argv(mode, item, changed_list=changed_list, parsed=parsed)


def _home_base() -> Path:
    """Resolve HOME from ``os.environ``, falling back to ``Path.home()``."""
    home = os.environ.get("HOME")
    return Path(home) if home else Path.home()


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
    conflict = ld_argv.validate_settings(parsed)
    if conflict is not None:
        print(conflict, file=sys.stderr)
        return 2
    mode = parsed.dispatch
    python = sys.executable
    if mode == "transcribe" and parsed.vocals:
        sync_py = ld_argv.resolve_sync_python()
        if not sync_py or not ld_config_admin._is_valid_sync_path(Path(sync_py)):
            print(
                "error: transcribe --vocals requires an executable sync Python "
                "environment (set Sync Python in Settings and run Apply sync Python)",
                file=sys.stderr,
            )
            return 2
        python = sync_py
    if mode in ("accept", "accept-preview", "prune") and _is_track_item(parsed.item):
        print(
            f"note: {mode} operates on the whole album folder "
            f"({parsed.item.parent.name}), not just {parsed.item.name}",
            file=sys.stderr,
            flush=True,
        )
    try:
        if mode in ("accept", "accept-preview") and runner is None:
            budget = ld_child.budget_for_action(mode)
            stream_fn: Callable[[list[str]], tuple[int, list[str]]] = (
                (lambda argv: _default_accept_stream(argv, budget=budget))
                if accept_runner is None
                else accept_runner
            )
            return _run_accept_with_refusals(
                _item_argv(mode, parsed.item, parsed=parsed), stream_runner=stream_fn
            )
        if auto_refresh and mode in ("run", "undo", "strip", *SYNC_MODES, "transcribe"):
            budget = ld_child.budget_for_action(mode)
            child_runner: Callable[[list[str]], int] = (
                (lambda argv: _run_budgeted(argv, budget)) if runner is None else runner
            )
            with tempfile.TemporaryDirectory(prefix="lyricsmith-item-") as tmp:
                changed_list = Path(tmp) / "changed.txt"
                code = child_runner(
                    _item_argv(
                        mode,
                        parsed.item,
                        python=python,
                        changed_list=changed_list,
                        parsed=parsed,
                    )
                )
                refresh_code = (
                    0 if code == ld_child.EXIT_INTERRUPTED else refresh_fn(changed_list)
                )
            return code if code != 0 else refresh_code
        budget = ld_child.budget_for_action(mode)
        exec_runner: Callable[[list[str]], int] = (
            (lambda argv: _exec_argv(argv, budget=budget)) if runner is None else runner
        )
        return exec_runner(_item_argv(mode, parsed.item, python=python, parsed=parsed))
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


def _optional_path(value: str | None) -> Path | None:
    """Convert a non-empty string option into a ``Path``, else ``None``."""
    return Path(value) if value else None


def _read_dock_settings() -> dict[str, object]:
    """Return stored ``tool-settings.json`` values, or ``{}`` when absent."""
    state = dk_spool.state_dir("lyricsmith", _home_base())
    return dict(dk_settings_values.read_values(state))


_resolve_setting_for_apply = ld_config_toml.resolve_setting_for_apply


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
        clear_only = (
            bool(
                parsed.clear_no_lyrics_genres
                or parsed.clear_tag_refresh_script
                or parsed.clear_auto_tag_refresh
            )
            and parsed.no_lyrics_genres is None
            and parsed.tag_refresh_script is None
            and not parsed.auto_tag_refresh
        )
        try:
            stored: dict[str, object] | None = (
                None if clear_only else _read_dock_settings()
            )
        except dk_settings_values.SettingsFileError as error:
            summary = "config-settings: 0 updated · 1 failed"
            item = ld_record.make_item(
                "tool-settings.json",
                "fail",
                badge="corrupt",
                detail=f"Cannot read Dock settings: {error}",
            )
            print(summary, flush=True)
            print(
                ld_record.format_record("Apply config settings", summary, [item]),
                flush=True,
            )
            return 1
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
        stored_auto = stored.get("auto_tag_refresh") if stored is not None else None
        auto_val: bool | None = (
            True
            if parsed.auto_tag_refresh
            else (stored_auto if isinstance(stored_auto, bool) else None)
        )
        return ld_config_admin.run_apply_config_settings(
            no_lyrics_genres=no_lyrics,
            auto_tag_refresh=auto_val,
            clear_auto_tag_refresh=bool(parsed.clear_auto_tag_refresh),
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
    if mode in ("sweep", "sweep-survey", "sweep-silence", "sweep-accept"):
        conflict = ld_argv.validate_settings(parsed)
        if conflict is not None:
            print(conflict, file=sys.stderr)
            return 2
        sweep_mode = "run" if mode == "sweep" else mode.removeprefix("sweep-")
        sweep_kwargs = dict(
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
        if runner is None:  # pragma: no cover - live subprocess path
            return ld_global.run_sweep(**sweep_kwargs)  # type: ignore[arg-type]
        return ld_global.run_sweep(**sweep_kwargs, runner=runner)  # type: ignore[arg-type]
    if mode == "rescan":
        conflict = ld_argv.validate_settings(parsed)
        if conflict is not None:
            print(conflict, file=sys.stderr)
            return 2
        rescan_kwargs = dict(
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
        if runner is None:  # pragma: no cover - live subprocess path
            return ld_global.run_rescan(**rescan_kwargs)  # type: ignore[arg-type]
        return ld_global.run_rescan(**rescan_kwargs, runner=runner)  # type: ignore[arg-type]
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
        parsed, auto_refresh=auto_refresh, runner=runner, refresh_fn=active_refresh
    )
