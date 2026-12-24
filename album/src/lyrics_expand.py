"""An expansion's rules: the staged ``.lrc`` read, the guard that it only adds copies, the write.

``sweep --mode expand`` copies into a machine-timed text each whole line its transcript
sings again, has sync time the expanded text on a staged copy of the track, and hands
the staged ``.lrc`` to ``--mode expand`` (`lyrics_expand_mode`). These are the rules that
mode and its per-track step (`lyrics_expand_step`) share:

- `read_staged` reads ``--lrc-from`` as any sidecar is read (bounded, UTF-8), with its
  lyrics and its machine label.
- `judge_staged` gives the staged lyrics a track takes, or why it does not take them:
  the track must hold a machine-timed text now (its timed ``.lrc``, labeled by sync), the
  staged file must be timed and labeled machine timed, and its lines must be the track's
  own lines with copies added: every staged line one of the track's, and the track's
  lines, in order, within the staged ones. Lines are compared stripped, as a ``.lrc``
  stores them, and a blank line is passed over on both sides: it holds no words. So the
  mode can only add copies of lines the track already holds.
- `write_staged` is the sidecar stage the step writes through: the staged bytes as the
  track's ``.lrc``, label and all, so the library's file stays sync's own and a later
  run reads it as machine timed, where the ordinary sidecar write would drop the label.

Pure apart from `read_staged`, `machine_timed_text` and `write_staged`, which read or
write the files they name.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import lyrics_files
from lyrics_model import Lyrics, SidecarWrite, Source, SyncedLyrics
from lyrics_sidecar import (
    machine_label,
    parse_sidecar,
    plan_sidecars,
    read_sidecar_text,
    sidecar_digest,
)
from lyrics_slots import Slot, sidecar_entry, sidecar_paths
from lyrics_word_notes import drop_stale_words

#: Why a track is refused: what the track holds, then what the staged file holds.
NOT_MACHINE_TIMED: Final = "the track holds no machine-timed text now"
STAGED_NOT_TIMED: Final = "--lrc-from is not a timed .lrc"
STAGED_NOT_LABELED: Final = "--lrc-from is not labeled machine timed"
NOT_ONLY_COPIES: Final = (
    "--lrc-from holds more than the track's own lines with copies added"
)
#: How the staged bytes are encoded when written as the track's ``.lrc``.
_ENCODING: Final = "utf-8"


@dataclass(frozen=True)
class StagedLrc:
    """The staged ``.lrc``: its text, its lyrics, and the machine label it carries."""

    text: str
    lyrics: Lyrics | None
    label: Source | None

    @property
    def data(self) -> bytes:
        """The bytes written as the track's ``.lrc``."""
        return self.text.encode(_ENCODING)


def read_staged(path: Path) -> StagedLrc:
    """The staged ``.lrc`` at *path*. Raises what reading a sidecar raises."""
    text = read_sidecar_text(path)
    return StagedLrc(text, parse_sidecar(path.name, text), machine_label(text))


def machine_timed_text(album: Path, path: Path) -> SyncedLyrics | None:
    """The track's machine-timed text now: its timed ``.lrc`` sync labeled; else None.

    Read by album's own sidecar plan, as sync's hearing and the sweep read it. Raises
    what that plan raises for a sidecar that cannot be read.
    """
    state = plan_sidecars(path, album)
    if not isinstance(state.lyrics, SyncedLyrics):
        return None
    return state.lyrics if state.label is Source.MACHINE_TIMED else None


def _kept(lyrics: SyncedLyrics) -> list[str]:
    """*lyrics*' lines as compared: each stripped, the blank ones left out."""
    return [text for line in lyrics.lines if (text := line.text.strip())]


def only_copies(current: Sequence[str], staged: Sequence[str]) -> bool:
    """True when *staged* is *current* with copies of its own lines added."""
    if not set(staged) <= set(current):
        return False
    rest = iter(staged)
    return all(line in rest for line in current)


def judge_staged(current: SyncedLyrics | None, staged: StagedLrc) -> SyncedLyrics | str:
    """The staged lyrics the track holding *current* takes, or why it does not."""
    if current is None:
        return NOT_MACHINE_TIMED
    if not isinstance(staged.lyrics, SyncedLyrics):
        return STAGED_NOT_TIMED
    if staged.label is not Source.MACHINE_TIMED:
        return STAGED_NOT_LABELED
    if not only_copies(_kept(current), _kept(staged.lyrics)):
        return NOT_ONLY_COPIES
    return staged.lyrics


def write_staged(data: bytes, mp3: Path, _lyrics: Lyrics) -> SidecarWrite:
    """Write *data*, the staged ``.lrc``, as *mp3*'s ``.lrc``, and remove its ``.txt``.

    Bound to *data*, it is the run's sidecar stage (`lyrics_stages.WriteSidecar`): the
    lyrics the stage is given are the staged file's own, parsed, so its bytes are
    written as they are. The write replaces the name atomically and is read back
    (`lyrics_files.write_confirmed`); the hash is of the bytes written. A ``.ttml`` made
    from an earlier ``.lrc`` is removed too, which the answer does not say.
    """
    lrc, txt = sidecar_paths(mp3)
    removed: tuple[str, ...] = ()
    try:
        lyrics_files.write_confirmed(lrc, data)
        if sidecar_entry(txt) is not Slot.ABSENT:
            txt.unlink()
            removed = (txt.name,)
    finally:  # The read-back or the .txt's removal can fail with the .lrc replaced.
        drop_stale_words(mp3)
    return SidecarWrite(lrc.name, sidecar_digest(data), removed)
