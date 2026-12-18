"""Builders for the repeat survey's suites: machine-timed tracks and their hearings.

A track's text is an invented song (`hear_fixtures.song`, thirty distinct words) written
as a machine-timed ``.lrc``, labeled as sync labels the files it times. A hearing is
written through the hearing log's own writer, with the fingerprint sync computes of the
text it heard, so the survey reads back what sync really writes. Every name and word
here is invented.

Not discovered as a suite (no ``test_`` prefix). Suites import it by bare name with this
directory on ``sys.path``, after importing the entry point.
"""

from __future__ import annotations

import contextlib
import io
from dataclasses import dataclass
from pathlib import Path

import hear_fixtures as hf
import sweep
import sweep_fixtures as sf
from lyrics_heard import text_fingerprint
from lyrics_hearing_log import HeardKind, HeardVerdict, HearingRecord

#: The header line sync writes atop each ``.lrc`` it times.
MACHINE_LABEL = "[by:machine timed]\n"
#: The words of every invented song.
SONG_WORDS = 30


@dataclass(frozen=True)
class Result:
    """What one call of `main` returned and printed."""

    code: int
    stdout: str
    stderr: str


def machine_track(album: Path, name: str, text: str) -> Path:
    """An empty MP3 *name* under *album* with *text* as its machine-timed ``.lrc``."""
    return sf.add_track(album, name, lrc=MACHINE_LABEL + hf.lrc_of(text))


def words(prefix: str, count: int) -> str:
    """A transcript of *count* invented words, the song's words over again as needed."""
    sung = hf.song(prefix).split()
    return " ".join(sung[index % len(sung)] for index in range(count)) + "\n"


def heard(
    path: Path | str,
    text: str,
    transcript: str,
    *,
    verdict: HeardVerdict = HeardVerdict.SUNG,
    kind: HeardKind = HeardKind.MACHINE_TIMED,
    model: str = hf.TURBO,
) -> HearingRecord:
    """A hearing of the track *path*, whose text was *text*, as sync writes one.

    A *path* given as a string is logged as spelled, ``.`` and ``..`` kept.
    """
    return HearingRecord(
        str(path), text_fingerprint(text), kind, model, 30, 0.9, verdict, transcript
    )


class RepeatCase(sf.IsolatedCase):
    """An isolated library, a hearing log folder and an --out beside them."""

    def setUp(self) -> None:
        """Name the album, the log and the list."""
        super().setUp()
        self.album = self.library / "Invented Artist" / "Invented Album"
        self.log = self.tmp / "log"
        self.out = self.tmp / "repeats.txt"

    def main(self, *args: str) -> Result:
        """Run `main` with *args* and ``--library``; return the code and the output."""
        argv = [*args, "--library", str(self.library)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = sweep.main(argv)
            except SystemExit as stop:
                code = int(stop.code or 0)
        return Result(code, stdout.getvalue(), stderr.getvalue())

    def survey(self, *args: str) -> Result:
        """Run the repeat survey over this test's log into its --out, with *args*."""
        return self.main(
            "--mode",
            "repeat-survey",
            "--hearing-log",
            str(self.log),
            "--out",
            str(self.out),
            *args,
        )

    def listed(self) -> list[str]:
        """The paths --out lists, in order."""
        return self.out.read_text(encoding="utf-8").splitlines()
