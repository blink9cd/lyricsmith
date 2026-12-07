"""The survey over a track whose compressed ID3 frame inflates past album's cap.

The sweep reads tags through album's `lyrics_tags`, so the bounded inflate album's
`lyrics_files` installs covers it: a frame past the cap is the track's own failure,
named as a malformed tag is, and the survey moves on. Each sweep module that reads a
tag installs it when imported alone. Every track is a silent MP3 built at test time.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_fixtures as sf  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_survey  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_inflate  # noqa: E402 - album's, put on the path by the entry point

sys.path.append(str(sweep.ALBUM_ENTRY.parent / "tests"))

import inflate_builders as ib  # noqa: E402 - import follows the sys.path insert above

#: A cap low enough that a bomb past it builds and reads in a moment.
_TEST_CAP = 256 * 1024
#: How far past the cap the bomb inflates.
_PAST_CAP = 4 * lyrics_inflate.INFLATE_CHUNK_BYTES
#: Seconds the import probe may take before it is called hung.
_PROBE_TIMEOUT_S = 60
#: The sweep modules that read a track's tags.
_READERS = ("sweep_survey", "sweep_silence_album")


class InflateSurveyTest(sf.IsolatedCase):
    """A track past the inflate cap is unreadable, as a malformed tag is."""

    def test_a_bomb_is_named_unreadable_as_a_truncated_tag_is(self) -> None:
        album = self.library / "Artist" / "Bombed"
        bomb = ib.compressed_frame(ib.V24, b"PRIV", ib.bomb_body(_TEST_CAP + _PAST_CAP))
        ib.build_hand_tagged_mp3(album / "01 Bomb.mp3", ib.V24, bomb)
        ib.truncated_tag_mp3(album / "02 Cut.mp3")
        sf.add_track(album, "03 Fine.mp3", lrc=sf.SYNCED_LRC)
        with mock.patch.object(lyrics_inflate, "MAX_FRAME_INFLATE_BYTES", _TEST_CAP):
            survey = sweep_survey.survey_album(album, lang="eng")
        self.assertEqual(
            survey.unreadable, ("01 Bomb.mp3 (error)", "02 Cut.mp3 (error)")
        )
        self.assertEqual(survey.synced, 1)

    def test_each_reader_installs_the_bound_when_imported_alone(self) -> None:
        probe = (
            "import sys; sys.path[:0] = [{src!r}]; import {module}; "
            "from mutagen.id3 import _frames; import lyrics_inflate; "
            "sys.exit(0 if _frames.zlib is lyrics_inflate.BOUNDED_ZLIB else 1)"
        )
        src = str(_HERE.parent / "src")
        for module in _READERS:
            with self.subTest(module=module):
                done = subprocess.run(
                    [sys.executable, "-c", probe.format(src=src, module=module)],
                    timeout=_PROBE_TIMEOUT_S,
                    check=False,
                )
                self.assertEqual(done.returncode, 0)


if __name__ == "__main__":
    unittest.main()
