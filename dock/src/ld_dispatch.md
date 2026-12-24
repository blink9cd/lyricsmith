# ld_dispatch

Internal helper invoked by `dock.py` for the manifest's item actions (`run`, `undo`,
`accept`, `sync`, and `words`) and global toolbar actions (`doctor`, `setup-models`,
`sweep`, and `triage`). Translates a dropped album folder or single audio track (`.mp3`,
`.flac`, `.m4a`, `.ogg`, and `.opus`) into the matching `lyricsmith.py album` or
`lyricsmith.py sync` command, dispatches global library and maintenance actions, and
optionally runs `tag_refresh` after lyrics are written or restored.

## Arguments

| Option | Required | Meaning |
| --- | --- | --- |
| `--dispatch` | Yes | Action to dispatch: `run`, `undo`, `accept`, `sync`, `words`, `doctor`, `setup-models`, `sweep`, or `triage`. |
| `--item` | Item actions only | Dropped album folder or supported audio track path. Refused on global actions. |
| `--library` | No | Music library folder used by `doctor`, `sweep`, and `triage` (ignored on item actions). |
| `--auto-tag-refresh` | No | Automatically run `tag_refresh` on changed tracks after `run`, `undo`, `sync`, `words`, or `sweep`. |
