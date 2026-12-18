# ld_dispatch

Internal helper invoked by `dock.py` for the manifest's `run`, `undo`, and `accept`
actions. Translates a dropped album folder or single audio track (`.mp3`, `.flac`, `.m4a`,
`.ogg`, `.opus`) into the matching
`lyricsmith.py album` command.

## Arguments

| Option | Required | Meaning |
| --- | --- | --- |
| `--dispatch` | Yes | Album action to dispatch: `run`, `undo`, or `accept`. |
| `--item` | Yes | Dropped album folder or supported audio track path. |
