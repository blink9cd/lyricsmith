"""The child process that times one track: decode, separate, hear, score, align.

`sy_engine` runs it as ``python sy_child.py --request <file> --reply <file>``, one track
a process, so the parent's timeout bounds a call PyTorch gives no timeout of its own, and
the memory, about 3 GB, goes back when it exits. Before loading anything it refuses the
network: every model is read from its folder, and nothing of the track leaves the
machine. Once the vocals are separated, and before wav2vec2 loads, whisper-cli hears
them, written as a WAV in a private folder inside the parent's work folder, and a text
`sy_heard` finds not sung is replied as such, never aligned; a request not to align
replies what was heard, whatever it found. A request carrying known line starts has its
text aligned again near them (`sy_held`), and those spans replied. Each function that needs
PyTorch is left out of the unit suites' coverage, which run without it and test `main`
with those functions stood in. The live smoke test (tests/test_sy_live.py) runs each of
them but the break mask, which its clip has no break to need;
tests/test_sy_child_torch.py runs the mask and the frame levels on small tensors.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

sys.path.insert(0, str(Path(__file__).resolve().parent))
# The project's manifest reader, in its own folder under the project root: it puts the
# shared libraries the project's pyproject.toml names on sys.path, or fails naming the
# one that is missing (lyricsmith_project/lyricsmith_project.md).
_PROJECT_DIR = Path(__file__).resolve().parents[2]
_READER_DIR = str(_PROJECT_DIR / "lyricsmith_project")
# Moved first on sys.path, so no same-named module can stand in for the reader.
sys.path[:] = [_READER_DIR, *(entry for entry in sys.path if entry != _READER_DIR)]
import lyricsmith_project  # noqa: E402 - import follows the sys.path bootstrap above

# Run as a script, a failure exits 2 naming it; imported, it raises.
lyricsmith_project.add_shared_libraries(exit_on_failure=__name__ == "__main__")

import sy_located  # noqa: E402, F401 - puts the transcribe tool's modules on sys.path
import at_engine  # noqa: E402 - follows the sys.path insert above
import bounded_run as bounded_run  # noqa: E402 - re-exported for sync tests
import lyricsmith_stems  # noqa: E402 - follows the sys.path insert above
import stdio_utf8  # noqa: E402 - follows the sys.path insert above
from sy_breaks import (  # noqa: E402 - follows the sys.path insert above
    FrameRange,
    Levels,
    break_ranges,
    combined_level,
    second_line_frame,
)
from sy_held import hold  # noqa: E402 - follows the sys.path insert above
from lyrics_heard import Heard, not_sung  # noqa: E402 - follows the sys.path insert above
from lyrics_heard_store import transcript_fits  # noqa: E402 - follows the insert above
from sy_lines import Span, frames_needed  # noqa: E402 - follows the sys.path insert above
from sy_request import (  # noqa: E402 - follows the sys.path insert above
    STATUS_NO_FIT,
    STATUS_OK,
    STATUS_TOO_LONG,
    HeardOnly,
    NotSung,
    Reply,
    Request,
    dump_reply,
    heard_only,
    load_request,
)
from sy_text import BLANK, LABELS  # noqa: E402 - follows the sys.path insert above
from sy_types import (  # noqa: E402 - follows the sys.path insert above
    DEMUCS_BAG as DEMUCS_BAG,
    DEMUXERS as DEMUXERS,
    MAX_TRACK_S as MAX_TRACK_S,
    MODEL_RATE,
    WAV2VEC2_FILE,
)
from sy_whisper import heard_in  # noqa: E402 - follows the sys.path insert above

from lyricsmith_stems import (  # noqa: E402 - follows the sys.path insert above
    DECODE_MEMORY_LIMIT as DECODE_MEMORY_LIMIT,
    DECODE_TIMEOUT_S as DECODE_TIMEOUT_S,
    FFMPEG_ERROR_LINES as FFMPEG_ERROR_LINES,
    MIN_STD as MIN_STD,
    MIX_RATE as MIX_RATE,
    PCM_PEAK as PCM_PEAK,
    SHIFT_SEED as SHIFT_SEED,
    DecodeError as DecodeError,
    _failure_message as _failure_message,
    decode as _decode,
    decode_argv as decode_argv,
    decoded_bytes as decoded_bytes,
    mono as _mono,  # noqa: F401 - re-exported for sync tests
    pcm16 as _pcm16,
    seed_shift as _seed_shift,  # noqa: F401 - re-exported for sync tests
    stems as _stems,
)

#: wav2vec2's attention memory grows with the square of its input's length: a whole song
#: in one pass does not fit in 16 GB, so the vocals are scored 20 s at a time and the
#: windows' scores joined before the one alignment over the whole text.
WINDOW_SAMPLES: Final = 20 * MODEL_RATE
#: The feature extractor's shortest input; a shorter tail window is dropped.
MIN_WINDOW_SAMPLES: Final = 400
#: A letter's log-probability inside a break: far below any the model gives, so forced
#: alignment places no letter there, as measured; the blank keeps log-probability 0.
FORBIDDEN_LOG_PROB: Final = -1e4
#: Keeps a silent frame's RMS off sqrt(0), as the levels were measured.
MIN_MEAN_SQUARE: Final = 1e-12
#: One CTC forced alignment of the token ids over the emissions, one span a token.
Aligner = Callable[[Any, Sequence[int]], list[Span]]
#: The emissions with every letter forbidden over each frame range.
Masker = Callable[[Any, Sequence[FrameRange]], Any]


def build_parser() -> argparse.ArgumentParser:
    """The child's two options, both required."""
    parser = argparse.ArgumentParser(description="Time one track for the sync tool.")
    parser.add_argument("--request", required=True, help="the request file to read")
    parser.add_argument("--reply", required=True, help="the reply file to write")
    return parser


