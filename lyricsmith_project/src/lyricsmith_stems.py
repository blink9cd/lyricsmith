"""Shared ffmpeg decode, htdemucs separation, network refusal, and child-bound helpers.

Both `sync`'s alignment child and `transcribe`'s vocal-separation child import this module
so decoding, stem separation, RNG seeding, network refusal, and resource bounds live in
one place. Importing it touches nothing outside the standard library and `bounded_run`;
PyTorch, torchaudio, demucs, numpy, and PyYAML are imported lazily inside the functions
that run separation, so full-mix runs stay free of PyTorch.
"""

from __future__ import annotations

import os
import random
import socket
import sys
import wave
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, NoReturn

_HERE = str(Path(__file__).resolve().parents[1])
sys.path[:] = [_HERE, *(entry for entry in sys.path if entry != _HERE)]
import lyricsmith_project  # noqa: E402 - import follows sys.path bootstrap above

lyricsmith_project.add_shared_libraries()

import bounded_run  # noqa: E402 - import follows add_shared_libraries above

#: htdemucs's sample rate, stereo.
MIX_RATE: Final = 44100
#: Vocal stem sample rate, mono, as whisper-cli and wav2vec2 expect it.
MODEL_RATE: Final = 16000
#: The htdemucs bag: a YAML naming its one model's signature, and that model's weights.
DEMUCS_BAG: Final = "htdemucs.yaml"
DEMUCS_WEIGHTS: Final = "955717e8.safetensors"
#: The demucs files are pinned to one Hugging Face commit, never a branch.
_HTDEMUCS: Final = (
    "https://huggingface.co/adefossez/HTDemucs/resolve/"
    "cbc8a9b1a87023b7fd74e7b3412e6321c0eab003/"
)
#: The longest track decoded, in seconds: caps memory and bounds tags' claimed lengths.
MAX_TRACK_S: Final = 3600
#: Decoding even a long track takes seconds; this bounds a stuck ffmpeg.
DECODE_TIMEOUT_S: Final = 300
#: Bytes in a GiB, for naming a bound in a failure line.
GIB: Final = 1 << 30
#: The memory ffmpeg's process tree may use while decoding.
DECODE_MEMORY_LIMIT: Final = 1 << 30
#: Genius token variable never forwarded to ffmpeg when decoding untrusted audio.
GENIUS_TOKEN_ENV: Final = "GENIUS_ACCESS_TOKEN"
#: ffmpeg's error lines a failed decode's message keeps.
FFMPEG_ERROR_LINES: Final = 4
#: Keeps a silent track's normalization from dividing by zero.
MIN_STD: Final = 1e-8
#: Fixed seed for demucs's random shift draw so a track separates repeatably.
SHIFT_SEED: Final = 0
#: The largest 16-bit sample; the stem is clipped to [-1, 1] before scaling.
PCM_PEAK: Final = 32767
#: Bytes per 16-bit mono PCM sample.
PCM_BYTES: Final = 2
#: Bytes per stereo 32-bit float PCM frame (2 channels times 4 bytes).
_STEREO_FLOAT_BYTES: Final = 8
#: Packages a separation child process imports, checked without importing them.
REQUIRED_STEM_MODULES: Final = (
    "torch",
    "torchaudio",
    "demucs",
    "safetensors",
    "yaml",
    "numpy",
)
#: Cold-start base seconds for a separation child process.
CHILD_BASE_S: Final = 60.0
#: Separation time budget per second of audio (no wav2vec2 alignment).
SEPARATE_PER_SECOND: Final = 1.0
#: Base and per-second memory bounds for a child process running separation.
CHILD_MEMORY_BASE: Final = 5 << 30
CHILD_MEMORY_PER_SECOND: Final = 4 << 20
#: Maximum share of the machine's physical memory a child's memory bound may reach.
CAP_FRACTION: Final = 0.75
#: os.sysconf, where the system provides it (absent on Windows).
_SYSCONF: Final[Callable[[str], int] | None] = getattr(os, "sysconf", None)
#: Each audio extension allowed and the ffmpeg demuxer that reads it. No playlist or
#: multi-file demuxer (concat, hls, image2) is listed.
DEMUXERS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "aac": "aac",
        "aif": "aiff",
        "aifc": "aiff",
        "aiff": "aiff",
        "flac": "flac",
        "m4a": "mov",
        "m4b": "mov",
        "mka": "matroska",
        "mp2": "mp3",
        "mp3": "mp3",
        "oga": "ogg",
        "ogg": "ogg",
        "opus": "ogg",
        "wav": "wav",
        "wma": "asf",
        "wv": "wv",
    }
)


