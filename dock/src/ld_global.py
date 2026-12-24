"""Global Dock app actions: setup-models, library sweep, and low-confidence triage.

Each action runs without a dropped item (``scope: "global"`` in ``lyricsmith.dock.json``)
and emits a deterministic summary line on stdout matching its manifest rule.

Entry point assumptions: importable alone; subprocess and filesystem helpers accept
injectable seams so unit tests exercise every branch without hitting the network or host.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TextIO

import ld_tag_refresh

#: The project's main CLI dispatcher.
LYRICSMITH_SCRIPT: Final = Path(__file__).resolve().parents[2] / "lyricsmith.py"
#: Default timeout for one ``fetch-models`` step (1 hour).
FETCH_TIMEOUT_S: Final = 3600.0
#: Default timeout for a library sweep child process (4 hours).
SWEEP_TIMEOUT_S: Final = 14400.0
#: Run folder name created inside each album by ``lyricsmith album`` and ``sync``.
_RUN_DIR_NAME: Final = ".lyricsmith"
#: Outcome label written by ``sync`` when alignment confidence is too low.
_LOW_CONFIDENCE_OUTCOME: Final = "low confidence: time by hand"
#: Default music library location matching ``library_walk.DEFAULT_LIBRARY``.
_DEFAULT_LIBRARY_RELPATH: Final = Path("Music") / "Albums"


def _run_capture_subprocess(
    argv: list[str],
) -> tuple[int, str]:  # pragma: no cover - live subprocess seam
    """Run *argv* via ``bounded_run``; forward stderr and return ``(returncode, stdout)``."""
    import bounded_run

    try:
        done = bounded_run.run_bounded(argv, timeout=FETCH_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError) as error:
        print(
            f"setup-models: command failed ({type(error).__name__})",
            file=sys.stderr,
            flush=True,
        )
        return 1, ""
    if done.stderr:
        print(done.stderr, end="", file=sys.stderr, flush=True)
    return done.returncode, done.stdout


def _run_passthrough_subprocess(
    argv: list[str],
) -> int:  # pragma: no cover - live subprocess seam
    """Run *argv* inheriting stdout and stderr; return ``returncode``."""
    completed = subprocess.run(argv, check=False, timeout=SWEEP_TIMEOUT_S)
    return completed.returncode


def _tally_fetch_output(output: str, returncode: int) -> tuple[int, int]:
    """Count ready (``present``/``downloaded``) and ``failed`` rows in ``fetch-models`` output.

    Matches unindented rows emitted by ``at_models.fetch_lines`` so 4-space indented
    failure detail lines are never miscounted as status rows.
    """
    ready = 0
    failed = 0
    for line in output.splitlines():
        if not line or line[0].isspace():
            continue
        word = line.split(None, 1)[0]
        if word in ("present", "downloaded"):
            ready += 1
        elif word == "failed":
            failed += 1
    if returncode != 0 and failed == 0:
        failed = 1
    return ready, failed


def run_setup_models(
    *,
    python: str = sys.executable,
    script: Path = LYRICSMITH_SCRIPT,
    run_capture: Callable[[list[str]], tuple[int, str]] = _run_capture_subprocess,
    stream: TextIO | None = None,
) -> int:
    """Fetch pinned models for both ``transcribe`` and ``sync`` and emit a summary line."""
    out = sys.stdout if stream is None else stream
    total_ready = 0
    total_failed = 0
    for tool in ("transcribe", "sync"):
        argv = [python, str(script), tool, "--mode", "fetch-models"]
        code, output = run_capture(argv)
        if output:
            print(
                output, end="" if output.endswith("\n") else "\n", file=out, flush=True
            )
        ready, failed = _tally_fetch_output(output, code)
        total_ready += ready
        total_failed += failed
    print(
        f"models: {total_ready} ready · {total_failed} failed",
        file=out,
        flush=True,
    )
    return 1 if total_failed else 0


def run_sweep(
    *,
    library: Path | None = None,
    auto_tag_refresh: bool = False,
    python: str = sys.executable,
    script: Path = LYRICSMITH_SCRIPT,
    runner: Callable[[list[str]], int] = _run_passthrough_subprocess,
    refresh_fn: Callable[[Path], int] = ld_tag_refresh.refresh_if_enabled,
) -> int:
    """Run ``lyricsmith sweep --mode run``, optionally followed by ``tag_refresh``."""
    argv = [python, str(script), "sweep", "--mode", "run"]
    if library is not None:
        argv.extend(["--library", str(library)])
    if not auto_tag_refresh:
        return runner(argv)
    with tempfile.TemporaryDirectory(prefix="lyricsmith-sweep-") as tmp:
        changed_list = Path(tmp) / "changed.txt"
        sweep_code = runner([*argv, "--changed-list", str(changed_list)])
        refresh_code = refresh_fn(changed_list)
    return sweep_code if sweep_code != 0 else refresh_code


@dataclass(frozen=True)
class _TriageItem:
    """One track needing manual review during library triage."""

    category: str
    album: str
    track: str
    detail: str


def _newest_json(folder: Path, filename: str) -> Path | None:
    """Return the lexicographically newest ``<run_id>/<filename>`` under *folder*."""
    if not folder.is_dir():
        return None
    try:
        entries = list(folder.iterdir())
    except OSError:
        return None
    candidates = sorted(
        entry / filename
        for entry in entries
        if entry.is_dir() and (entry / filename).is_file()
    )
    return candidates[-1] if candidates else None


def _load_schema1(path: Path) -> list[Mapping[str, object]]:
    """Load a schema-1 record's ``tracks`` list, returning an empty list if unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return []
    if not isinstance(data, Mapping) or data.get("schema") != 1:
        return []
    tracks = data.get("tracks")
    if not isinstance(tracks, list):
        return []
    return [entry for entry in tracks if isinstance(entry, Mapping)]


