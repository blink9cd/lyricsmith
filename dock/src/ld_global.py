"""Global Dock app actions: setup-models, fetch-large-model, sweep modes, rescan, triage.

Child-process lifecycle helpers live in ``ld_child`` and triage scanning lives in
``ld_triage``; both are re-exported here so existing importers keep working unchanged.
"""

from __future__ import annotations

import re
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, TextIO

_READER_DIR = str(Path(__file__).resolve().parents[2] / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(entry for entry in sys.path if entry != _READER_DIR)]

import lyricsmith_project  # noqa: E402 - import follows the sys.path bootstrap above

lyricsmith_project.add_shared_libraries()

import ld_child  # noqa: E402 - sibling src/ module
import ld_record  # noqa: E402 - sibling src/ module
import ld_sweep_record  # noqa: E402 - sibling src/ module
import ld_tag_refresh  # noqa: E402 - sibling src/ module
import ld_triage  # noqa: E402 - sibling src/ module

# Re-exported child and triage helpers keep existing callers and tests compatible.
CAN_FORWARD_SIGNALS = ld_child.CAN_FORWARD_SIGNALS
STOP_GRACE_S: Final = ld_child.STOP_GRACE_S
KILL_WAIT_S: Final = ld_child.KILL_WAIT_S
EXIT_INTERRUPTED: Final = ld_child.EXIT_INTERRUPTED
run_streaming_child = ld_child.run_streaming_child
_kill_process_tree = ld_child._kill_process_tree
MAX_TRIAGE_JSON_BYTES: Final = ld_triage.MAX_TRIAGE_JSON_BYTES
_newest_json = ld_triage._newest_json


def run_graceful_child(
    argv: Sequence[str],
    *,
    timeout: float,
    stop_grace_s: float = STOP_GRACE_S,
    kill_wait_s: float = KILL_WAIT_S,
    popen: Callable[[list[str]], ld_child._Process] = ld_child._spawn_in_group,
    kill_tree: Callable[[int], None] = ld_child._kill_process_tree,
    err_stream: TextIO | None = None,
) -> int:
    """Delegate to ``ld_child.run_graceful_child`` honoring ``CAN_FORWARD_SIGNALS``."""
    return ld_child.run_graceful_child(
        argv,
        timeout=timeout,
        stop_grace_s=stop_grace_s,
        kill_wait_s=kill_wait_s,
        can_forward=CAN_FORWARD_SIGNALS,
        popen=popen,
        kill_tree=kill_tree,
        err_stream=err_stream,
    )


def run_triage(
    *,
    library: Path | None = None,
    environ: Mapping[str, str] | None = None,
    stream: TextIO | None = None,
    err_stream: TextIO | None = None,
) -> int:
    """Delegate library triage to ``ld_triage.run_triage`` honoring ``MAX_TRIAGE_JSON_BYTES``."""
    return ld_triage.run_triage(
        library=library,
        environ=environ,
        stream=stream,
        err_stream=err_stream,
        max_json_bytes=MAX_TRIAGE_JSON_BYTES,
    )


#: The project's main CLI dispatcher.
LYRICSMITH_SCRIPT: Final = Path(__file__).resolve().parents[2] / "lyricsmith.py"
#: Default timeout for one ``fetch-models`` step (under manifest 3600s).
FETCH_TIMEOUT_S: Final = ld_child.budget_for_action("setup-models").timeout
#: Timeout for downloading ``ggml-large-v3.bin`` (under manifest 14400s).
LARGE_FETCH_TIMEOUT_S: Final = ld_child.budget_for_action("fetch-large-model").timeout
#: Default timeout for a library sweep child process (under manifest 14400s).
SWEEP_TIMEOUT_S: Final = ld_child.budget_for_action("sweep").timeout
#: Full large-v3 Whisper model name for optional ``fetch-large-model`` action.
LARGE_MODEL_NAME: Final = "ggml-large-v3.bin"

_RESCAN_SUMMARY_RE: Final = re.compile(
    r"^rescan: (\d+) synced · (\d+) unsynced · (\d+) missing · (\d+) skipped · (\d+) errors$"
)


