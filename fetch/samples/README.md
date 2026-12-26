# Samples

`lyricsmith fetch` queries live online lyrics providers (LRCLIB and optionally NetEase) and
prints a single JSON object to stdout without reading or modifying any audio file.

## Hand-verification run

Run from the repository root with Python 3.12 or later:

```bash
python lyricsmith.py fetch --artist "Example Artist" --title "Example Song" --no-netease
```

When no provider has lyrics for the query, stdout prints:

```json
{"kind": "none", "source": null, "text": null}
```

and the command exits `1`. When a provider matches timed or untimed lyrics, stdout prints
`"kind": "timed"` or `"kind": "untimed"` with `"source"` and `"text"` populated, and exits
`0`.
