"""`sy_engine.track_seconds` over a track whose compressed ID3 frame inflates past the cap.

sync reads a track's length through mutagen, after album's `lyrics_files`, which
installs album's bounded inflate. A frame past the cap is no length, as a malformed
file is, and one within it reads the length as before. Every track is a silent MP3
built at test time.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
import sy_engine  # noqa: E402 - import follows the sys.path bootstrap above
import inflate_builders as ib  # noqa: E402 - album's, found beside its fixtures
import lyrics_inflate  # noqa: E402 - import follows the sys.path bootstrap above

#: A cap low enough that a bomb past it builds and reads in a moment.
_TEST_CAP = 256 * 1024
#: How far past the cap the bomb inflates.
_PAST_CAP = 4 * lyrics_inflate.INFLATE_CHUNK_BYTES
#: How far mutagen's length may sit from the built one: about two MPEG frames.
_LENGTH_TOLERANCE_S = 0.1
#: Seconds the import probe may take before it is called hung.
_PROBE_TIMEOUT_S = 60


class TrackSecondsInflateTest(sy_cases.IsolatedCase):
    def _track(self, minor: int, inflated: int) -> Path:
        """A track at *minor* whose compressed PRIV frame inflates to *inflated* bytes."""
        frame = ib.compressed_frame(minor, b"PRIV", ib.bomb_body(inflated))
        return ib.build_hand_tagged_mp3(self.tmp / f"t{minor}.mp3", minor, frame)

    def test_a_frame_past_the_cap_is_no_length(self) -> None:
        for minor in (ib.V23, ib.V24):
            with self.subTest(minor=minor):
                track = self._track(minor, _TEST_CAP + _PAST_CAP)
                with mock.patch.object(
                    lyrics_inflate, "MAX_FRAME_INFLATE_BYTES", _TEST_CAP
                ):
                    self.assertIsNone(sy_engine.track_seconds(track))

    def test_a_frame_within_the_cap_reads_the_length(self) -> None:
        for minor in (ib.V23, ib.V24):
            with self.subTest(minor=minor):
                track = self._track(minor, _TEST_CAP)
                with mock.patch.object(
                    lyrics_inflate, "MAX_FRAME_INFLATE_BYTES", _TEST_CAP
                ):
                    seconds = sy_engine.track_seconds(track)
                self.assertAlmostEqual(
                    seconds or 0.0, ib.tb.SECONDS, delta=_LENGTH_TOLERANCE_S
                )

    def test_the_engine_installs_the_bound_when_imported_alone(self) -> None:
        src = Path(sy_engine.__file__).resolve().parent
        code = (
            f"import sys; sys.path[:0] = [{str(src)!r}]; import sy_engine; "
            "from mutagen.id3 import _frames; import lyrics_inflate; "
            "sys.exit(0 if _frames.zlib is lyrics_inflate.BOUNDED_ZLIB else 1)"
        )
        done = subprocess.run(
            [sys.executable, "-c", code],
            timeout=_PROBE_TIMEOUT_S,
            check=False,
        )
        self.assertEqual(done.returncode, 0)


if __name__ == "__main__":
    unittest.main()
