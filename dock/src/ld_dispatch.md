# ld_dispatch

Internal helper invoked by `dock.py` for the manifest's item actions (`run`, `undo`,
`accept`, `accept-preview`, `strip`, `prune`, `check`, `compare`, `sync`, `words`, and
`transcribe`) and global toolbar actions (`doctor`, `setup-models`, `fetch-large-model`,
`fix-config-permissions`, `repair-config`, `apply-sync-python`, `apply-config-settings`,
`trim-history`, `sweep`, `sweep-survey`, `sweep-silence`, `sweep-accept`, `rescan`, and
`triage`).
Translates a dropped album folder or single audio track (`.mp3`, `.flac`, `.m4a`, `.ogg`,
and `.opus`) into the matching `lyricsmith.py` command, forwards only the settings each
mode accepts, mirrors `accept` exit-2 `refused:` lines to stderr, dispatches global
library and maintenance actions, and optionally runs `tag_refresh` afterward.

## Arguments

| Option | Required | Meaning |
| --- | --- | --- |
| `--dispatch` | Yes | Action to dispatch (any item or global action declared in `lyricsmith.dock.json`). |
| `--item` | Item actions only | Dropped album folder or supported audio track path. Refused on global actions. |
| `--library` | No | Music library folder used by `doctor`, `sweep*`, `rescan`, and `triage`. |
| `--auto-tag-refresh` | No | Automatically run `tag_refresh` on changed tracks after write modes. |
| `--tag-refresh-script` | No | Optional `tag_refresh` script or executable path. |
| `--clear-tag-refresh-script` | No | Clear `[tag_refresh] script` in `config.toml` during `apply-config-settings` (overrides `--tag-refresh-script` and stored settings). |
| `--clear-auto-tag-refresh` | No | Clear `[tag_refresh] auto` in `config.toml` during `apply-config-settings`. |
| `--no-genius`, `--no-netease`, `--no-bandcamp`, `--no-youtube-music`, `--no-tekstowo` | No | Provider opt-out flags forwarded to `album run`, `album compare`, `sweep run`, and `rescan`. |
| `--only-providers` | No | Comma-separated provider subset forwarded to `album run` and `album compare`. |
| `--no-lyrics-genres` | No | Comma-separated genres written to `[no_lyrics] genres` by `apply-config-settings`. |
| `--clear-no-lyrics-genres` | No | Clear `[no_lyrics] genres` in `config.toml` during `apply-config-settings` (overrides `--no-lyrics-genres` and stored settings). |
| `--refetch-untimed`, `--refetch-implausible`, `--fresh`, `--offline` | No | Fetch control flags forwarded where accepted by `album` and `sweep`. |
| `--lang` | No | Preferred ISO 639-2 lyrics language. |
| `--sync-python` | No | Candidate Python interpreter path validated and saved to `roles.json` by `apply-sync-python`. |
| `--whisper-cli` | No | Optional `whisper-cli` executable forwarded to `sync`, `words`, `transcribe`, and `doctor`. |
| `--sync-overwrite`, `--by-hand-list`, `--heard-dir` | No | Sync options forwarded to `sync` and `words`. |
| `--whisper-model`, `--language`, `--vocals` | No | Transcribe options forwarded to `transcribe`. |
| `--rescan-days` | No | Rescan cooldown in days used by `rescan`. |
| `--rescan-kinds` | No | Track kinds (`missing` or `missing+untimed`) used by `rescan`. |
| `--ignore-history`, `--dry-run` | No | Rescan flags forwarded to `sweep --mode rescan`. |
