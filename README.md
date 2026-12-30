# lyricsmith

Five tools for an album's lyrics, run through one command: `lyricsmith album` finds an
album's lyrics, embeds them, and checks them, `lyricsmith sweep` runs `album` over a whole
library, `lyricsmith transcribe` transcribes audio offline with whisper.cpp,
`lyricsmith sync` times a track's untimed lyrics against its own audio, offline, and
`lyricsmith fetch` looks up one track's lyrics read-only and prints JSON on stdout.

![Synced lyrics with the line currently being sung highlighted](docs/lyricsmith.webp)

`lyricsmith.py` is a thin dispatcher. Its own parser reads only the command name and
`--version`; everything after the command goes untouched to that tool's `main()`, whose
parser and companion doc stay the authority on its options. Each tool still runs alone as
`<command>/<command>.py`, and only the chosen tool's code is loaded.

Run through the dispatcher, a tool names itself by its command: its help reads
`usage: lyricsmith album ...`, its report header `lyricsmith album dry run: ...`, its
notices `lyricsmith album: ...`. The commands it prints for pasting back name it the same
way, as separate shell words: an album run's or strip's undo line and a compare's strip
lines start `lyricsmith album`, a sweep's undo lines `lyricsmith album` and its resume
line `lyricsmith sweep`, a sync run's embed lines `lyricsmith album` and its model fetch
lines `lyricsmith sync` and, for the whisper models, `lyricsmith transcribe`. lyricsmith
installs no `lyricsmith` command yet (see "Install"), so the `lyricsmith album`,
`lyricsmith sweep`, `lyricsmith sync`, `lyricsmith transcribe`, and `lyricsmith fetch` in
those notices and hints stand for the `python lyricsmith.py album`, `python lyricsmith.py
sweep`, `python lyricsmith.py sync`, `python lyricsmith.py transcribe`, and `python
lyricsmith.py fetch` invocations. Run alone, each tool names its entry
file, as one shell word whatever its name holds.

## Commands

| Command | Runs | What it does | Its options and behavior |
| --- | --- | --- | --- |
| `album` | `album/album.py` | Finds an album's lyrics (MP3, FLAC, M4A, OGG, and OPUS), embeds them, and checks them; strips them; undoes a run | `album/album.md` |
| `sweep` | `sweep/sweep.py` | Runs `album` over every album of a library holding a track without synced lyrics | `sweep/sweep.md` |
| `transcribe` | `transcribe/transcribe.py` | Transcribes audio offline into a timed `.lrc` and a plain `.txt` with whisper.cpp | `transcribe/transcribe.md` |
| `sync` | `sync/sync.py` | Times a track's untimed lyrics against its own audio, offline, into a labeled `.lrc` | `sync/sync.md` |
| `fetch` | `fetch/fetch.py` | Looks up one track's lyrics read-only (LRCLIB, plus NetEase unless opted out) and prints JSON on stdout | `fetch/fetch.md` |

`python lyricsmith.py COMMAND --help` prints that tool's own help: the same text its entry file
prints, apart from the program name.

## Install

Needs Python 3.12 or newer. Install into a virtual
environment, because Homebrew and Debian Python refuse a
system-wide `pip install`:

```bash
python3 -m venv .venv
# shellcheck source=/dev/null # the activate script exists only once the line above has run
source .venv/bin/activate
pip install .
```

The commands below assume the venv is active, so `python`
is the venv's interpreter.

`pip install .` installs the pinned dependencies `album`, `sweep`, and `fetch` need, listed under
`[project].dependencies` in `pyproject.toml`. To run the test suites as well, install the
`test` extra, which adds the one test-only library:

```bash
pip install ".[test]"
```

Either way, installing puts no code anywhere and installs no `lyricsmith` command: run
`python lyricsmith.py COMMAND` from the clone's root folder.

