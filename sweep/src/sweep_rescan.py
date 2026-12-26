"""On-demand rescan of tracks missing lyrics (or untimed) using ``checked.json``.

Surveys a library offline, filters candidate tracks through the per-track last-checked
record in ``<state_root>/lyricsmith/checked.json``, and runs ``album --track`` on each due
track with pause, stop-rule, and optional ``--changed-list`` unioning.

Entry point assumptions: invoked by ``sweep.py --mode rescan`` through
``sweep_more_modes.RUNNERS``. All subprocess, sleep, clock, and environment access comes
through the ``Wiring`` passed by ``sweep.py``.
"""

from __future__ import annotations

import argparse
import contextlib
import math
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Final, Protocol

import sweep_located  # noqa: F401 - puts album and shared libraries on sys.path
import album
import album_kit
import lyrics_album
import lyrics_checked
import lyrics_inventory
import sweep_changed
import sweep_child
import sweep_ledger
import sweep_lock
import sweep_survey
from lyrics_inventory import TrackLyricsKind
from stdio_utf8 import spell_unsafe
from sweep_child import ChildResult

#: Default cooldown in days before a checked track is rescanned.
DEFAULT_SINCE_DAYS: Final = 90.0
#: Default track kinds rescanned when ``--rescan-kinds`` is omitted.
DEFAULT_RESCAN_KINDS: Final = "missing"
#: Valid tokens for ``--rescan-kinds``.
VALID_RESCAN_KINDS: Final = frozenset({"missing", "untimed"})
#: Per-track child timeout when rescanning one track via ``album --track``.
TRACK_TIMEOUT_S: Final = 600.0
#: Standard exit codes matching ``sweep.py``.
EXIT_OK: Final = 0
EXIT_ERRORS: Final = 1
EXIT_SETUP: Final = 2
EXIT_INTERRUPTED: Final = 130
#: Provider opt-out attributes mapped to their CLI flags.
_SKIP_FLAGS: Final[tuple[tuple[str, str], ...]] = (
    ("no_netease", "--no-netease"),
    ("no_bandcamp", "--no-bandcamp"),
    ("no_youtube_music", "--no-youtube-music"),
    ("no_genius", "--no-genius"),
    ("no_tekstowo", "--no-tekstowo"),
)


#: Default album entry script beside this tool.
ALBUM_ENTRY: Final = Path(album.__file__).resolve()


class RescanWiring(Protocol):
    """Minimal wiring surface `rescan_mode` reads from ``sweep.Wiring``."""

    def run_child(self, argv: Sequence[str], timeout: float) -> ChildResult:
        """Run an album child process bounded by *timeout*."""

    def sleep(self, seconds: float) -> None:
        """Pause between tracks."""

    def now(self) -> datetime:
        """Return the current timestamp."""


@dataclass(frozen=True)
class RescanCandidate:
    """One track eligible for rescanning, with its parent album and pre-run kind."""

    album: Path
    track: Path
    kind: TrackLyricsKind


def since_value(text: str) -> float:
    """Parse ``--since`` as a finite, non-negative number of days."""
    try:
        value = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            f"--since must be a number of days: {text!r}"
        ) from error
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(f"--since must be 0 or greater: {text!r}")
    return value


def parse_rescan_kinds(text: str) -> frozenset[str]:
    """Parse ``--rescan-kinds`` as a comma- or plus-separated subset of ``missing,untimed``."""
    parts = frozenset(
        part.strip().lower()
        for part in text.replace("+", ",").split(",")
        if part.strip()
    )
    if not parts or not parts <= VALID_RESCAN_KINDS:
        allowed = ",".join(sorted(VALID_RESCAN_KINDS))
        raise argparse.ArgumentTypeError(
            f"--rescan-kinds must name one or more of {allowed}: {text!r}"
        )
    return parts


def _notice(text: str) -> None:
    """Write one control-escaped notice line to stderr."""
    print(spell_unsafe(text), file=sys.stderr)


def collect_candidates(
    library: Path,
    *,
    lang: str,
    kinds: frozenset[str],
    on_skip: Callable[[str], None] = _notice,
    on_linked: Callable[[str], None] = _notice,
) -> list[RescanCandidate]:
    """Walk *library* offline and return tracks matching *kinds*."""
    want_missing = "missing" in kinds
    want_untimed = "untimed" in kinds
    candidates: list[RescanCandidate] = []
    for album_dir in sweep_survey.contained_albums(
        library, on_skip=on_skip, on_linked=on_linked
    ):
        try:
            discovered = lyrics_album.discover_tracks(album_dir)
        except lyrics_album.AlbumUnusableError as error:
            on_skip(f"skipped {album_dir}: {error}")
            continue
        for track in discovered.tracks:
            try:
                kind = lyrics_inventory.classify_track(
                    track, album=album_dir, lang=lang
                )
            # Per-track boundary matching sweep_survey: a malformed tag, sidecar,
            # or unreadable file belongs to this track alone; keep scanning.
            except Exception:
                continue
            if (kind is TrackLyricsKind.NONE and want_missing) or (
                kind is TrackLyricsKind.UNTIMED and want_untimed
            ):
                candidates.append(RescanCandidate(album_dir, track, kind))
    return candidates


def partition_due(
    candidates: Sequence[RescanCandidate],
    records: Mapping[str, lyrics_checked.CheckedRecord],
    *,
    now: datetime,
    since_days: float,
    ignore_history: bool,
) -> tuple[list[RescanCandidate], int]:
    """Split *candidates* into due tracks and the count skipped by history."""
    due: list[RescanCandidate] = []
    skipped = 0
    for candidate in candidates:
        record = records.get(lyrics_checked.track_key(candidate.track))
        if lyrics_checked.is_due(
            record, now=now, since_days=since_days, ignore_history=ignore_history
        ):
            due.append(candidate)
        else:
            skipped += 1
    return due, skipped