def _refuse_network() -> None:
    """Make every socket connection, datagram send and name lookup in this process fail."""
    lyricsmith_stems.refuse_network(
        "the sync tool's child process never uses the network"
    )


def _frame_levels(
    window: Any, frames: int
) -> list[float]:  # pragma: no cover - needs PyTorch; test_sy_child_torch runs it
    """*window*'s RMS over each of its *frames* emission frames, as measured."""
    import numpy

    samples = window.numpy()
    edges = numpy.linspace(0, samples.shape[0], frames + 1).astype(int)
    return [
        float(
            numpy.sqrt(
                numpy.mean(samples[edges[i] : edges[i + 1]] ** 2) + MIN_MEAN_SQUARE
            )
        )
        for i in range(frames)
    ]


def _levels(
    vocals: Any, others: Sequence[Any], window_frames: Sequence[int]
) -> Levels:  # pragma: no cover - needs PyTorch; test_sy_child_torch runs it
    """Each emission frame's RMS level of *vocals* and of the *others* combined.

    *window_frames* is each scored window's count of emission frames, in order; each
    window, cut as the vocals were scored, is read in one slice a frame. The rest's
    level is the root sum of squares of the other stems' own, as measured.
    """
    vocal_levels: list[float] = []
    rest_levels: list[list[float]] = [[] for _ in others]
    for index, frames in enumerate(window_frames):
        start = index * WINDOW_SAMPLES
        vocal_levels += _frame_levels(vocals[start : start + WINDOW_SAMPLES], frames)
        for stem_levels, stem in zip(rest_levels, others, strict=True):
            stem_levels += _frame_levels(stem[start : start + WINDOW_SAMPLES], frames)
    return Levels(tuple(vocal_levels), tuple(combined_level(rest_levels)))


def _require_pieces(pieces: Sequence[Any]) -> None:
    """Reject empty emission windows (audio shorter than `MIN_WINDOW_SAMPLES`)."""
    if not pieces:
        raise ValueError(
            f"track audio is too short to align "
            f"(< {MIN_WINDOW_SAMPLES} samples at {MODEL_RATE} Hz)"
        )


def _emissions(
    vocals: Any, others: Sequence[Any], model_dir: Path
) -> tuple[
    Any, float, Levels
]:  # pragma: no cover - needs PyTorch; test_sy_live runs it
    """wav2vec2's log-probabilities for *vocals*, window by window, and their seconds.

    *vocals* and the *others* are mono at `MODEL_RATE`. With the scores come each
    emission frame's levels of the vocals and of the *others* combined.
    """
    import torch
    import torchaudio

    bundle = torchaudio.pipelines.WAV2VEC2_ASR_BASE_960H
    if tuple(bundle.get_labels()) != LABELS:
        raise RuntimeError(
            "the model's labels are not the ones this tool tokenizes for"
        )
    if not (model_dir / WAV2VEC2_FILE).is_file():
        raise FileNotFoundError(model_dir / WAV2VEC2_FILE)
    model = bundle.get_model(
        dl_kwargs={"model_dir": str(model_dir), "progress": False}
    ).eval()
    pieces = []
    with torch.inference_mode():
        for start in range(0, int(vocals.shape[0]), WINDOW_SAMPLES):
            window = vocals[start : start + WINDOW_SAMPLES]
            # Only the tail window can be short, so the windows scored are the first
            # len(pieces), as _levels cuts them.
            if window.shape[0] >= MIN_WINDOW_SAMPLES:
                scores, _ = model(window[None])
                pieces.append(torch.log_softmax(scores, dim=-1)[0])
    _require_pieces(pieces)
    found = _levels(vocals, others, [int(piece.shape[0]) for piece in pieces])
    return torch.cat(pieces), float(vocals.shape[0]) / MODEL_RATE, found


