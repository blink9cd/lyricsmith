"""Moving one file's finished pair into place with atomic renames.

Each audio file gets a temporary dot-folder inside its destination folder, so the
walk skips it as hidden and every rename stays on one filesystem. The labeled .lrc
is renamed into place first and the .txt second: a failure between them leaves an
ours .lrc that --overwrite can repair, never a .txt alone, which nothing may replace.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
from pathlib import Path

import at_located  # noqa: F401 - puts the shared libraries on sys.path
import album_kit  # noqa: F401 - puts album_kit/src on sys.path for bare imports
import atomic_write
from ak_album import deferred_interrupt
from lyricsmith_word_times import drop_noted
from at_types import (
    ENGINE_STEM,
    TEMP_PREFIX,
    TXT_SUFFIX,
    FileResult,
    Outcome,
    Planned,
)

#: The labeled .lrc is staged under this name before its rename.
STAGED_LRC = "labeled.lrc"
#: Holds a Ctrl-C from a file's first rename until whoever made it closes it.
Held = contextlib.ExitStack[bool | None]


class TxtNotPlacedError(OSError):
    """The .txt rename failed after the .lrc landed.

    *notes* are the lines the file's row says of the .ttml, as `place_pair` returns
    them: what became of it is done, whatever the .txt did.
    """

    def __init__(self, error: OSError, notes: tuple[str, ...]) -> None:
        """Say what *error* says, and carry *notes*."""
        super().__init__(str(error))
        self.notes = notes


def write_failed(
    planned: Planned, error: OSError, notes: tuple[str, ...] = ()
) -> FileResult:
    """A file whose output could not be written; its row says why, then *notes*."""
    return FileResult(
        planned.audio, Outcome.FAILED, (f"could not write the output: {error}", *notes)
    )


def missing_folders(dest_dir: Path) -> tuple[Path, ...]:
    """The folders at and above *dest_dir* that do not exist yet, deepest first.

    make_workdir creates them; a file that then fails removes them again with
    `prune_folders`, so a failure under --output-dir leaves no empty mirror folder.
    """
    missing = []
    for folder in (dest_dir, *dest_dir.parents):
        if os.path.lexists(folder):
            break
        missing.append(folder)
    return tuple(missing)


def prune_folders(folders: tuple[Path, ...]) -> None:
    """Remove each of *folders*, deepest first, while it is empty.

    os.rmdir removes only an empty folder, so one that holds anything (an ours .lrc
    placed before a later failure) stays, and so does every folder above it.
    """
    for folder in folders:
        try:
            folder.rmdir()
        except OSError:
            return


def make_workdir(dest_dir: Path) -> Path:
    """A temporary folder inside the destination, so each rename stays on one filesystem."""
    try:
        info = dest_dir.lstat()
    except FileNotFoundError:
        info = None
    if info is not None and atomic_write.is_link_like(
        info.st_mode, getattr(info, "st_file_attributes", 0)
    ):
        raise OSError(f"destination folder is a symbolic link or junction: {dest_dir}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=dest_dir))


def place_pair(
    workdir: Path, lrc_text: str, planned: Planned, held: Held
) -> tuple[str, ...]:
    """Stage the labeled .lrc, then rename the .lrc and then the .txt into place.

    A ``.ttml`` of ours holding the word times of an earlier .lrc is removed; return
    the lines the file's row says of it, or raise them in a `TxtNotPlacedError` when
    the .txt cannot follow. From the first rename a Ctrl-C waits for *held* to close,
    so none can part a removal from the row that says it.
    """
    staged = workdir / STAGED_LRC
    staged.write_text(lrc_text, encoding="utf-8", newline="\n")
    held.enter_context(deferred_interrupt())
    os.replace(staged, planned.lrc)
    # Before the .txt, whose rename may fail: the new .lrc is in place either way, and
    # a player would show the old words over it.
    notes = drop_noted(planned.lrc)
    try:
        os.replace(workdir / f"{ENGINE_STEM}{TXT_SUFFIX}", planned.txt)
    except OSError as error:
        raise TxtNotPlacedError(error, notes) from error
    return notes


def remove_workdir(workdir: Path) -> None:
    """Remove the file's temporary folder and whatever the engine left in it."""
    shutil.rmtree(workdir)
