"""The album tool as a child process: its command line, its bound, and the run it made.

Delegates bounded child execution (`run_child`, `ChildResult`, `ChildEnv`, `ChildRunner`,
`Spawn`, `STOP_GRACE_S`, `KILL_WAIT_S`, `CAN_FORWARD_SIGNALS`) and `new_run_ids` to
`ak_sweep_child`, keeping lyricsmith's provider-derived album timeout (`TRACK_WORST_S`,
`ALBUM_TIMEOUT_S`), `album_argv`, `read_run`, and CLI option constants here. Nothing
here prints.
"""

from __future__ import annotations

import sys
import types
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

import sweep_located  # noqa: F401 - puts album and the libraries on sys.path
import ak_sweep_child
from ak_sweep_child import KILL_WAIT_S as KILL_WAIT_S
from ak_sweep_child import STOP_GRACE_S as STOP_GRACE_S
from ak_sweep_child import ChildEnv as ChildEnv
from ak_sweep_child import ChildResult as ChildResult
from ak_sweep_child import ChildRunner as ChildRunner
from ak_sweep_child import Spawn as Spawn
from ak_sweep_child import run_child as run_child
from lyrics_bandcamp import BANDCAMP_STEP_DEADLINE_S
from lyrics_fetch import (
    CHAIN,
    PROVIDER_DEADLINE_S,
    AnswersEveryKind,
)
from lyrics_genius import genius_step_deadline_s
from lyrics_manifest import read_manifest
from lyrics_model import LyricsError, ProviderKey, Source
from lyrics_only import SEPARATOR, option_name
from lyrics_options import MODE_RUN, ONLY_FLAG
from lyrics_records import Manifest, run_folder
from lyrics_run_folders import LYRICSMITH_LAYOUT
from lyrics_run_folders import run_ids as run_ids
from lyrics_silence import SILENCE_TIMEOUT_S
from lyrics_table import build_provider_table
from lyrics_tekstowo import TEKSTOWO_STEP_DEADLINE_S
from lyrics_youtube_provider import YOUTUBE_MUSIC_STEP_DEADLINE_S

#: The lookups the album tool may make for one track: its own title, then the retry with
#: the title stripped.
_PASSES_PER_TRACK = 2
#: The whole-call bound of each step that sets its own, needing no key or network to read.
_OWN_BOUNDS: Mapping[Source, float] = {
    Source.GENIUS: genius_step_deadline_s(PROVIDER_DEADLINE_S),
    Source.BANDCAMP: BANDCAMP_STEP_DEADLINE_S,
    Source.YOUTUBE_MUSIC: YOUTUBE_MUSIC_STEP_DEADLINE_S,
    Source.TEKSTOWO: TEKSTOWO_STEP_DEADLINE_S,
}


def _pass_worst_s() -> float:
    """One pass's worst case over the album tool's chain, each call at its own bound.

    The Genius, Bandcamp, YouTube Music and Tekstowo steps retry or pace inside one
    call, so each is taken at its whole-call bound (`_OWN_BOUNDS`); every other step at
    the chain's per-call bound. An LRC provider, like YouTube Music, answers both kinds
    in one call (`AnswersEveryKind`), and its other step re-reads that answer, so it is
    counted once per pass. The LRC steps are read from the album tool's real table, which
    sends nothing when built.
    """
    lrc = build_provider_table(None)
    calls: set[Source | ProviderKey] = {
        key.source if isinstance(provider, AnswersEveryKind) else key
        for key, provider in lrc.items()
    }
    sources = dict.fromkeys(key.source for key in CHAIN)
    own = sum(_OWN_BOUNDS[source] for source in sources if source in _OWN_BOUNDS)
    return len(calls) * PROVIDER_DEADLINE_S + own


#: One track's worst case: one pass at its worst (`_pass_worst_s`) for the title's
#: lookup, and another for the stripped-title retry, which asks every provider again,
#: plus one silence measurement (a track is measured at most once).
TRACK_WORST_S = _pass_worst_s() * _PASSES_PER_TRACK + SILENCE_TIMEOUT_S
#: The tracks of a long album, which the per-album bound covers at that worst.
_LONG_ALBUM_TRACKS = 36
#: The longest one album's run may take before it is stopped.
ALBUM_TIMEOUT_S = TRACK_WORST_S * _LONG_ALBUM_TRACKS