- **`transcribe`** needs none of those dependencies for full-mix runs, only whisper.cpp's
  `whisper-cli` program and its two models, about 1.6 GB together, fetched once with
  `python transcribe/transcribe.py --mode fetch-models`, as `transcribe/transcribe.md`
  ("Prerequisites") describes. Its optional `--vocals` flag separates vocals in a bounded
  child process before running `whisper-cli`, using `sync`'s interpreter, `ffmpeg` on
  `PATH`, and pinned htdemucs models; `--embed` and `--changed-list` run `album --offline`
  on changed albums.
- **`sync`** needs PyTorch and the rest of its stack, the whole resolved set pinned in
  `sync/requirements-sync.txt`, so that installing the other tools never pulls PyTorch in:
  `pip install -r sync/requirements-sync.txt` (plus `pip install .` for the core dependencies
  when installing into a dedicated `venv-sync`). PyTorch is a large download, and its size
  depends on the platform. The `sync` extra in `pyproject.toml` names only sync's five
  direct imports, at that file's versions, and is not the install route. sync also needs
  ffmpeg on `PATH` and its three models, about 460 MB together, fetched once with
  `python sync/sync.py --mode fetch-models`. It checks each track's words against its
  vocals before timing them, so it needs `transcribe`'s `whisper-cli` and two models as
  well. `sync/sync.md` ("Prerequisites") describes each.

### A Genius key

The Genius step needs an access token of your own. Without one, that step is skipped with
a notice and every other source is still asked. `sweep --mode genius-check` needs it
too, since it asks nothing but Genius's keyed API: without a token it exits `2` before
it reads a track or asks anything. To get one, sign in to Genius, create an
API client at <https://genius.com/api-clients>, and generate its client access token.
Then set it in the `GENIUS_ACCESS_TOKEN` environment variable, or put it in a config file
readable by you alone, as `album/album.md` ("The config file") describes:

```toml
[genius]
access_token = "<your Genius client access token>"
```

The tools import the shared libraries listed under `[tool.lyricsmith] shared_libraries`
in `pyproject.toml`, each a folder at the top of this repository (including `stdio_utf8`,
`help_formatter`, `run_lock`, `bounded_run`, `library_walk`, `html_page` for HTML pages,
`live_pid_guard` for `bounded_run`'s tests, and the macOS Dock app's supporting kits),
relative to the repository root. Every tool puts
those folders on `sys.path` through the manifest reader in `lyricsmith_project/`
(`lyricsmith_project/lyricsmith_project.md`). Nothing searches the folders above the
clone for them, in a shared temporary folder or the home folder, and a named folder that
is missing fails at once with a `SharedLibraryError` naming it and the key. The folders
are appended to `sys.path`, and each library's module must then load from its named
folder: a same-named module earlier on it (`PYTHONPATH`, site-packages) fails the run
with a `SharedLibraryError` naming both, rather than being run in its place, and so does
one shadowing a sibling tool's entry module. So a copy of this project made to run
elsewhere must carry those folders where its `pyproject.toml` names them.

Prefer a Python patch release that includes the fix for CVE-2025-6069 (gh-135462): without
it, `html.parser` takes quadratic time on some malformed pages, and the Bandcamp and
Tekstowo steps parse pages a server sends with it.

## Usage

```text
lyricsmith.py [--version] COMMAND [the command's own options]
```

Quick start (back up, fetch, embed, and check lyrics for one album folder; reverse with `--mode undo`):

```bash
python lyricsmith.py album --album path/to/album --mode run
```

| Option | Default | Description |
| --- | --- | --- |
| `--version` | off | Print the dispatcher's own name, its entry file's, and the project version from `pyproject.toml` (`unknown` when it cannot be read), then exit `0`. |
| `--help` | off | Print the commands, then exit `0`. After a command, `--help` is that command's own. |

Only the first argument is the dispatcher's. An option before the command, even one the
command itself takes, is refused rather than handed on.

## Exit codes

