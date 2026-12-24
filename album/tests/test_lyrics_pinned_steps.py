"""The pin holds every open of the pinned file in a real paste and a real fix-text step.

`lyrics_pinned.refuse_unless_pinned` finds a pin by the path it is asked under, made
absolute and normalized but never resolved. So a relative spelling stays pinned, while one
that reaches the file through a link would open the planned file unchecked, and nothing
else would fail. So each step here is run whole, and every open of the pinned file itself,
told by the opened descriptor's identity, must have been asked under a path that finds
that file's pin. Every title and lyric is invented.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent), str(_HERE.parent / "src")]

import album  # noqa: E402 - import follows the sys.path bootstrap above
import ak_pinned  # noqa: E402 - album puts the shared libraries on sys.path
import lyrics_files  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_paste_mode as pm  # noqa: E402 - import follows the sys.path bootstrap above
from fix_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    HARBOR,
    QUARRY,
    TITLES,
    FixCase,
    song_track,
)


class PinnedOpensTest(FixCase):
    """No open of the pinned file in a step escapes the pin by the path it uses."""

    def setUp(self) -> None:
        """Track 1 holds the quarry song, heard as the harbor song; opens are watched."""
        super().setUp()
        self.paths = self.build(song_track(1, HARBOR, txt=QUARRY))
        self.hear(self.paths[0], HARBOR)
        #: For each open of the pinned file under a pin: whether its path found it.
        self.matched: list[bool] = []
        real = lyrics_files.refuse_unless_pinned
        # The pins are the running step's, read where the open asks them.
        current = ak_pinned._PIN  # noqa: SLF001 - the spy reads the live pins
        key = ak_pinned._pin_key  # noqa: SLF001 - and finds one as the check does

        def watched(descriptor: int, path: Path) -> None:
            pins = current.get()
            opened = os.fstat(descriptor)
            identity = (opened.st_dev, opened.st_ino)
            if any(pin.identity == identity for pin in pins.values()):
                found = pins.get(key(path))
                self.matched.append(found is not None and found.identity == identity)
            real(descriptor, path)

        patcher = mock.patch.object(lyrics_files, "refuse_unless_pinned", watched)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_every_open_pinned(self) -> None:
        """The pinned file was opened under the pin, and only by paths that find it."""
        self.assertTrue(self.matched, "the step never opened the pinned file")
        self.assertNotIn(False, self.matched)

    def test_a_paste_opens_the_track_only_by_a_pinned_path(self) -> None:
        pasted = self.tmp / "pasted.txt"
        pasted.write_text(HARBOR, encoding="utf-8", newline="")
        result = self.run_album(
            "--mode",
            "paste",
            "--track",
            str(self.paths[0]),
            "--heard-dir",
            str(self.heard),
            "--text-from",
            str(pasted),
        )
        self.assertEqual(result.code, pm.EXIT_WRITTEN, result.stdout + result.stderr)
        self.assert_every_open_pinned()

    def test_a_fix_opens_the_track_only_by_a_pinned_path(self) -> None:
        self.answer({TITLES[HARBOR]: HARBOR})
        result = self.fix()
        self.assertEqual(result.code, album.EXIT_OK, result.stdout + result.stderr)
        self.assert_every_open_pinned()
