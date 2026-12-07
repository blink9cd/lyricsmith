"""lyrics_inflate: a compressed ID3 frame inflates within a cap, or the read fails as malformed.

mutagen inflates a compressed frame (v2.3 and v2.4) whole; `lyrics_inflate` puts a counted
inflate in its place, installed by `lyrics_files`, which every reader imports. A frame
past the cap fails the read as mutagen's own error for a malformed tag does, holding no
more than a chunk of it; one under the cap reads as before, and a malformed stream still
takes mutagen's own fallbacks. Every track is a silent MP3 built at test time, and every
lyric is invented.
"""

from __future__ import annotations

import errno
import subprocess
import sys
import tracemalloc
import unittest
import zlib
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st
from mutagen import MutagenError
from mutagen.id3 import _frames as id3_frames

_HERE = Path(__file__).resolve().parent
_SRC = _HERE.parent / "src"
sys.path[:0] = [str(_HERE), str(_SRC)]

import album_profile  # noqa: E402, F401 - loads the shared Hypothesis profile
import fixtures  # noqa: E402 - import follows the sys.path bootstrap above
import inflate_builders as ib  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_inflate as li  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_model as lm  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_tags as lt  # noqa: E402 - import follows the sys.path bootstrap above

#: A cap low enough that a bomb past it builds and reads in a moment.
_TEST_CAP = 256 * 1024
#: How far past the cap a bomb inflates: several chunks, so counting stops early.
_PAST_CAP = 4 * li.INFLATE_CHUNK_BYTES
#: The most a refused read of a bomb at the real cap may allocate: a chunk being
#: counted, the file's few kilobytes, and mutagen's own parsing, far below the cap.
_REFUSED_PEAK_BYTES = 2 * 1024 * 1024
#: An invented lyric.
_LYRIC = "An invented line, sung twice\nAn invented line, sung twice"
#: Seconds the import probe may take before it is called hung.
_PROBE_TIMEOUT_S = 60
#: The album modules that read a track through mutagen, each of which must install the
#: bounded inflate when imported on its own.
_READERS = ("lyrics_tags", "lyrics_paste_mode")


def _deflated(size: int) -> bytes:
    """A zlib stream of *size* zero bytes."""
    return zlib.compress(bytes(size), zlib.Z_BEST_COMPRESSION)


def _truncated_error(path: Path) -> type[BaseException]:
    """The type of what reading a malformed (truncated) tag raises today."""
    try:
        lt.read_tags(ib.truncated_tag_mp3(path))
    except MutagenError as error:
        return type(error)
    raise AssertionError(
        "a truncated tag read"
    )  # pragma: no cover - the premise failed


class InflateBoundedTest(fixtures.IsolatedCase):
    """`inflate_bounded` and `count_inflated`: the counted inflate itself."""

    def test_a_stream_within_the_limit_inflates_whole(self) -> None:
        payload = bytes(range(256)) * 1000  # several chunks, and not all one byte
        stream = zlib.compress(payload)
        self.assertEqual(li.inflate_bounded(stream, len(payload)), payload)
        self.assertEqual(li.count_inflated(stream, len(payload)), len(payload))

    def test_one_byte_past_the_limit_is_refused_as_too_big(self) -> None:
        with self.assertRaises(li.InflateOverCapError) as caught:
            li.inflate_bounded(_deflated(1001), 1000)
        self.assertIsInstance(caught.exception, OSError)
        self.assertEqual(caught.exception.errno, errno.EFBIG)

    def test_counting_stops_a_chunk_past_the_limit(self) -> None:
        counted = li.count_inflated(_deflated(10 * li.INFLATE_CHUNK_BYTES), 1)
        self.assertEqual(counted, li.INFLATE_CHUNK_BYTES)

    def test_a_malformed_stream_raises_zlibs_own_error(self) -> None:
        with self.assertRaises(zlib.error):
            li.inflate_bounded(ib.malformed_stream(), _TEST_CAP)

    def test_a_stream_cut_short_raises_zlibs_own_error(self) -> None:
        cut = _deflated(1000)[:-6]
        with self.assertRaises(zlib.error):
            li.inflate_bounded(cut, _TEST_CAP)

    def test_a_refused_bomb_holds_no_more_than_a_chunk(self) -> None:
        stream = _deflated(li.MAX_FRAME_INFLATE_BYTES + _PAST_CAP)
        tracemalloc.start()
        try:
            with self.assertRaises(li.InflateOverCapError):
                li.inflate_bounded(stream, li.MAX_FRAME_INFLATE_BYTES)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, _REFUSED_PEAK_BYTES)

    @given(st.binary(max_size=4096), st.integers(min_value=0, max_value=9))
    def test_fuzz_count_inflated(self, payload: bytes, level: int) -> None:
        stream = zlib.compress(payload, level)
        self.assertEqual(li.count_inflated(stream, len(payload)), len(payload))
        self.assertEqual(li.inflate_bounded(stream, len(payload)), payload)

    @given(st.binary(max_size=512))
    def test_any_bytes_inflate_as_zlib_would_or_fail_as_it_would(
        self, data: bytes
    ) -> None:
        try:
            expected = zlib.decompress(data)
        except zlib.error:
            with self.assertRaises(zlib.error):
                li.inflate_bounded(data, _TEST_CAP)
        else:
            self.assertEqual(li.inflate_bounded(data, len(expected)), expected)


