"""Undo's restore of one track: its frames and its sidecar slot, put back from the backup.

`lyrics_undo` decides which tracks to undo and records each result; this module does the
restore itself, as its module docstring describes under *Frames*, *Sidecars, by name* and
*Displaced, never destroyed*. Nothing here prints, and nothing here records: a failure
raises to `lyrics_undo`'s per-track boundary, and `_SetAside` keeps what was done before it.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import lyrics_files
import lyrics_manifest
from lyrics_backup import load_before_frames
from lyrics_cap import is_lrc_tag
from lyrics_frames import same_frames
from lyrics_model import (
    ExpandedTooLargeError,
    FrameRecord,
    ManifestSchemaError,
    SyncedLyrics,
    parse_lrc,
)
from lyrics_records import ManifestTrack, SidecarCopy, TrackBefore, is_mp3_name
from lyrics_sidecar import read_bounded, sidecar_digest
from lyrics_slots import Slot, check_slot, sidecar_slot, slot_entry
from lyrics_tags import read_tags, restore_frames, strip_lyrics
from lyrics_tags_alt import lines_frame
from lyrics_word_notes import drop_stale_words

#: The number the first displaced copy of a name takes, in effect: no suffix.
_FIRST_COPY = 1


def _as_lines(frame: FrameRecord) -> FrameRecord:
    """*frame* as a backup made before the cap counted repeated lines records it.

    That backup holds a repeated LRC tag as its lines, where the tag is now read as its
    text (`lyrics_tags_alt`). Any other frame is itself. Raise `ExpandedTooLargeError`
    when the lines pass the most a backup may hold, so no backup is of this tag.
    """
    if not isinstance(frame.payload, str) or not is_lrc_tag(frame):
        return frame
    lyrics = parse_lrc(frame.payload, limit=lyrics_manifest.MAX_MANIFEST_BYTES)
    if not isinstance(lyrics, SyncedLyrics):
        return frame
    return lines_frame(lyrics, frame.desc)


def _already_restored(
    current: Sequence[FrameRecord], frames: Sequence[FrameRecord]
) -> bool:
    """Whether a non-MP3 track's *current* frames are the backup's *frames*, either way read."""
    if same_frames(current, frames):
        return True
    try:
        return same_frames([_as_lines(frame) for frame in current], frames)
    except ExpandedTooLargeError:
        return False


def _restore_track_frames(
    mp3: Path, run_dir: Path, version: tuple[int, int] | None, before: TrackBefore
) -> bool:
    """Put the frames *before* records back into *mp3*, unless they are already there.

    *version* is the ID3 version the backup recorded; None means the track had no
    ID3v2 header, so no lyrics frame, and removing the run's frames is the restore.
    Return whether *mp3* was saved.
    """
    if not is_mp3_name(mp3.name):
        if not before.frames:
            return strip_lyrics(mp3)
        frames = load_before_frames(run_dir, before)
        if _already_restored(read_tags(mp3).frames, frames):
            return False
        restore_frames(mp3, frames, None)
        return True
    if version is None:
        return strip_lyrics(mp3)
    frames = load_before_frames(run_dir, before)
    current = read_tags(mp3)
    unchanged = current.id3_version == version
    if unchanged and Counter(current.frames) == Counter(frames):
        return False
    restore_frames(mp3, frames, version)
    return True


def _check_sidecar_names(mp3: Path, before: TrackBefore) -> None:
    """Refuse a backed-up sidecar whose name is not one of *mp3*'s two sidecar names."""
    stray = {copy.name for copy in before.sidecars} - sidecar_slot(mp3)
    if stray:
        raise ManifestSchemaError(f"not a sidecar of {mp3.name}: {sorted(stray)}")


def _free_name(folder: Path, name: str) -> Path:
    """*name* in *folder*, or ``-2``, ``-3`` and so on before its suffix when taken.

    A numbered name that would pass `lyrics_files.NAME_MAX` has its stem shortened
    (`lyrics_files.fit_name`), so a sidecar named in the whole limit is still kept.
    """
    target, count = folder / name, _FIRST_COPY
    while os.path.lexists(target):
        count += 1
        stem, suffix = Path(name).stem, Path(name).suffix
        target = folder / lyrics_files.fit_name(stem, f"-{count}{suffix}")
    return target


def _undo_folder(run_dir: Path, relative: str) -> Path:
    """The run folder's *relative* undo folder, made, and proven still inside it.

    The folder is checked before it is made and again after, so a link leading out
    of the run folder, there already or put there while undo runs, raises
    `lyrics_files.OutsideRunFolderError` and no file is written through it. Under the
    accepted race, a link put in the run folder while undo runs (which needs write
    access to it during the run), ``mkdir`` can make empty folders outside before
    the second check refuses the track, and a link put there between that check and
    `_displace`'s write would receive the copy: the second check narrows the window
    to that write, it does not close it. The path returned is the run
    folder's own, not the resolved one, so a copy is still named by its path in the
    album.
    """
    lyrics_files.inside_run_folder(run_dir, relative)
    folder = run_dir / relative
    folder.mkdir(parents=True, exist_ok=True)
    lyrics_files.inside_run_folder(run_dir, relative)
    return folder


def _displace(name: str, data: bytes, run_dir: Path, relative: str) -> Path:
    """Keep sidecar *name*'s bytes *data* in the run folder's *relative* undo folder.

    The copy is confirmed and takes a name no copy has. Return its path. Only once
    this returns may the sidecar be replaced or removed: an earlier displaced copy is
    never overwritten.
    """
    target = _free_name(_undo_folder(run_dir, relative), name)
    lyrics_files.write_confirmed(target, data)
    return target