def _align(
    emissions: Any, ids: Sequence[int]
) -> list[Span]:  # pragma: no cover - needs PyTorch; test_sy_live runs it
    """One CTC forced alignment of *ids* over *emissions*: one span per token."""
    import torch
    from torchaudio.functional import forced_align, merge_tokens

    targets = torch.tensor([list(ids)], dtype=torch.int32)
    path, scores = forced_align(emissions[None], targets, blank=BLANK)
    return [
        Span(s.start, s.end, float(s.score))
        for s in merge_tokens(path[0], scores[0].exp())
    ]


def _mask(
    emissions: Any, ranges: Sequence[FrameRange]
) -> Any:  # pragma: no cover - needs PyTorch; test_sy_child_torch runs it
    """*emissions* with every letter forbidden over *ranges*: only the blank is left."""
    masked = emissions.clone()
    for start, end in ranges:
        masked[start:end, :] = FORBIDDEN_LOG_PROB
        masked[start:end, BLANK] = 0.0
    return masked


def reply_spans(
    emissions: Any,
    request: Request,
    levels: Levels,
    frame_seconds: float,
    align: Aligner,
    mask: Masker,
) -> tuple[Any, list[Span]]:
    """The free alignment's spans: aligned once, and again with any break masked.

    CTC spreads lines across a long instrumental break. A break is looked for only after
    the second line's start in the first alignment, and masked only when the frames
    left still hold the text; otherwise, as on a track with no break, the first
    alignment stands. With the spans come the emissions they were aligned over, masked
    or not, for the alignment near known line starts to read the same ones.
    """
    first = align(emissions, request.ids)
    after = second_line_frame(request.line_of, first)
    if after is None:
        return emissions, first
    ranges = break_ranges(levels.vocal, levels.rest, frame_seconds, after)
    masked = sum(end - start for start, end in ranges)
    left = int(emissions.shape[0]) - masked
    if not ranges or left < frames_needed(request.ids):
        return emissions, first
    without = mask(emissions, ranges)
    return without, align(without, request.ids)


def _scored(
    vocals: Any, others: Sequence[Any], request: Request, heard: Heard
) -> Reply:
    """The reply for a text heard sung, or too little heard to judge: scored, aligned.

    With known line starts the text is aligned again near them, and that is the reply.
    """
    emissions, seconds, levels = _emissions(vocals, others, request.model_dir)
    frames = int(emissions.shape[0])
    frame_seconds = seconds / frames
    if frames_needed(request.ids) > frames:
        return Reply(STATUS_TOO_LONG, frames, frame_seconds, (), heard)
    over, free = reply_spans(emissions, request, levels, frame_seconds, _align, _mask)
    if request.starts_ms is None:
        return Reply(STATUS_OK, frames, frame_seconds, tuple(free), heard)
    held = hold(
        over.tolist(),
        request.ids,
        request.line_of,
        request.starts_ms,
        levels.vocal,
        free,
        frame_seconds,
    )
    if held is None:
        return Reply(STATUS_NO_FIT, frames, frame_seconds, (), heard)
    return Reply(STATUS_OK, frames, frame_seconds, held.spans, heard, held.lost)


def main(
    argv: Sequence[str] | None = None,
) -> int:
    """Read the request, time the track, write the reply; exit 0, or crash for the parent.

    A text whisper-cli did not hear sung is replied as such, with what it heard, before
    wav2vec2 loads. The vocals are separated either way, so a request carrying a kept
    transcript is still aligned against them when its text is heard.
    """
    # The parent decodes this process's error output as UTF-8.
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser().parse_args(argv)
    _refuse_network()
    request = load_request(Path(args.request).read_text(encoding="utf-8"))
    vocals, others = _stems(_decode(request.audio), request.model_dir)
    scratch = Path(args.reply).parent
    heard, transcript = heard_in(
        _pcm16(vocals), request, scratch, at_engine.run_bounded
    )
    # A transcript longer than the store keeps is not sent: the verdict still stands.
    kept = transcript if transcript_fits(transcript) else None
    reply: Reply | NotSung | HeardOnly
    if not request.align:
        # A hearing: what was heard is the whole reply, sung or not; nothing aligned.
        reply = heard_only(heard, kept)
    elif not_sung(heard):
        reply = NotSung(heard, kept)
    else:
        reply = _scored(vocals, others, request, heard)
    Path(args.reply).write_text(dump_reply(reply), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":  # pragma: no cover - run as a child process
    sys.exit(main())