| Code | When |
| --- | --- |
| `0` | `--help` or `--version`. |
| `2` | No command, an unknown one (the message lists the commands), or an option before the command. |
| `2` | From any entry file, the dispatcher's or a tool's, run as a script, and from a tool the dispatcher runs: a shared library or a sibling tool's module it cannot locate, or one a same-named module earlier on `sys.path` would shadow. The `SharedLibraryError` is printed on stderr after the entry file's name, with no traceback. |
| any other | The tool's own exit code, passed back unchanged: see each tool's `Exit codes` section. |

## From Finder and the Dock

On macOS, `dock/dock.py` installs a Finder Quick Action, **Lyricsmith: Find lyrics**, and
a Dock app, **Lyricsmith**, both accepting album folders and single audio tracks (`.mp3`,
`.flac`, `.m4a`, `.ogg`, `.opus`). Install the Quick Action with the venv's interpreter:

```bash
python dock/dock.py --mode install-quick-action
```

Each folder is queued and run in turn as
`python lyricsmith.py album --album <the folder> --mode run --progress-lines`, and one
notification per folder says how many tracks got lyrics and how many need a look. Undo
one with `python lyricsmith.py album --album <the folder> --mode undo`. A drop never
runs `sync`.

The app's window shows the queue, the running folder's `track <n> of <total>`, and the history.
A folder's newest finished run offers **Find lyrics again**, **Undo** (which undoes that run after
asking), **Accept** (which archives manifests and removes `.lyricsmith/` backups after asking),
and **Sync timing**, offered when the run wrote untimed lyrics, which runs
`sync --mode run --extensions mp3,flac,m4a,ogg,opus --embed --progress-lines --record` on the
folder. **Word times**, offered on a finished Find lyrics, Sync timing, or Word times run, runs
the same command with `--word-times`, so an album timed before gets its word times too, whoever
timed it, unless sync finds a reason not to, such as line times that do not fit the singing. Most
stopped Word times runs can be started again from their own row: tracks that have word times are
skipped, and the others that sync can time are tried again. Both run in the interpreter that holds
sync's PyTorch stack, optionally named when the app is installed. Under **More**, finished rows also offer
**Preview accept**, **Strip lyrics**, **Prune backups**, **Check lyrics**, **Compare sources**,
and **Transcribe**.

The toolbar adds global actions that run without dropping a file or folder, grouped under
**Doctor**, **Setup** (**Setup models**, **Fetch large-v3**, **Fix config mode**, **Repair
config**, **Apply sync Python**, **Save config settings**, **Clear no-lyrics genres**,
**Clear tag-refresh script**, **Clear auto tag refresh**, and **Trim history**), and **Library**
(**Sweep library**, **Survey library**, **Check silence**, **Rescan missing**, **Triage
low-confidence**, and **Accept all backups**). Each emits a schema-1 record with per-item rows
and inline fix actions;
**Doctor** and every **Setup** action stay runnable even when `library_path` is unset.
**Rescan missing** runs `sweep --mode rescan` (with confirmation and optional `--ignore-history`
and `--dry-run`) over tracks missing lyrics or untimed lyrics past the cooldown.

The Settings window exposes 27 settings across six groups (**Library**, **Music.app**,
**Providers**, **Fetching**, **Sync & Transcribe**, and **Rescan**), including **Rescan cooldown
(days)** (`rescan_days`, default `90`) and **Tracks to rescan** (`rescan_kinds`: `missing` or
`missing+untimed`), plus two native secret entries (Genius API access token and MusicBrainz
contact) saved atomically to `~/.config/lyricsmith/config.toml` at mode `0600`.

Install the Dock app from the repository root (`--python "sync=..."` is optional; omit it
to use the app for `album` runs without installing sync's PyTorch stack, or pass it if you
want **Sync timing**, **Word times**, and **Transcribe --vocals** enabled):

```bash
python dock/dock.py --mode install-app
# or, with sync's interpreter:
python dock/dock.py --mode install-app --python "sync=<sync's interpreter>"
```