#: The refetch pass's option, as the album tool takes it and the sweep repeats it.
REFETCH_OPTION = "--refetch-untimed"
#: The option asking again each track serving implausible lyrics: no pass of its own,
#: so the sweep hands it on in whichever pass it runs.
IMPLAUSIBLE_OPTION = "--refetch-implausible"
#: The option the sweep and the album tool each take for the list of the MP3s saved.
CHANGED_LIST_OPTION = "--changed-list"
#: The option the sweep and the album tool's fix each take for the held tracks' list.
HOLD_OPTION = "--hold-for-genius"
#: The option the sweep and the album tool's fix each take for the transcript store.
HEARD_DIR_OPTION = "--heard-dir"
#: The option the sweep and the album tool each take to leave NetEase's steps unasked.
NO_NETEASE_OPTION = "--no-netease"
#: The options the sweep and the album tool each take to leave a source unasked, as
#: (the parsed attribute, the option), in the order the chain first asks each source,
#: which is the order a child's command line ends with them.
SKIP_OPTIONS: tuple[tuple[str, str], ...] = (
    ("no_netease", NO_NETEASE_OPTION),
    ("no_bandcamp", "--no-bandcamp"),
    ("no_youtube_music", "--no-youtube-music"),
    ("no_genius", "--no-genius"),
    ("no_tekstowo", "--no-tekstowo"),
)


def album_argv(
    entry: Path,
    album: Path,
    *,
    lang: str | None,
    offline: bool,
    refetch_untimed: bool = False,
    refetch_implausible: bool = False,
    changed_list: Path | None = None,
    interpreter: str = sys.executable,
    only: Sequence[Source] = (),
    skip: Sequence[str] = (),
    mode: str = MODE_RUN,
    heard_dir: Path | None = None,
    hold_list: Path | None = None,
    track: Path | None = None,
) -> list[str]:
    """The command running the album tool at *entry* on *album*, never ``--fresh``.

    *mode* is the album tool's mode: a run by default, or the fix pass's
    ``fix-text``, which *heard_dir* names the transcript store of
    (``--heard-dir``), and *hold_list* the file the fix lists the tracks it held
    for Genius in (``--hold-for-genius``).

    *refetch_untimed* adds ``--refetch-untimed``, the refetch pass's option,
    *refetch_implausible* ``--refetch-implausible``, and *changed_list*
    ``--changed-list``, the file the child lists the MP3s it saved in; *only*, when
    not empty, ``--only-providers`` naming those providers by the album tool's own
    option names (`lyrics_only.option_name`), the revisit of an owed album; and
    *skip*, the `SKIP_OPTIONS` asked for, in their order, ends it.
    *interpreter* defaults to the one running the sweep, so the album tool gets the
    same installed packages. The album tool keeps its flags in its parser, so the
    sweep's suite parses this command, every option on, with that real parser.
    """
    argv = [interpreter, str(entry), "--album", str(album), "--mode", mode]
    if track is not None:
        argv += ["--track", str(track)]
    if heard_dir is not None:
        argv += [HEARD_DIR_OPTION, str(heard_dir)]
    if lang is not None:
        argv += ["--lang", lang]
    if offline:
        argv.append("--offline")
    if refetch_untimed:
        argv.append(REFETCH_OPTION)
    if refetch_implausible:
        argv.append(IMPLAUSIBLE_OPTION)
    if changed_list is not None:
        argv += [CHANGED_LIST_OPTION, str(changed_list)]
    if hold_list is not None:
        argv += [HOLD_OPTION, str(hold_list)]
    if only:
        argv += [ONLY_FLAG, SEPARATOR.join(option_name(source) for source in only)]
    argv += skip
    return argv


def new_run_ids(album: Path, before: frozenset[str]) -> frozenset[str]:
    """The ids of *album*'s runs that were not among *before*."""
    return ak_sweep_child.new_run_ids(album, before, LYRICSMITH_LAYOUT)


def read_run(album: Path, run_id: str) -> Manifest | None:
    """The manifest of *album*'s run *run_id*, or None when it cannot be read."""
    try:
        return read_manifest(run_folder(album, run_id))
    except (LyricsError, OSError):
        return None


if TYPE_CHECKING:  # pragma: no cover - static re-export for type checkers only
    from ak_sweep_child import CAN_FORWARD_SIGNALS as CAN_FORWARD_SIGNALS

#: Original `ak_sweep_child.CAN_FORWARD_SIGNALS` restored when a patch exits.
_ORIG_CAN_FORWARD_SIGNALS: Final[bool] = ak_sweep_child.CAN_FORWARD_SIGNALS


class _ChildModule(types.ModuleType):
    """Module proxy forwarding `CAN_FORWARD_SIGNALS` patches to `ak_sweep_child`."""

    @property
    def CAN_FORWARD_SIGNALS(self) -> bool:
        """Whether `ak_sweep_child` sends SIGINT rather than SIGTERM on timeout."""
        return ak_sweep_child.CAN_FORWARD_SIGNALS

    @CAN_FORWARD_SIGNALS.setter
    def CAN_FORWARD_SIGNALS(self, value: bool) -> None:
        ak_sweep_child.CAN_FORWARD_SIGNALS = value

    @CAN_FORWARD_SIGNALS.deleter
    def CAN_FORWARD_SIGNALS(self) -> None:
        ak_sweep_child.CAN_FORWARD_SIGNALS = _ORIG_CAN_FORWARD_SIGNALS


sys.modules[__name__].__class__ = _ChildModule
