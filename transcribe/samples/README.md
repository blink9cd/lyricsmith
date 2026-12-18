# Samples

The input is whisper.cpp's own bundled `jfk.wav`, read from the installed whisper.cpp and
never committed here. It is in the public domain as a US government recording: an excerpt of
President Kennedy's 1961 inaugural address, a work of the federal government made in the
course of official duties.

Run the hand check from this tool's folder (`transcribe/`), because the `diff` paths are
relative, with any Python 3.12 or later (`python` from the active venv below; macOS's own
`python3` may be older and lack `tomllib`):

```bash
SAMPLE="$(dirname "$(dirname "$(realpath "$(command -v whisper-cli)")")")/share/whisper.cpp/jfk.wav"
OUT="$(mktemp -d "${TMPDIR:-/tmp}/transcribe.XXXXXX")"
python transcribe.py --path "$SAMPLE" --output-dir "$OUT"
diff "$OUT/jfk.lrc" samples/jfk.lrc
diff "$OUT/jfk.txt" samples/jfk.txt
```

| File | What it is |
| --- | --- |
| `jfk.lrc` | The expected timed transcript: the two label lines, then whisper.cpp's timestamped lines |
| `jfk.txt` | The expected plain transcript, left exactly as whisper.cpp wrote it |

The `.lrc`'s `[re:]` line names both the `lyricsmith transcribe` version and the whisper.cpp
version the sample was made with, and whisper.cpp's line timestamp can shift slightly across
releases or hardware, so the first `diff` may report those lines while `jfk.txt` matches
verbatim.

## Vocal-stem run (`--vocals`, `--tracks-from`, `--min-words`)

To verify the `--vocals` pipeline using `sync`'s interpreter (with `sync/requirements-sync.txt`
installed and the pinned htdemucs models fetched via `sync --mode fetch-models`), run over
a one-line list pointing to `jfk.wav` into a scratch folder. Replace the example interpreter
path below (`$HOME/.local/share/lyricsmith/venv-sync/bin/python`) with your own sync
virtual environment's Python binary:

```bash
OUT="$(mktemp -d "${TMPDIR:-/tmp}/transcribe-vocals.XXXXXX")"
printf '%s\n' "$SAMPLE" > "$OUT/tracks.txt"
"$HOME/.local/share/lyricsmith/venv-sync/bin/python" transcribe.py \
  --tracks-from "$OUT/tracks.txt" --vocals --min-words 10 --output-dir "$OUT/out"
diff "$OUT/out/jfk.txt" samples/jfk.txt
```

To verify the word floor, repeat into a fresh output folder with `--min-words 999`; the
run exits `0`, prints `under the floor 1`, and writes no `.lrc` or `.txt`.