class BoundedZlibTest(fixtures.IsolatedCase):
    """The shim mutagen's frame module inflates through."""

    def test_it_is_installed_in_mutagens_frame_module(self) -> None:
        self.assertIs(id3_frames.zlib, li.BOUNDED_ZLIB)

    def test_installing_again_changes_nothing(self) -> None:
        li.install()
        self.assertIs(id3_frames.zlib, li.BOUNDED_ZLIB)

    def test_its_cap_is_read_at_each_call(self) -> None:
        stream = _deflated(2000)
        self.assertEqual(len(li.BOUNDED_ZLIB.decompress(stream)), 2000)
        with mock.patch.object(li, "MAX_FRAME_INFLATE_BYTES", 1999):
            with self.assertRaises(li.InflateOverCapError):
                li.BOUNDED_ZLIB.decompress(stream)

    def test_every_other_name_is_zlibs_own(self) -> None:
        self.assertIs(li.BOUNDED_ZLIB.error, zlib.error)
        self.assertIs(li.BOUNDED_ZLIB.compress, zlib.compress)

    def test_the_cap_passes_the_largest_picture_kept(self) -> None:
        self.assertGreater(li.MAX_FRAME_INFLATE_BYTES, li.MAX_PICTURE_BYTES)

    def test_each_reader_installs_it_when_imported_alone(self) -> None:
        probe = (
            "import sys; sys.path[:0] = [{src!r}]; import {module}; "
            "from mutagen.id3 import _frames; import lyrics_inflate; "
            "sys.exit(0 if _frames.zlib is lyrics_inflate.BOUNDED_ZLIB else 1)"
        )
        for module in _READERS:
            with self.subTest(module=module):
                code = probe.format(src=str(_SRC), module=module)
                done = subprocess.run(
                    [sys.executable, "-c", code],
                    timeout=_PROBE_TIMEOUT_S,
                    check=False,
                )
                self.assertEqual(done.returncode, 0)


