"""The child's ffmpeg decode: its argument list, and its bounded run's outcomes.

The rest of the child's tests, including live decodes with a real ffmpeg refusing a
playlist named as a track, live in test_sy_child.py with the whitelist they prove.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
import sy_child  # noqa: E402 - import follows the sys.path bootstrap above

#: ffmpeg's demuxers that open other files a track's bytes name, which none may reach.
PLAYLIST_DEMUXERS = ("concat", "hls", "dash", "image2", "image2pipe", "imf")
#: A track's folder and the track, absolute on the host as the walk names them: a
#: decode refuses a track that is not.
MUSIC = sy_cases.host_absolute("/music")
TRACK = MUSIC / "a.mp3"


class DecodeTest(sy_cases.IsolatedCase):
    def test_ffmpeg_reads_the_track_as_a_file_and_nothing_else(self) -> None:
        audio = MUSIC / "http:x.mp3"
        argv = sy_child.decode_argv(audio)
        source = argv.index("-i")
        self.assertEqual(argv[source + 1], f"file:{audio}")
        whitelist = argv.index("-protocol_whitelist")
        self.assertEqual(argv[whitelist + 1], "file")
        self.assertLess(whitelist, source)

    def test_ffmpeg_opens_the_track_with_an_audio_demuxer_only(self) -> None:
        argv = sy_child.decode_argv(TRACK)
        whitelist = argv.index("-format_whitelist")
        allowed = argv[whitelist + 1].split(",")
        self.assertEqual(allowed, sorted(set(sy_child.DEMUXERS.values())))
        self.assertLess(whitelist, argv.index("-i"))
        for playlist in PLAYLIST_DEMUXERS:
            with self.subTest(demuxer=playlist):
                self.assertNotIn(playlist, allowed)

    def test_ffmpeg_decodes_no_more_than_the_longest_track(self) -> None:
        argv = sy_child.decode_argv(TRACK)
        limit = argv.index("-t")
        self.assertEqual(argv[limit + 1], str(sy_child.MAX_TRACK_S))
        self.assertLess(limit, argv.index("-i"))

    def test_a_relative_track_is_never_handed_to_ffmpeg(self) -> None:
        for relative in ("pipe:0", "a.mp3"):
            with self.subTest(audio=relative):
                with self.assertRaisesRegex(ValueError, "absolute"):
                    sy_child.decode_argv(Path(relative))

    def decode_with(
        self, *, answer: subprocess.CompletedProcess[bytes] | BaseException
    ) -> tuple[bytes | BaseException, mock.MagicMock]:
        """Decode TRACK with bounded_run's stream runner standing in; what came back."""
        run = mock.MagicMock()
        if isinstance(answer, BaseException):
            run.side_effect = answer
        else:
            buf = answer.stdout
            pos = 0

            def _read(size: int) -> bytes:
                nonlocal pos
                chunk = buf[pos : pos + size]
                pos += len(chunk)
                return chunk

            stream = mock.MagicMock()
            stream.__enter__.return_value = stream
            stream.__exit__.return_value = None
            stream.read.side_effect = _read
            stream.returncode = answer.returncode
            stream.stderr = answer.stderr
            run.return_value = stream
        with mock.patch.object(sy_child.bounded_run, "stream_bounded", run):
            try:
                return sy_child.decoded_bytes(TRACK), run
            except sy_child.DecodeError as error:
                return error, run

    def test_a_decode_returns_ffmpegs_output(self) -> None:
        done = subprocess.CompletedProcess(["ffmpeg"], 0, stdout=b"pcm", stderr=b"")
        got, run = self.decode_with(answer=done)
        self.assertEqual(got, b"pcm")
        self.assertEqual(run.call_args.args[0], sy_child.decode_argv(TRACK))

    def test_a_decode_is_bounded_in_time_and_memory(self) -> None:
        done = subprocess.CompletedProcess(["ffmpeg"], 0, stdout=b"", stderr=b"")
        with mock.patch.object(
            sy_child.lyricsmith_project,
            "enforced_memory_limit",
            side_effect=lambda limit: limit,
        ):
            _, run = self.decode_with(answer=done)
        self.assertEqual(
            (run.call_args.kwargs["timeout"], run.call_args.kwargs["memory_limit"]),
            (sy_child.DECODE_TIMEOUT_S, sy_child.DECODE_MEMORY_LIMIT),
        )

    def test_a_decode_hands_no_bound_where_none_can_be_enforced(self) -> None:
        done = subprocess.CompletedProcess(["ffmpeg"], 0, stdout=b"", stderr=b"")
        with mock.patch.object(
            sy_child.lyricsmith_project, "enforced_memory_limit", return_value=None
        ) as enforced:
            _, run = self.decode_with(answer=done)
        enforced.assert_called_once_with(sy_child.DECODE_MEMORY_LIMIT)
        self.assertIsNone(run.call_args.kwargs["memory_limit"])

    def test_a_failed_decode_names_ffmpegs_last_error_lines(self) -> None:
        lines = [f"line {index}" for index in range(sy_child.FFMPEG_ERROR_LINES + 2)]
        stderr = "\n\n".join(lines).encode("utf-8")
        failed = subprocess.CompletedProcess(["ffmpeg"], 234, b"", stderr)
        caught, _ = self.decode_with(answer=failed)
        assert isinstance(caught, sy_child.DecodeError)
        first, *rest = str(caught).splitlines()
        self.assertIn("ffmpeg exit 234", first)
        self.assertEqual(rest, lines[-sy_child.FFMPEG_ERROR_LINES :])

    def test_a_failed_decode_with_no_error_output_says_so(self) -> None:
        failed = subprocess.CompletedProcess(["ffmpeg"], 1, b"", b"")
        caught, _ = self.decode_with(answer=failed)
        self.assertRegex(str(caught), "no error output")

    def test_a_decode_past_its_memory_bound_is_a_decode_error(self) -> None:
        limit = sy_child.DECODE_MEMORY_LIMIT
        cases = (
            (
                sy_child.bounded_run.MemoryLimitExceeded(["ffmpeg"], limit, limit + 1),
                "ffmpeg passed its memory bound of 1 GiB decoding the track",
            ),
            (
                sy_child.bounded_run.MemoryWatchFailed(["ffmpeg"], limit),
                "ffmpeg was stopped decoding the track: its memory could not be watched",
            ),
        )
        for error, message in cases:
            with self.subTest(message=message):
                caught, _ = self.decode_with(answer=error)
                self.assertIsInstance(caught, sy_child.DecodeError)
                self.assertEqual(str(caught), message)