def _skip_flags(args: argparse.Namespace) -> tuple[str, ...]:
    """Return provider opt-out flags requested on *args*."""
    return tuple(flag for attr, flag in _SKIP_FLAGS if getattr(args, attr, None))


def _summary_line(
    synced: int, unsynced: int, missing: int, skipped: int, errors: int
) -> str:
    """Format the summary line read by the Dock app's ``rescan`` rule."""
    return (
        f"rescan: {synced} synced · {unsynced} unsynced · "
        f"{missing} missing · {skipped} skipped · {errors} errors"
    )


def _classify_after(track: Path, album_dir: Path, lang: str) -> TrackLyricsKind | None:
    """Re-classify *track* after an ``album`` run; return None if unreadable."""
    try:
        return lyrics_inventory.classify_track(track, album=album_dir, lang=lang)
    # Per-track boundary matching sweep_survey: unreadable tags or sidecars count as an error.
    except Exception:
        return None


def _run_due_tracks(
    due: Sequence[RescanCandidate],
    *,
    args: argparse.Namespace,
    wiring: RescanWiring,
    lang: str,
    union: album_kit.ak_changed.ChangedUnion | None,
) -> tuple[int, int, int, int, bool]:
    """Run ``album --track`` on each due track; return counts and interrupted flag."""
    synced = unsynced = missing = errors = streak = 0
    skip = _skip_flags(args)
    pause_s = float(args.pause_seconds)
    stop_after = int(args.stop_after)
    for index, candidate in enumerate(due):
        if index > 0 and pause_s > 0:
            try:
                wiring.sleep(pause_s)
            except KeyboardInterrupt:
                return synced, unsynced, missing, errors, True
        child_list = (
            union.child_list(candidate.album, f"rescan-{index}")
            if union is not None
            else None
        )
        argv = sweep_child.album_argv(
            ALBUM_ENTRY,
            candidate.album,
            track=candidate.track,
            lang=args.lang,
            offline=False,
            refetch_untimed=candidate.kind is TrackLyricsKind.UNTIMED,
            changed_list=child_list,
            skip=skip,
        )
        try:
            child = wiring.run_child(argv, TRACK_TIMEOUT_S)
        except KeyboardInterrupt:
            return synced, unsynced, missing, errors, True
        if union is not None:
            started = not (child.exit_code is None and child.pid is None)
            union.absorb(candidate.album, started=started)
        if child.interrupted or child.exit_code == EXIT_INTERRUPTED:
            return synced, unsynced, missing, errors, True
        if child.timed_out or child.exit_code != 0:
            errors += 1
            streak += 1
            if streak >= stop_after:
                _notice(f"rescan stopped after {streak} consecutive failures")
                break
            continue
        streak = 0
        after = _classify_after(candidate.track, candidate.album, lang)
        if after is TrackLyricsKind.SYNCED:
            synced += 1
        elif after is TrackLyricsKind.UNTIMED:
            unsynced += 1
        elif after is TrackLyricsKind.NONE:
            missing += 1
        else:
            errors += 1
    return synced, unsynced, missing, errors, False


def rescan_mode(
    args: argparse.Namespace, library: Path, wiring: object, _words: object
) -> int:
    """Run ``sweep --mode rescan`` over *library*; return the exit code."""
    typed_wiring: RescanWiring = wiring  # type: ignore[assignment]
    lang = args.lang or album.DEFAULT_LANG
    kinds = parse_rescan_kinds(args.rescan_kinds)
    try:
        records = lyrics_checked.load_checked(lyrics_checked.checked_path(os.environ))
    except lyrics_checked.CheckedError as error:
        _notice(f"rescan: {error}")
        return EXIT_SETUP
    candidates = collect_candidates(library, lang=lang, kinds=kinds)
    now = typed_wiring.now().astimezone(timezone.utc)
    due, skipped = partition_due(
        candidates,
        records,
        now=now,
        since_days=float(args.since),
        ignore_history=bool(args.ignore_history),
    )
    if args.limit is not None:
        due = due[: args.limit]
    if args.dry_run:
        for candidate in due:
            print(spell_unsafe(f"due: {candidate.track}"), file=sys.stdout)
        print(_summary_line(0, 0, len(due), skipped, 0), file=sys.stdout)
        return EXIT_OK
    ledger = sweep_ledger.ledger_path(library, os.environ)
    try:
        with contextlib.ExitStack() as stack:
            stack.enter_context(sweep_lock.held(sweep_lock.lock_path(ledger)))
            union = (
                stack.enter_context(
                    sweep_changed.changed_union(args.changed_list, _notice)
                )
                if args.changed_list is not None
                else None
            )
            synced, unsynced, missing, errors, interrupted = _run_due_tracks(
                due, args=args, wiring=typed_wiring, lang=lang, union=union
            )
    except (
        sweep_lock.SweepLockError,
        album_kit.ak_changed.ChangedListError,
    ) as error:
        _notice(f"rescan: {error}")
        return EXIT_SETUP
    union_error = union.error if union is not None else None
    if union_error is not None:
        _notice(union_error)
        errors += 1
    print(_summary_line(synced, unsynced, missing, skipped, errors), file=sys.stdout)
    if interrupted:
        return EXIT_INTERRUPTED
    return EXIT_ERRORS if errors > 0 else EXIT_OK
