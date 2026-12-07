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
