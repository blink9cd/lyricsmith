"""Shared decode, network-refusal, WAV-writing, and child-bound helpers."""

from __future__ import annotations

import contextlib
import io
import random
import socket
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import lyricsmith_project  # noqa: E402 - follows sys.path bootstrap above

lyricsmith_project.add_shared_libraries()

import bounded_run  # noqa: E402 - follows add_shared_libraries above
import lyricsmith_stems as ls  # noqa: E402 - follows sys.path bootstrap above

MUSIC = Path("/music").resolve()
TRACK = MUSIC / "a.mp3"
SOCKET_POINTS: tuple[tuple[object, str], ...] = (
    (socket.socket, "connect"),
    (socket.socket, "connect_ex"),
    (socket.socket, "sendto"),
    (socket.socket, "sendmsg"),
    (socket.socket, "bind"),
    (socket, "create_connection"),
    (socket, "create_server"),
    (socket, "getaddrinfo"),
    (socket, "gethostbyname"),
    (socket, "gethostbyname_ex"),
    (socket, "gethostbyaddr"),
    (socket, "getnameinfo"),
)


class _FakeStream:
    """Minimal BoundedStream stand-in for `decoded_bytes` tests."""

    def __init__(self, stdout: bytes, returncode: int = 0, stderr: bytes = b"") -> None:
        self._buf = stdout
        self._pos = 0
        self.returncode = returncode
        self.stderr = stderr

    def __enter__(self) -> _FakeStream:
        return self

    def __exit__(self, *_exc: object) -> None:
        pass

    def read(self, size: int) -> bytes:
        chunk = self._buf[self._pos : self._pos + size]
        self._pos += len(chunk)
        return chunk


class DecodeTest(unittest.TestCase):
    """ffmpeg decode command construction and bounded execution."""

    def test_decode_argv_requires_absolute_path(self) -> None:
        with self.assertRaisesRegex(ValueError, "absolute"):
            ls.decode_argv(Path("relative.mp3"))

    def test_decode_argv_whitelists_file_and_audio_demuxers(self) -> None:
        argv = ls.decode_argv(TRACK)
        self.assertEqual(argv[argv.index("-protocol_whitelist") + 1], "file")
        allowed = argv[argv.index("-format_whitelist") + 1].split(",")
        self.assertEqual(allowed, sorted(set(ls.DEMUXERS.values())))
        self.assertEqual(argv[argv.index("-t") + 1], str(ls.MAX_TRACK_S))
        self.assertEqual(argv[argv.index("-i") + 1], f"file:{TRACK}")
        self.assertEqual(argv[argv.index("-ar") + 1], str(ls.MIX_RATE))

    def test_decoded_bytes_returns_stdout_and_passes_bounds(self) -> None:
        with (
            mock.patch.object(
                bounded_run, "stream_bounded", return_value=_FakeStream(b"pcm")
            ) as run,
            mock.patch.object(
                lyricsmith_project, "enforced_memory_limit", return_value=123
            ),
        ):
            self.assertEqual(ls.decoded_bytes(TRACK), b"pcm")
        self.assertEqual(run.call_args.kwargs["timeout"], ls.DECODE_TIMEOUT_S)
        self.assertEqual(run.call_args.kwargs["memory_limit"], 123)

    def test_decoded_bytes_rejects_output_exceeding_cap(self) -> None:
        with (
            mock.patch.object(ls, "MAX_DECODED_BYTES", 4),
            mock.patch.object(
                bounded_run, "stream_bounded", return_value=_FakeStream(b"12345")
            ),
            self.assertRaisesRegex(ls.DecodeError, "exceeded 4 bytes"),
        ):
            ls.decoded_bytes(TRACK)

    def test_decoded_bytes_reports_memory_limit_and_watch_failure(self) -> None:
        limit = ls.DECODE_MEMORY_LIMIT
        cases = (
            (
                bounded_run.MemoryLimitExceeded(["ffmpeg"], limit, limit + 1),
                "memory bound",
            ),
            (bounded_run.MemoryWatchFailed(["ffmpeg"], limit), "could not be watched"),
        )
        for exc, fragment in cases:
            with (
                self.subTest(exc=type(exc).__name__),
                mock.patch.object(bounded_run, "stream_bounded", side_effect=exc),
                self.assertRaisesRegex(ls.DecodeError, fragment),
            ):
                ls.decoded_bytes(TRACK)

    def test_decoded_bytes_reports_nonzero_exit_with_and_without_stderr(self) -> None:
        noisy = _FakeStream(b"", returncode=1, stderr=b"a\n\nb\nc\nd\ne\n")
        with (
            mock.patch.object(bounded_run, "stream_bounded", return_value=noisy),
            self.assertRaises(ls.DecodeError) as caught,
        ):
            ls.decoded_bytes(TRACK)
        self.assertEqual(str(caught.exception).splitlines()[1:], ["b", "c", "d", "e"])

        quiet = _FakeStream(b"", returncode=2, stderr=b"  \n")
        with (
            mock.patch.object(bounded_run, "stream_bounded", return_value=quiet),
            self.assertRaisesRegex(ls.DecodeError, "no error output"),
        ):
            ls.decoded_bytes(TRACK)

    def test_decoded_bytes_strips_genius_access_token(self) -> None:
        import os

        seen_env: list[dict[str, str] | None] = []

        def fake_run(
            argv: list[str],
            *,
            timeout: float,
            memory_limit: int | None = None,
            env: dict[str, str] | None = None,
        ) -> _FakeStream:
            seen_env.append(env)
            return _FakeStream(b"\x00" * 8)

        with (
            mock.patch.dict(
                os.environ,
                {"GENIUS_ACCESS_TOKEN": "not-a-real-key", "LYRICSMITH_KEEP": "1"},
            ),
            mock.patch.object(bounded_run, "stream_bounded", side_effect=fake_run),
        ):
            raw = ls.decoded_bytes(TRACK)
        self.assertEqual(raw, b"\x00" * 8)
        self.assertEqual(len(seen_env), 1)
        self.assertIsNotNone(seen_env[0])
        assert seen_env[0] is not None
        self.assertNotIn("GENIUS_ACCESS_TOKEN", seen_env[0])
        self.assertEqual(seen_env[0].get("LYRICSMITH_KEEP"), "1")

    def test_decode_rejects_empty_and_truncated_pcm(self) -> None:
        for raw, fragment in (
            (b"", "no audio samples"),
            (b"abc", "truncated audio"),
            (b"\x00" * 7, "truncated audio"),
            (b"\x00" * 9, "truncated audio"),
        ):
            with (
                self.subTest(length=len(raw)),
                mock.patch.object(ls, "decoded_bytes", return_value=raw),
                self.assertRaisesRegex(ls.DecodeError, fragment),
            ):
                ls.decode(TRACK)
        ls._check_stereo_pcm(b"\x00" * 8)