@dataclass
class _SetAside:
    """Where one track's undo keeps copies, what the run recorded, and what it did.

    Copies go to *undo_folder*, a path relative to *run_dir*, checked as each copy is
    made (`_undo_folder`). *recorded* maps each sidecar name the run recorded leaving
    to the SHA-256 of its bytes. *copies* grows as each copy lands, so a failure later
    in the track still finds every copy already made; *mp3_saved* likewise outlives a
    failure.
    """

    run_dir: Path
    undo_folder: str
    recorded: Mapping[str, str]
    copies: list[Path] = field(default_factory=list)
    #: True once the track's MP3 was saved, or may have been: set before its frames'
    #: restore starts, then to the restore's own answer once it returns, so a restore
    #: that raises (a save whose read-back failed) still counts as a possible save.
    mp3_saved: bool = False

    def clear(self, target: Path) -> None:
        """Copy *target* into the run folder unless it is the run's own, unchanged.

        The run's own is a file whose bytes still hash to what the run recorded under
        its name: it can go without a copy. Anything else is displaced first. *target*
        is read once, under the lyrics cap (`read_bounded`), so one past it raises
        `SidecarTooLargeError`, unread past the cap and never copied.
        """
        data = read_bounded(target, target.name)
        recorded = self.recorded.get(target.name)
        if recorded is not None and sidecar_digest(data) == recorded:
            return
        copy = _displace(target.name, data, self.run_dir, self.undo_folder)
        self.copies.append(copy)


def _restore_file(target: Path, data: bytes, aside: _SetAside) -> bool:
    """Put backed-up bytes *data* back under *target*, unless they are already there.

    A file holding other bytes is set aside first. A link is replaced itself, never
    followed, and never displaced: its bytes, if any, live elsewhere. Sizes are
    compared first, so a file of another length, one past the cap among them, is
    never read here. Return whether *target* was written.
    """
    if slot_entry(target) is Slot.FILE:
        same_size = os.lstat(target).st_size == len(data)
        if same_size and lyrics_files.read_regular(target, follow=False) == data:
            return False
        aside.clear(target)
    lyrics_files.write_confirmed(target, data)
    return True


def _restore_link(target: Path, link: str, aside: _SetAside) -> bool:
    """Put the backed-up link to *link* back under *target*, unless it is already there.

    A file in its place is set aside first; another link is replaced without a copy.
    Return whether *target* was replaced.
    """
    entry = slot_entry(target)
    if entry is Slot.LINK and lyrics_files.read_link(target) == link:
        return False
    if entry is Slot.FILE:
        aside.clear(target)
    lyrics_files.replace_with_link(target, link)
    return True


def _restore_copy(
    folder: Path, run_dir: Path, copy: SidecarCopy, aside: _SetAside
) -> bool:
    """Put one backed-up sidecar back into *folder*: its link, or its copy's bytes.

    The copy is read under the lyrics cap, as the backup read the sidecar it copied,
    so one grown past it since raises `SidecarTooLargeError` and is never written back.
    Return whether the slot name was written or replaced.
    """
    target = folder / copy.name
    if copy.link is not None:
        return _restore_link(target, copy.link, aside)
    # A record holds exactly one of a link and a file copy (SidecarCopy refuses
    # anything else), so this one names its copy.
    source = lyrics_files.inside_run_folder(run_dir, cast(str, copy.file))
    return _restore_file(target, read_bounded(source, copy.name), aside)


def _restore_sidecars(
    mp3: Path, run_dir: Path, before: TrackBefore, aside: _SetAside
) -> bool:
    """Put each backed-up sidecar back by name; remove a slot name it did not hold.

    A file about to be replaced or removed is set aside first (`_SetAside.clear`);
    one that already matches its backup is left alone. A link is removed or replaced
    itself, never its target, and never displaced: its bytes live elsewhere. The
    restores land first and the removals follow, so a failure part-way leaves an extra
    sidecar rather than a missing one. Return whether any sidecar was written,
    replaced, or removed.
    """
    # Every copy is restored: a list, not a short-circuiting any(), runs each one.
    changed = [
        _restore_copy(mp3.parent, run_dir, copy, aside) for copy in before.sidecars
    ]
    kept = {copy.name for copy in before.sidecars}
    for name in sorted(sidecar_slot(mp3) - kept):
        target = mp3.parent / name
        entry = slot_entry(target)
        if entry is Slot.ABSENT:
            continue
        if entry is Slot.FILE:
            aside.clear(target)
        target.unlink()
        changed.append(True)
    return any(changed)


def _recorded_hashes(track: ManifestTrack) -> dict[str, str]:
    """Each sidecar the run recorded leaving for *track*, by name; none when unrecorded."""
    after = track.after
    return {} if after is None else {h.name: h.sha256 for h in after.sidecar_hashes}


def _restore_track(
    mp3: Path,
    run_dir: Path,
    track: ManifestTrack,
    before: TrackBefore,
    aside: _SetAside,
) -> bool:
    """Restore one track's frames and sidecars, refusing a stray name before either.

    Return whether anything changed: the track saved, or a sidecar written, replaced,
    set aside, or removed. False means the track already matched its backup. A ``.ttml``
    that does not match the ``.lrc`` left is removed too, and is not counted as a change.
    """
    _check_sidecar_names(mp3, before)
    check_slot(mp3)
    aside.mp3_saved = True
    aside.mp3_saved = _restore_track_frames(mp3, run_dir, track.id3_version, before)
    try:
        sidecars = _restore_sidecars(mp3, run_dir, before, aside)
    finally:  # One sidecar's restore can fail with the .lrc already back.
        drop_stale_words(mp3)
    return aside.mp3_saved or sidecars or bool(aside.copies)