`dock/dock.md` covers the rest, the app's install included; the dispatcher has no `dock`
command.

## Lyrics sources and their terms

lyricsmith is meant for home use: for the lyrics of a music library you own, on your own
computer. It writes the lyrics it finds only into your own files, the supported audio files and the
sidecars beside them, and republishes none of them. Every source below is asked by
default. Five of them limit how they may be used, and keeping each one's terms is up to
you. Each has a `--no-*` option on `album` and `sweep` that leaves it out.

| Source | Terms | Option that leaves it out |
| --- | --- | --- |
| YouTube Music | Terms-limited: [YouTube's terms](https://www.youtube.com/t/terms) bar automated access | `--no-youtube-music` |
| Tekstowo.pl | Terms-limited: [its terms](https://www.tekstowo.pl/info/regulamin) allow home use only | `--no-tekstowo` |
| NetEase | Terms-limited: it publishes no terms for the undocumented routes the tool asks; [its user agreement](https://st.music.163.com/official-terms/service) is the nearest | `--no-netease` |
| Genius | Terms-limited: its API gives no lyrics, so the song page is read, which [Genius's terms](https://genius.com/static/terms) bar as scraping. A key of your own is needed | `--no-genius`; in `--mode fix-text`, `--hold-for-genius` too, which keeps and lists the tracks only Genius might have. `sweep --mode genius-check` asks only the keyed API's search, which reads no page; `sweep --mode paste` opens each page it lists in your own browser, and `album --mode paste` writes the lyrics you copy, asking nothing |
| Bandcamp | Terms-limited: [its terms](https://bandcamp.com/terms_of_use) allow personal, non-commercial use | `--no-bandcamp` |
| LRCLIB | Open: [LRCLIB](https://lrclib.net/) states no terms and no data license | none |
| MusicBrainz | Open: [it asks](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting) for one request a second and a User-Agent naming a contact; the tool paces itself to that and adds the `[musicbrainz]` contact from the config file when set | `--no-bandcamp`, the only step that asks it |

Which sources were ruled out, and why, are in `album/lyrics_sources.md`.

## Samples

`samples/README.md` points to each tool's own hand run.

## Tests

Each suite runs bare from the clone's root, after `pip install ".[test]"`:

```bash
python test_lyricsmith.py
python album/test_album.py
python sweep/test_sweep.py
python transcribe/test_transcribe.py
python sync/test_sync.py
python fetch/test_fetch.py
python dock/test_dock.py
```

and each shared library's suite the same way, as `python <library>/test_<library>.py`.
Album's live provider tests ask the real services, and the live ffmpeg, whisper.cpp,
and sync tests run external host tools; set `LYRICSMITH_OFFLINE=1` to skip them. The
live tool tests also skip themselves when the program, the models, or the sync install
they need is absent.

`test_lyricsmith.py` runs the dispatcher with a fake tool, so no tool runs, and checks
that each command's `--help` is its tool's own: it runs each entry file with `--help`
alone and through the dispatcher, and compares the two with the program name replaced
and whitespace collapsed, since argparse wraps the usage line by the name's length. Each
tool's own suites check that the name it is given reaches its help, its notices, and the
commands it prints. The located-libraries cases copy the project, its libraries left
out, into a scratch tree with a decoy of every shared library planted above it and beside
it, and point the copy's `pyproject.toml` at folders beside the tools; then they run each
entry file's `--help`. With one library missing, each run must fail naming it and never
load a decoy, an entry file exiting `2`; with all of them in place, each must succeed;
and a library or sibling tool planted earlier on `sys.path`, where `PYTHONPATH` would put
it, must be refused and never run. The locator's own cases are in
`lyricsmith_project/test_lyricsmith_project.py`.

## License

lyricsmith is free software, licensed under the GNU Affero General Public License,
version 3 or (at your option) any later version (`AGPL-3.0-or-later`). The full text is
in `LICENSE`.
