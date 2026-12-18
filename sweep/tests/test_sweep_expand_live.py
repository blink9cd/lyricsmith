"""``sweep --mode expand`` across a real process boundary: the album tool a real child.

The other suites fake both children, so none would see an argument the album tool
refuses, or a staged ``.lrc`` it will not take. Here sync stays faked (it needs a model
and audio), writing the labeled ``.lrc`` sync writes, while the album tool's
``--mode expand`` runs as a real child through `sweep_child.run_child`, on the walk's own
environment, against the test's temporary library alone: HOME is redirected, PATH holds
no program, and the network is never asked. Every name and word here is invented.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402, F401 - import follows the sys.path bootstrap above
import expand_fixtures as ef  # noqa: E402 - import follows the sys.path bootstrap above
import hear_fixtures as hf  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_model as lm  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_tags  # noqa: E402 - import follows the sys.path bootstrap above
import repeat_fixtures as rf  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_expand as se  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_fixtures as sf  # noqa: E402 - import follows the sys.path bootstrap above


class LiveAlbumTest(ef.ExpandCase):
    """The real album tool writes the expanded text into the track's frames and `.lrc`."""

    def test_the_album_tool_writes_the_staged_expansion(self) -> None:
        track = self.song("01 Kettle.mp3", ef.SUNG_TWICE)
        self.listing(track)
        lrc = track.with_suffix(".lrc")
        self.assertEqual(
            lrc.read_text(encoding="utf-8"), rf.MACHINE_LABEL + hf.lrc_of(ef.VERSE)
        )
        self.children.live_album = True
        # The child inherits this environment: keep the host's programs out of it.
        self.enterContext(mock.patch.dict(os.environ, sf.env_without_ffmpeg(self.tmp)))
        result = self.expand()
        self.assertEqual(result.code, 0, result.stdout + result.stderr)
        self.assertIn(f"expanded {track}: 2 lines copied", result.stdout)
        expanded = rf.MACHINE_LABEL + hf.lrc_of(ef.EXPANDED)
        self.assertEqual(lrc.read_text(encoding="utf-8"), expanded)
        frames = lyrics_tags.read_tags(track).frames
        (timed,) = [f.payload for f in frames if f.kind is lm.FrameKind.SYLT]
        assert isinstance(timed, tuple)
        self.assertEqual([entry.text for entry in timed], ef.EXPANDED.splitlines())
        (untimed,) = [f.payload for f in frames if f.kind is lm.FrameKind.USLT]
        assert isinstance(untimed, str)
        self.assertEqual(untimed.splitlines(), ef.EXPANDED.splitlines())
        changed = self.staging / se.CHANGED_NAME
        self.assertEqual(changed.read_text(encoding="utf-8"), f"{track}\n")
