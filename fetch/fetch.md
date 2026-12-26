# `lyricsmith fetch`

Read-only single-track lyrics lookup returning JSON on stdout without modifying any audio
file or writing sidecars. Used by companion tools such as `listensmith relay` when
auto-fetching missing lyrics for a playing track.

## Usage

```bash
python lyricsmith.py fetch --artist "Artist" --title "Track" --album "Album" --duration 215 --timeout 15.0
python lyricsmith.py fetch --artist "Artist" --title "Track" --no-netease
```

## Options

| Option | Required | Default | Purpose |
| --- | --- | --- | --- |
| `--artist` | yes | — | Track artist name to search for. |
| `--title` | yes | — | Track title to search for. |
| `--album` | no | `""` | Optional album name to refine provider matching. |
| `--duration` | no | none | Optional track duration in seconds (finite, `> 0` and `<= 86400`). |
| `--timeout` | no | `15.0` | Per-provider network deadline in seconds (finite, `> 0` and `<= 300`). |
| `--no-netease` | no | off | Skip NetEase and query LRCLIB only (NetEase publishes no terms for the routes asked). |

## Output and Exit Codes

Prints a single JSON object to stdout:

- `{"kind": "timed", "source": "<provider>", "text": "<lrc text>"}` — exit `0`
- `{"kind": "untimed", "source": "<provider>", "text": "<plain text>"}` — exit `0`
- `{"kind": "none", "source": null, "text": null}` — exit `1`
- Invalid arguments — error message on stderr, exit `2`
- `{"kind": "error", "source": null, "text": null}` with error message on stderr — all providers failed or timed out, exit `3`