def _triage_album_manifest(album_label: str, path: Path) -> list[_TriageItem]:
    """Extract flagged and errored tracks from an album run's ``manifest.json``."""
    items: list[_TriageItem] = []
    for track in _load_schema1(path):
        track_name = str(track.get("path", "<unknown>"))
        after = track.get("after")
        if not isinstance(after, Mapping):
            continue
        status = after.get("status")
        if status == "error":
            err = after.get("error")
            if isinstance(err, Mapping) and err.get("exc_type") == "KeyboardInterrupt":
                continue
            detail = (
                f"{err.get('stage', '?')}: {err.get('message', '?')}"
                if isinstance(err, Mapping)
                else "error"
            )
            items.append(_TriageItem("error", album_label, track_name, detail))
            continue
        check = after.get("check")
        flags = check.get("flags") if isinstance(check, Mapping) else None
        if isinstance(flags, list) and flags:
            reasons = [
                f"{flag.get('rule', '?')} ({flag.get('detail', '?')})"
                for flag in flags
                if isinstance(flag, Mapping)
            ]
            items.append(
                _TriageItem("flagged", album_label, track_name, "; ".join(reasons))
            )
    return items


def _triage_sync_record(album_label: str, path: Path) -> list[_TriageItem]:
    """Extract low-confidence and errored tracks from a sync run's ``record.json``."""
    items: list[_TriageItem] = []
    for track in _load_schema1(path):
        track_name = str(track.get("path", "<unknown>"))
        outcome = str(track.get("outcome", ""))
        reason_list = track.get("reason")
        detail = ""
        if isinstance(reason_list, list):
            parts = [
                str(entry.get("line", ""))
                for entry in reason_list
                if isinstance(entry, Mapping) and entry.get("line")
            ]
            detail = "; ".join(parts)
        if outcome == _LOW_CONFIDENCE_OUTCOME:
            items.append(
                _TriageItem(
                    "low_confidence", album_label, track_name, detail or outcome
                )
            )
        elif outcome.startswith("ERROR"):
            items.append(
                _TriageItem("error", album_label, track_name, detail or outcome)
            )
    return items


def _discover_run_roots(library: Path) -> list[Path]:
    """Find every album directory under *library* containing a ``.lyricsmith`` folder."""
    albums: list[Path] = []
    for dirpath, dirnames, _filenames in os.walk(library):
        current = Path(dirpath)
        if _RUN_DIR_NAME in dirnames:
            albums.append(current)
            dirnames.remove(_RUN_DIR_NAME)
        dirnames.sort()
    return sorted(albums)


def run_triage(
    *,
    library: Path | None = None,
    environ: Mapping[str, str] | None = None,
    stream: TextIO | None = None,
    err_stream: TextIO | None = None,
) -> int:
    """Scan *library* for low-confidence sync tracks, flagged lyrics, and errors."""
    env = os.environ if environ is None else environ
    out = sys.stdout if stream is None else stream
    err = sys.stderr if err_stream is None else err_stream
    if library is None:
        home = env.get("HOME")
        base = Path(home) if home else Path.home()
        root = base / _DEFAULT_LIBRARY_RELPATH
    else:
        root = library.expanduser()
    if not root.is_dir():
        print(f"triage: library is not a folder: {root}", file=err, flush=True)
        return 2

    albums = _discover_run_roots(root)
    items: list[_TriageItem] = []
    for album_dir in albums:
        label = album_dir.relative_to(root).as_posix()
        run_root = album_dir / _RUN_DIR_NAME
        manifest = _newest_json(run_root, "manifest.json")
        if manifest is not None:
            items.extend(_triage_album_manifest(label, manifest))
        sync_record = _newest_json(run_root / "sync", "record.json")
        if sync_record is not None:
            items.extend(_triage_sync_record(label, sync_record))

    for item in items:
        print(
            f"[{item.category}] {item.album} / {item.track}: {item.detail}",
            file=out,
            flush=True,
        )

    low_count = sum(1 for item in items if item.category == "low_confidence")
    flagged_count = sum(1 for item in items if item.category == "flagged")
    error_count = sum(1 for item in items if item.category == "error")
    print(
        f"triage: {len(albums)} albums · {low_count} low confidence · "
        f"{flagged_count} flagged · {error_count} errors",
        file=out,
        flush=True,
    )
    return 0