def _run_capture_subprocess(
    argv: list[str],
    *,
    timeout: float = FETCH_TIMEOUT_S,
    stop_grace_s: float = ld_child.SHORT_STOP_GRACE_S,
    kill_wait_s: float = ld_child.SHORT_KILL_WAIT_S,
    action_label: str = "setup-models",
    out_stream: TextIO | None = None,
) -> tuple[int, str]:  # pragma: no cover - live subprocess seam
    """Run *argv* via ``run_streaming_child`` with graceful SIGINT stop."""
    try:
        code, lines, _stderr = ld_child.run_streaming_child(
            argv,
            timeout=timeout,
            stop_grace_s=stop_grace_s,
            kill_wait_s=kill_wait_s,
            out_stream=out_stream,
        )
    except OSError as error:
        print(
            f"{action_label}: command failed ({type(error).__name__})",
            file=sys.stderr,
            flush=True,
        )
        return 1, ""
    return code, "\n".join(lines) + ("\n" if lines else "")


def _run_passthrough_subprocess(
    argv: list[str],
    *,
    budget: ld_child.ChildBudget | None = None,
) -> tuple[int, list[str]]:  # pragma: no cover - live subprocess seam
    """Run *argv* streaming stdout live and returning ``(returncode, stdout_lines)``."""
    active = ld_child.budget_for_action("sweep") if budget is None else budget
    try:
        code, lines, _stderr = ld_child.run_streaming_child(
            argv,
            timeout=active.timeout,
            stop_grace_s=active.stop_grace_s,
            kill_wait_s=active.kill_wait_s,
        )
    except OSError as error:
        print(
            f"lyricsmith: command failed ({type(error).__name__})",
            file=sys.stderr,
            flush=True,
        )
        return 1, []
    return code, lines


def _parse_fetch_rows(
    tool: str, output: str, returncode: int, retry_action: str
) -> tuple[int, int, list[ld_record.ItemDict]]:
    """Parse ``fetch-models`` stdout into counts and schema-1 record rows."""
    ready = 0
    failed = 0
    items: list[ld_record.ItemDict] = []
    pending_name: str | None = None
    pending_status: str | None = None
    pending_details: list[str] = []

    def _flush() -> None:
        nonlocal pending_name, pending_status, pending_details
        if pending_name is None or pending_status is None:
            return
        if pending_status in ("present", "downloaded"):
            items.append(
                ld_record.make_item(
                    pending_name,
                    "ok",
                    badge=pending_status,
                    detail=f"{tool}: {pending_status}",
                )
            )
        else:
            items.append(
                ld_record.make_item(
                    pending_name,
                    "fail",
                    badge="failed",
                    detail="; ".join(pending_details) or f"{tool}: download failed",
                    action=ld_record.run_global("Retry setup", retry_action),
                )
            )
        pending_name = None
        pending_status = None
        pending_details = []

    for line in output.splitlines():
        if not line:
            continue
        if line[0].isspace():
            if pending_name is not None:
                pending_details.append(line.strip())
            continue
        parts = line.split(None, 1)
        word = parts[0]
        if word in ("present", "downloaded", "failed"):
            _flush()
            pending_status = word
            pending_name = parts[1].strip() if len(parts) > 1 else tool
            if word in ("present", "downloaded"):
                ready += 1
            else:
                failed += 1
    _flush()
    if returncode != 0 and failed == 0:
        failed = 1
        items.append(
            ld_record.make_item(
                tool,
                "fail",
                badge=f"exit {returncode}",
                detail=f"{tool} fetch-models exited {returncode}",
                action=ld_record.run_global("Retry setup", retry_action),
            )
        )
    return ready, failed, items