@dataclass(frozen=True)
class PinnedFile:
    """One pinned htdemucs model artifact: name, URL, byte size, and SHA-256 hex."""

    name: str
    url: str
    size: int
    sha256: str


#: The pinned htdemucs model files shared by sync and transcribe --vocals.
DEMUCS_FILES: Final[tuple[PinnedFile, ...]] = (
    PinnedFile(
        DEMUCS_BAG,
        f"{_HTDEMUCS}{DEMUCS_BAG}",
        21,
        "239c445d0b14454d541ad8bd9bb271c9e536d267e8a4625208744cbb2e7bb66c",
    ),
    PinnedFile(
        DEMUCS_WEIGHTS,
        f"{_HTDEMUCS}{DEMUCS_WEIGHTS}",
        84025440,
        "d9fa14133cfcc034a6758923bb3a8ca9f8dfd0b582134643bbf83f72c17576dd",
    ),
)


class DecodeError(RuntimeError):
    """ffmpeg could not decode a track; the message ends with ffmpeg's own last lines."""


def refuse_network(
    message: str = "the child process never uses the network",
) -> None:
    """Make every socket connection, datagram send, and name lookup in this process fail."""

    def refused(*_args: object, **_kwargs: object) -> NoReturn:
        raise OSError(message)

    for target, name in (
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
    ):
        setattr(target, name, refused)


def decode_argv(audio: Path) -> list[str]:
    """The ffmpeg command line decoding *audio*, absolute, to raw stereo at `MIX_RATE`.

    Names the track ``file:`` plus its absolute path and restricts protocols to ``file``
    and demuxers to `DEMUXERS`, refusing playlists or alternate protocols. ``-t`` caps
    decoding at `MAX_TRACK_S`.
    """
    if not audio.is_absolute():
        raise ValueError(f"the track must be named by an absolute path: {audio}")
    return [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        ",".join(sorted(set(DEMUXERS.values()))),
        "-t",
        str(MAX_TRACK_S),
        "-i",
        f"file:{audio}",
        "-f",
        "f32le",
        "-ac",
        "2",
        "-ar",
        str(MIX_RATE),
        "-",
    ]


def _failure_message(returncode: int, stderr: bytes) -> str:
    """The exit code ffmpeg gave, then its last `FFMPEG_ERROR_LINES` error lines."""
    text = stderr.decode("utf-8", errors="replace")
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return f"ffmpeg exit {returncode} decoding the track, no error output"
    tail = "\n".join(lines[-FFMPEG_ERROR_LINES:])
    return f"ffmpeg exit {returncode} decoding the track:\n{tail}"


