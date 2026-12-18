# at_vocals_child.py

The bounded child process that separates one track's vocals for `transcribe.py --vocals`,
started once per track by `at_vocals.py`. Running one track per process lets the parent
enforce both a wall-clock timeout and a process-tree memory bound around PyTorch's
separation calls, and ensures PyTorch memory returns to the system when the process exits.

Before loading any model it refuses every socket connection, datagram send, and name
lookup (`lyricsmith_stems.refuse_network`). Decoding uses the shared `ffmpeg` allowlist
(`file` protocol and audio demuxers only), and separation writes a 16 kHz mono 16-bit
PCM WAV to `--out` inside the parent's private temporary folder.

## Options

| Option | Default | Meaning |
| --- | --- | --- |
| `--audio` | required | absolute path to the audio file to decode |
| `--model-dir` | required | folder holding the pinned htdemucs model files |
| `--out` | required | output path for the 16 kHz mono WAV vocal stem |

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | the vocal stem WAV was written |
| `2` | a missing or unknown option, or a shared library could not be located |