def run_setup_models(
    *,
    whisper_model: str | None = None,
    python: str = sys.executable,
    script: Path = LYRICSMITH_SCRIPT,
    run_capture: Callable[[list[str]], tuple[int, str]] | None = None,
    stream: TextIO | None = None,
) -> int:
    """Fetch pinned models (or one named *whisper_model*) and emit a ``dock-record:``."""
    out = sys.stdout if stream is None else stream
    retry_action = "fetch-large-model" if whisper_model else "setup-models"
    title = f"Fetch {whisper_model}" if whisper_model else "Setup models"
    budget = ld_child.budget_for_action(retry_action)
    tools: tuple[tuple[str, list[str]], ...] = (
        (
            (
                "transcribe",
                [
                    python,
                    str(script),
                    "transcribe",
                    "--mode",
                    "fetch-models",
                    "--whisper-model",
                    whisper_model,
                ],
            ),
        )
        if whisper_model
        else (
            (
                "transcribe",
                [python, str(script), "transcribe", "--mode", "fetch-models"],
            ),
            ("sync", [python, str(script), "sync", "--mode", "fetch-models"]),
        )
    )
    total_ready = 0
    total_failed = 0
    items: list[ld_record.ItemDict] = []
    interrupted = False
    for tool, argv in tools:
        if run_capture is None:
            code, output = _run_capture_subprocess(
                argv,
                timeout=budget.timeout,
                stop_grace_s=budget.stop_grace_s,
                kill_wait_s=budget.kill_wait_s,
                action_label=retry_action,
                out_stream=out,
            )
        else:
            code, output = run_capture(argv)
            if output:
                print(
                    output,
                    end="" if output.endswith("\n") else "\n",
                    file=out,
                    flush=True,
                )
        if code == ld_child.EXIT_INTERRUPTED:
            ready, failed, parsed = _parse_fetch_rows(tool, output, 0, retry_action)
            total_ready += ready
            total_failed += failed
            items.extend(parsed)
            items.append(
                ld_record.make_item(
                    tool,
                    "info",
                    badge="interrupted",
                    detail=f"{tool} fetch-models was stopped",
                )
            )
            interrupted = True
            break
        ready, failed, parsed = _parse_fetch_rows(tool, output, code, retry_action)
        total_ready += ready
        total_failed += failed
        items.extend(parsed)
    summary = f"models: {total_ready} ready · {total_failed} failed"
    print(summary, file=out, flush=True)
    print(ld_record.format_record(title, summary, items), file=out, flush=True)
    if interrupted:
        return ld_child.EXIT_INTERRUPTED
    return 1 if total_failed else 0


_sweep_record_and_summary = ld_sweep_record.sweep_record_and_summary


def run_sweep(
    *,
    mode: str = "run",
    library: Path | None = None,
    auto_tag_refresh: bool = False,
    lang: str | None = None,
    refetch_untimed: bool = False,
    refetch_implausible: bool = False,
    offline: bool = False,
    skip_flags: Sequence[str] = (),
    python: str = sys.executable,
    script: Path = LYRICSMITH_SCRIPT,
    runner: Callable[[list[str]], int | tuple[int, list[str]]] | None = None,
    refresh_fn: Callable[[Path], int] = ld_tag_refresh.refresh_if_enabled,
    stream: TextIO | None = None,
) -> int:
    """Run ``lyricsmith sweep --mode <mode>``, emit summary line and ``dock-record:``."""
    out = sys.stdout if stream is None else stream
    action_name = "sweep" if mode == "run" else f"sweep-{mode}"
    budget = ld_child.budget_for_action(action_name)
    active_runner: Callable[[list[str]], int | tuple[int, list[str]]] = (
        (lambda cmd: _run_passthrough_subprocess(cmd, budget=budget))
        if runner is None
        else runner
    )
    argv = [python, str(script), "sweep", "--mode", mode]
    if mode == "accept":
        argv.append("--apply")
    if library is not None:
        argv.extend(["--library", str(library)])
    if mode in ("run", "survey"):
        if lang:
            argv.extend(["--lang", lang])
        if refetch_untimed:
            argv.append("--refetch-untimed")
        if refetch_implausible:
            argv.append("--refetch-implausible")
    if mode == "run":
        if offline:
            argv.append("--offline")
        argv.extend(skip_flags)
    if mode == "run" and auto_tag_refresh:
        with tempfile.TemporaryDirectory(prefix="lyricsmith-sweep-") as tmp:
            changed_list = Path(tmp) / "changed.txt"
            raw = active_runner([*argv, "--changed-list", str(changed_list)])
            sweep_code, lines = raw if isinstance(raw, tuple) else (raw, [])
            refresh_code = (
                0
                if sweep_code == ld_child.EXIT_INTERRUPTED
                else refresh_fn(changed_list)
            )
        code = sweep_code if sweep_code != 0 else refresh_code
    else:
        raw = active_runner(argv)
        code, lines = raw if isinstance(raw, tuple) else (raw, [])
    summary, record = _sweep_record_and_summary(mode, lines, library, code=code)
    print(summary, file=out, flush=True)
    print(record, file=out, flush=True)
    return code