class HelpersTest(unittest.TestCase):
    """Network refusal, RNG seeding, WAV writing, and physical memory."""

    def test_refuse_network_blocks_every_socket_entry_point(self) -> None:
        missing = object()
        saved = [
            (target, name, getattr(target, name, missing))
            for target, name in SOCKET_POINTS
        ]
        try:
            ls.refuse_network("blocked here")
            for target, name in SOCKET_POINTS:
                with self.subTest(name=name):
                    with self.assertRaisesRegex(OSError, "blocked here"):
                        getattr(target, name)()
        finally:
            for target, name, original in saved:
                if original is missing:
                    delattr(target, name)
                else:
                    setattr(target, name, original)

    def test_seed_shift_fixes_random_draw(self) -> None:
        ls.seed_shift()
        first = random.random()
        ls.seed_shift()
        self.assertEqual(random.random(), first)

    def test_write_wav_writes_16khz_mono_pcm16(self) -> None:
        pcm = b"\x00\x00" * 16
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "vocals.wav"
            ls.write_wav(out, pcm)
            with wave.open(str(out), "rb") as reader:
                self.assertEqual(reader.getnchannels(), 1)
                self.assertEqual(reader.getsampwidth(), ls.PCM_BYTES)
                self.assertEqual(reader.getframerate(), ls.MODEL_RATE)
                self.assertEqual(reader.readframes(16), pcm)

    def test_physical_memory_handles_values_and_errors(self) -> None:
        self.assertIsNone(ls.physical_memory(None))
        self.assertEqual(
            ls.physical_memory(lambda k: 4096 if k == "SC_PAGE_SIZE" else 10), 40960
        )
        self.assertIsNone(ls.physical_memory(lambda _k: 0))

        def fail(_k: str) -> int:
            raise ValueError("nope")

        self.assertIsNone(ls.physical_memory(fail))

    def test_demucs_manifest_names_pinned_files(self) -> None:
        names = tuple(item.name for item in ls.DEMUCS_FILES)
        self.assertEqual(names, (ls.DEMUCS_BAG, ls.DEMUCS_WEIGHTS))


if __name__ == "__main__":  # pragma: no cover - direct test run
    with contextlib.redirect_stdout(io.StringIO()):
        unittest.main()