def _child_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of *environ* without ``GENIUS_ACCESS_TOKEN``."""
    return {name: value for name, value in environ.items() if name != GENIUS_TOKEN_ENV}


#: Maximum decoded PCM bytes accepted from ffmpeg (MAX_TRACK_S at stereo float32).
MAX_DECODED_BYTES: Final = int(MAX_TRACK_S * MIX_RATE * _STEREO_FLOAT_BYTES)
#: Chunk size used when streaming decoded PCM bytes from ffmpeg.
_STREAM_CHUNK_BYTES: Final = 65536


def decoded_bytes(audio: Path) -> bytes:
    """*audio* decoded by ffmpeg to raw stereo float samples at `MIX_RATE`.

    Bounded in time, memory, and output size by bounded_run, which kills ffmpeg past any
    limit. A failure raises `DecodeError` carrying ffmpeg's last error lines; a run past
    its memory or output-size bound says so. A timeout raises subprocess.TimeoutExpired.
    """
    memory = lyricsmith_project.enforced_memory_limit(DECODE_MEMORY_LIMIT)
    buf = bytearray()
    try:
        with bounded_run.stream_bounded(
            decode_argv(audio),
            timeout=DECODE_TIMEOUT_S,
            env=_child_environment(os.environ),
            memory_limit=memory,
        ) as stream:
            while True:
                chunk = stream.read(_STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > MAX_DECODED_BYTES:
                    raise DecodeError(
                        f"ffmpeg output exceeded {MAX_DECODED_BYTES} bytes decoding the track"
                    )
    except bounded_run.MemoryLimitExceeded as over:
        bound = f"{over.limit / GIB:.3g} GiB"
        raise DecodeError(
            f"ffmpeg passed its memory bound of {bound} decoding the track"
        ) from None
    except bounded_run.MemoryWatchFailed:
        raise DecodeError(
            "ffmpeg was stopped decoding the track: its memory could not be watched"
        ) from None
    if stream.returncode != 0:
        raise DecodeError(_failure_message(stream.returncode or 1, stream.stderr))
    return bytes(buf)


def _check_stereo_pcm(raw: bytes) -> None:
    """Reject empty or truncated stereo float32 PCM before building a tensor."""
    if not raw:
        raise DecodeError("ffmpeg produced no audio samples")
    if len(raw) % _STEREO_FLOAT_BYTES != 0:
        raise DecodeError(
            f"ffmpeg produced truncated audio ({len(raw)} bytes, not a multiple of "
            f"{_STEREO_FLOAT_BYTES})"
        )


def decode(
    audio: Path,
) -> Any:  # pragma: no cover - needs PyTorch; live smoke tests run it
    """*audio* as a (2, samples) float tensor at `MIX_RATE`, decoded by ffmpeg."""
    raw = decoded_bytes(audio)
    _check_stereo_pcm(raw)
    import numpy
    import torch

    return (
        torch.from_numpy(numpy.frombuffer(raw, dtype=numpy.float32).copy())
        .view(-1, 2)
        .T
    )


def seed_shift() -> None:
    """Seed the module RNG demucs draws its shift from, so a track separates the same."""
    random.seed(SHIFT_SEED)


def mono(stem: Any) -> Any:  # pragma: no cover - needs PyTorch; live smoke tests run it
    """*stem* as mono at `MODEL_RATE`, as the model hears it."""
    import torchaudio

    return torchaudio.functional.resample(stem.mean(0), MIX_RATE, MODEL_RATE)


def stems(
    mix: Any, model_dir: Path
) -> tuple[Any, list[Any]]:  # pragma: no cover - needs PyTorch; live smoke tests run it
    """*mix*'s vocal stem and its other stems, separated by htdemucs from *model_dir*.

    Each comes back mono at `MODEL_RATE`. Stereo stems at `MIX_RATE` are freed on return.
    """
    import torch
    import yaml
    from demucs.apply import BagOfModels, apply_model
    from demucs.hf import load_safetensors_model

    bag = yaml.safe_load((model_dir / DEMUCS_BAG).read_text(encoding="utf-8"))
    models = [
        load_safetensors_model(model_dir / f"{sig}.safetensors")
        for sig in bag["models"]
    ]
    separator = BagOfModels(models, bag.get("weights"), bag.get("segment"))
    separator.eval()
    reference = mix.mean(0)
    mean, std = reference.mean(), reference.std().clamp_min(MIN_STD)
    with torch.inference_mode():
        seed_shift()
        separated = apply_model(
            separator, ((mix - mean) / std)[None], device="cpu", progress=False
        )[0]
        separated.mul_(std).add_(mean)
    vocal = separator.sources.index("vocals")
    others = [mono(separated[i]) for i in range(len(separator.sources)) if i != vocal]
    return mono(separated[vocal]), others


def pcm16(
    vocals: Any,
) -> bytes:  # pragma: no cover - needs PyTorch; live smoke tests run it
    """The mono vocal stem as 16-bit little-endian samples, clipped to full scale."""
    import numpy

    samples = vocals.clamp(-1.0, 1.0).numpy()
    return numpy.round(samples * PCM_PEAK).astype("<i2").tobytes()


def write_wav(path: Path, pcm: bytes) -> None:
    """Write *pcm*, 16-bit mono samples at `MODEL_RATE`, as a WAV file at *path*."""
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(PCM_BYTES)
        out.setframerate(MODEL_RATE)
        out.writeframes(pcm)


def physical_memory(sysconf: Callable[[str], int] | None = _SYSCONF) -> int | None:
    """The machine's physical memory in bytes, from *sysconf*; None when it cannot say."""
    if sysconf is None:
        return None
    try:
        page, pages = sysconf("SC_PAGE_SIZE"), sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError):
        return None
    return page * pages if page > 0 and pages > 0 else None