_safe_rescan_reveal = ld_sweep_record._safe_rescan_reveal


def run_rescan(
    *,
    library: Path | None = None,
    auto_tag_refresh: bool = False,
    rescan_days: int | None = None,
    rescan_kinds: str | None = None,
    ignore_history: bool = False,
    dry_run: bool = False,
    lang: str | None = None,
    skip_flags: Sequence[str] = (),
    python: str = sys.executable,
    script: Path = LYRICSMITH_SCRIPT,
    runner: Callable[[list[str]], int | tuple[int, list[str]]] | None = None,
    refresh_fn: Callable[[Path], int] = ld_tag_refresh.refresh_if_enabled,
    stream: TextIO | None = None,
) -> int:
    """Run ``lyricsmith sweep --mode rescan`` and emit a ``dock-record:``."""
    out = sys.stdout if stream is None else stream
    budget = ld_child.budget_for_action("rescan")
    active_runner: Callable[[list[str]], int | tuple[int, list[str]]] = (
        (lambda cmd: _run_passthrough_subprocess(cmd, budget=budget))
        if runner is None
        else runner
    )
    argv = [python, str(script), "sweep", "--mode", "rescan"]
    if library is not None:
        argv.extend(["--library", str(library)])
    if rescan_days is not None:
        argv.extend(["--since", str(rescan_days)])
    if rescan_kinds is not None:
        argv.extend(["--rescan-kinds", rescan_kinds])
    if ignore_history:
        argv.append("--ignore-history")
    if dry_run:
        argv.append("--dry-run")
    if lang:
        argv.extend(["--lang", lang])
    argv.extend(skip_flags)
    if auto_tag_refresh and not dry_run:
        with tempfile.TemporaryDirectory(prefix="lyricsmith-rescan-") as tmp:
            changed_list = Path(tmp) / "changed.txt"
            raw = active_runner([*argv, "--changed-list", str(changed_list)])
            rescan_code, lines = raw if isinstance(raw, tuple) else (raw, [])
            refresh_code = (
                0
                if rescan_code == ld_child.EXIT_INTERRUPTED
                else refresh_fn(changed_list)
            )
        code = rescan_code if rescan_code != 0 else refresh_code
    else:
        raw = active_runner(argv)
        code, lines = raw if isinstance(raw, tuple) else (raw, [])
    lib_root = ld_sweep_record._library_root(library)
    items: list[ld_record.ItemDict] = []
    if code == 0:
        summary = "rescan complete"
    elif code == ld_child.EXIT_INTERRUPTED:
        summary = "rescan interrupted"
    else:
        summary = f"exited {code}"
    matched_summary = False
    for line in lines:
        if line.startswith("due: "):
            target = line.removeprefix("due: ")
            items.append(
                ld_record.make_item(
                    Path(target).name,
                    "info",
                    badge="due",
                    detail=target,
                    action=_safe_rescan_reveal(lib_root, target),
                )
            )
        elif _RESCAN_SUMMARY_RE.match(line):
            summary = line
            matched_summary = True
    if not matched_summary:
        err_n = 1 if code not in (0, ld_child.EXIT_INTERRUPTED) else 0
        print(
            f"rescan: 0 synced · 0 unsynced · 0 missing · 0 skipped · {err_n} errors",
            file=out,
            flush=True,
        )
    if not items:
        status: ld_record.Status = (
            "ok"
            if code == 0
            else ("info" if code == ld_child.EXIT_INTERRUPTED else "fail")
        )
        badge = "interrupted" if code == ld_child.EXIT_INTERRUPTED else f"exit {code}"
        items.append(
            ld_record.make_item(
                "Rescan result",
                status,
                badge=badge,
                detail=summary,
            )
        )
    print(
        ld_record.format_record("Rescan missing", summary, items),
        file=out,
        flush=True,
    )
    return code