class ReadTagsTest(fixtures.IsolatedCase):
    """`lyrics_tags.read_tags` over a compressed frame, at v2.3 and v2.4."""

    def _bomb_track(self, minor: int, inflated: int) -> Path:
        """A track at *minor* whose compressed PRIV frame inflates to *inflated* bytes."""
        frame = ib.compressed_frame(minor, b"PRIV", ib.bomb_body(inflated))
        path = self.tmp / f"bomb-{minor}.mp3"
        return ib.build_hand_tagged_mp3(path, minor, ib.title_frame(minor), frame)

    def test_a_frame_past_the_cap_fails_the_read_as_a_malformed_tag_does(self) -> None:
        malformed = _truncated_error(self.tmp / "truncated.mp3")
        for minor in (ib.V23, ib.V24):
            with self.subTest(minor=minor):
                track = self._bomb_track(minor, _TEST_CAP + _PAST_CAP)
                with mock.patch.object(li, "MAX_FRAME_INFLATE_BYTES", _TEST_CAP):
                    with self.assertRaises(MutagenError) as caught:
                        lt.read_tags(track)
                self.assertIs(type(caught.exception), malformed)

    def test_a_bomb_past_the_real_cap_is_refused_holding_little(self) -> None:
        for minor in (ib.V23, ib.V24):
            with self.subTest(minor=minor):
                inflated = li.MAX_FRAME_INFLATE_BYTES + _PAST_CAP
                track = self._bomb_track(minor, inflated)
                tracemalloc.start()
                try:
                    with self.assertRaises(MutagenError):
                        lt.read_tags(track)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertLess(peak, _REFUSED_PEAK_BYTES)

    def test_a_frame_within_the_cap_reads_as_before(self) -> None:
        for minor in (ib.V23, ib.V24):
            with self.subTest(minor=minor):
                track = self._bomb_track(minor, _TEST_CAP)
                with mock.patch.object(li, "MAX_FRAME_INFLATE_BYTES", _TEST_CAP):
                    self.assertEqual(lt.read_tags(track).title, ib.TITLE)

    def test_a_compressed_lyrics_frame_reads_its_lyrics(self) -> None:
        for minor in (ib.V23, ib.V24):
            with self.subTest(minor=minor):
                frame = ib.compressed_frame(minor, b"USLT", ib.uslt_body(_LYRIC))
                path = self.tmp / f"lyrics-{minor}.mp3"
                ib.build_hand_tagged_mp3(path, minor, ib.title_frame(minor), frame)
                (read,) = lt.read_tags(path).frames
                self.assertEqual((read.kind, read.payload), (lm.FrameKind.USLT, _LYRIC))

    def test_a_malformed_stream_drops_its_frame_and_the_tag_still_reads(self) -> None:
        for minor in (ib.V23, ib.V24):
            with self.subTest(minor=minor):
                body = ib.uslt_body(_LYRIC)
                frame = ib.compressed_frame(
                    minor, b"USLT", body, stream=ib.malformed_stream()
                )
                path = self.tmp / f"malformed-{minor}.mp3"
                ib.build_hand_tagged_mp3(path, minor, ib.title_frame(minor), frame)
                tags = lt.read_tags(path)
                self.assertEqual((tags.title, tags.frames), (ib.TITLE, ()))

    def test_mutagens_fallback_for_an_early_v24_frame_still_runs(self) -> None:
        frame = ib.unsized_v24_frame(b"USLT", ib.uslt_body(_LYRIC))
        path = self.tmp / "early.mp3"
        ib.build_hand_tagged_mp3(path, ib.V24, ib.title_frame(ib.V24), frame)
        (read,) = lt.read_tags(path).frames
        self.assertEqual(read.payload, _LYRIC)

    def test_multiple_compressed_frames_past_the_tag_cap_fail_as_malformed(
        self,
    ) -> None:
        malformed = _truncated_error(self.tmp / "truncated-multi.mp3")
        half = _TEST_CAP // 2
        for minor in (ib.V23, ib.V24):
            with self.subTest(minor=minor):
                frames = tuple(
                    ib.compressed_frame(
                        minor, b"PRIV", f"id-{i}\x00".encode("latin-1") + bytes(half)
                    )
                    for i in range(3)
                )
                path = self.tmp / f"multi-bomb-{minor}.mp3"
                ib.build_hand_tagged_mp3(path, minor, ib.title_frame(minor), *frames)
                with mock.patch.object(li, "MAX_FRAME_INFLATE_BYTES", _TEST_CAP):
                    with self.assertRaises(MutagenError) as caught:
                        lt.read_tags(path)
                self.assertIs(type(caught.exception), malformed)

    def test_multiple_compressed_frames_within_the_tag_cap_read_whole(self) -> None:
        half = _TEST_CAP // 2 - 16
        for minor in (ib.V23, ib.V24):
            with self.subTest(minor=minor):
                frames = tuple(
                    ib.compressed_frame(
                        minor, b"PRIV", f"id-{i}\x00".encode("latin-1") + bytes(half)
                    )
                    for i in range(2)
                )
                path = self.tmp / f"multi-ok-{minor}.mp3"
                ib.build_hand_tagged_mp3(path, minor, ib.title_frame(minor), *frames)
                with mock.patch.object(li, "MAX_FRAME_INFLATE_BYTES", _TEST_CAP):
                    self.assertEqual(lt.read_tags(path).title, ib.TITLE)

    def test_tag_budget_explicit_limit_and_direct_decompress(self) -> None:
        stream = _deflated(64)
        self.assertEqual(li.BOUNDED_ZLIB.decompress(stream), bytes(64))
        with li.tag_budget(limit=100):
            self.assertEqual(li.BOUNDED_ZLIB.decompress(stream), bytes(64))
            with self.assertRaises(li.InflateOverCapError):
                li.BOUNDED_ZLIB.decompress(stream)


if __name__ == "__main__":
    unittest.main()
