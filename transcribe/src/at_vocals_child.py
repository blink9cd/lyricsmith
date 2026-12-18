"""The child process that separates one track's vocals for `transcribe --vocals`.

`at_vocals` runs it as ``python at_vocals_child.py --audio <file> --model-dir <dir>
--out <wav>``, one track a process, so the parent's timeout and memory bound cover
PyTorch's separation calls and the memory is returned when it exits. Before loading
anything it refuses the network: models are read from ``--model-dir`` only.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
_PROJECT_DIR = Path(__file__).resolve().parents[2]
_READER_DIR = str(_PROJECT_DIR / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(entry for entry in sys.path if entry != _READER_DIR)]
import lyricsmith_project  # noqa: E402 - import follows sys.path bootstrap above

lyricsmith_project.add_shared_libraries(exit_on_failure=__name__ == "__main__")

import at_located  # noqa: E402, F401 - ensures shared libraries are located first
import lyricsmith_stems  # noqa: E402 - follows sys.path bootstrap above
import stdio_utf8  # noqa: E402 - follows sys.path bootstrap above
from lyricsmith_stems import (  # noqa: E402 - follows sys.path bootstrap above
    decode as _decode,
    pcm16 as _pcm16,
    stems as _stems,
    write_wav as _write_wav,
)


def build_parser() -> argparse.ArgumentParser:
    """The child's three required options."""
    parser = argparse.ArgumentParser(
        description="Separate one track's vocals into a 16 kHz mono WAV."
    )
    parser.add_argument("--audio", required=True, help="absolute audio file path")
    parser.add_argument("--model-dir", required=True, help="folder with pinned models")
    parser.add_argument("--out", required=True, help="output 16 kHz mono WAV path")
    return parser


def _refuse_network() -> None:
    """Make every socket connection, datagram send, and name lookup fail."""
    lyricsmith_stems.refuse_network(
        "the transcribe tool's vocal-separation child process never uses the network"
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Refuse the network, separate the vocal stem, write the WAV, and exit 0."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser().parse_args(argv)
    _refuse_network()
    vocals, _others = _stems(_decode(Path(args.audio)), Path(args.model_dir))
    _write_wav(Path(args.out), _pcm16(vocals))
    return 0


if __name__ == "__main__":  # pragma: no cover - run as a child process
    sys.exit(main())
