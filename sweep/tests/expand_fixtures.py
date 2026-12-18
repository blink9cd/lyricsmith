"""Builders for the expansion's suites: a song sung with its chorus twice, and fake children.

A track's text is an invented song written as a machine-timed ``.lrc``, labeled as sync
labels the files it times, and its hearing is logged with the fingerprint sync computes,
so the expansion reads back what sync really writes. `FakeChildren` stands in for both
child processes the expansion runs: sync, which it answers by writing a machine-timed
``.lrc`` of the staged ``.txt`` beside the staged copy, and the album tool, which it
answers with a code, or runs for real (*live_album*), writing only the test's own
temporary library. Every name and word is invented.

Not discovered as a suite (no ``test_`` prefix). Suites import it by bare name with this
directory on ``sys.path``, after importing the entry point.
"""

from __future__ import annotations

import contextlib
import io
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import hear_fixtures as hf
import repeat_fixtures as rf
import sweep
import sweep_child
import sweep_fixtures as sf

#: An invented song: a verse of two lines, a short line, a chorus of two lines.
VERSE = (
    "the copper kettle sings at dawn\n"
    "while sparrows argue on the wire\n"
    "oh oh\n"
    "carry me home across the river\n"
    "carry me down to the silver sea\n"
)
#: The song as sung: its chorus twice.
SUNG_TWICE = VERSE + (
    "carry me home across the river\ncarry me down to the silver sea\n"
)
#: The song as sung, once through.
SUNG_ONCE = VERSE
#: What the expansion makes of it: the chorus copied after itself.
EXPANDED = SUNG_TWICE
#: The song as whisper loops on it: the chorus's first line heard four times running.
SUNG_LOOPING = VERSE + "carry me home across the river\n" * 4


@dataclass
class FakeChildren:
    """Both children, faked: sync writes a timed ``.lrc``, the album tool answers a code.

    *sync_codes* and *album_codes* are popped in order, 0 once empty. *timed* False
    makes sync write no ``.lrc``, as a low-confidence track ends. *interrupted* makes
    every child report Ctrl-C. *live_album* runs the real album tool instead, a child
    process through `sweep_child.run_child`, on the environment the walk gives it.
    """

    sync_codes: list[int] = field(default_factory=list)
    album_codes: list[int] = field(default_factory=list)
    timed: bool = True
    interrupted: bool = False
    live_album: bool = False
    calls: list[list[str]] = field(default_factory=list)
    envs: list[dict[str, str]] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)

    def __call__(
        self,
        argv: Sequence[str],
        timeout_s: float,
        *,
        env: Mapping[str, str] | None = None,
    ) -> sweep_child.ChildResult:
        """Answer *argv* as its tool would, touching only the staging folder."""
        self.calls.append(list(argv))
        self.envs.append(dict(os.environ if env is None else env))
        if self.interrupted:
            return sweep_child.ChildResult(130, interrupted=True)
        if Path(argv[1]).name == "sync.py":
            return self._sync(argv)
        return self._album(argv, timeout_s, env)

    def _sync(self, argv: Sequence[str]) -> sweep_child.ChildResult:
        """Time the staged ``.txt`` beside ``--path``, a line a second, unless not *timed*."""
        staged = Path(sf.option_value(argv, "--path"))
        text = staged.with_suffix(".txt").read_text(encoding="utf-8")
        self.texts.append(text)
        if self.timed:
            lrc = rf.MACHINE_LABEL + hf.lrc_of(text)
            staged.with_suffix(".lrc").write_text(lrc, encoding="utf-8", newline="")
        code = self.sync_codes.pop(0) if self.sync_codes else 0
        return sweep_child.ChildResult(code)

    def _album(
        self, argv: Sequence[str], timeout_s: float, env: Mapping[str, str] | None
    ) -> sweep_child.ChildResult:
        """The album tool's answer: its next code, or the real tool when *live_album*."""
        if self.live_album:
            return sweep_child.run_child(argv, timeout_s, env=env)
        code = self.album_codes.pop(0) if self.album_codes else 0
        return sweep_child.ChildResult(code)

    def tools(self) -> list[str]:
        """Which tool each call ran, by its entry file's name."""
        return [Path(call[1]).name for call in self.calls]


class ExpandCase(rf.RepeatCase):
    """A library, a hearing log, a track list and a staging folder, all isolated."""

    def setUp(self) -> None:
        """Name the list and the staging folder; nothing is written yet."""
        super().setUp()
        self.tracks_from = self.tmp / "tracks.txt"
        self.staging = self.tmp / "staging"
        self.children = FakeChildren()

    def song(self, name: str, transcript: str, *, text: str = VERSE) -> Path:
        """A machine-timed track *name* holding *text*, heard as *transcript*; its path."""
        track = rf.machine_track(self.album, name, text)
        hf.log(self.log, rf.heard(track, text, transcript))
        return track

    def listing(self, *tracks: Path | str) -> None:
        """Write *tracks* as the track list, one path a line."""
        lines = "".join(f"{track}\n" for track in tracks)
        self.tracks_from.write_text(lines, encoding="utf-8", newline="")

    def expand(self, *args: str) -> rf.Result:
        """Run ``--mode expand`` over this case's inputs with *args*, children faked."""
        argv = [
            "--mode",
            "expand",
            "--tracks-from",
            str(self.tracks_from),
            "--hearing-log",
            str(self.log),
            "--out",
            str(self.staging),
            *args,
        ]
        wiring = sweep.Wiring(self.children, sf.FakeSleep(), sf.fixed_now)
        return self.main_wired(argv, wiring)

    def main_wired(self, argv: list[str], wiring: sweep.Wiring) -> rf.Result:
        """`main` with *argv*, ``--library`` and *wiring*; the code and the output."""
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = sweep.main(
                    [*argv, "--library", str(self.library)], wiring=wiring
                )
            except SystemExit as stop:
                code = int(stop.code or 0)
        return rf.Result(code, stdout.getvalue(), stderr.getvalue())

    def staged(self, suffix: str) -> list[Path]:
        """Every staged file with *suffix*, in name order."""
        return sorted(self.staging.glob(f"*/*{suffix}"))
