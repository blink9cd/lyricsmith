# dock

Run `lyricsmith album` on album folders or individual audio tracks (`.mp3`, `.flac`, `.m4a`,
`.ogg`, `.opus`) from Finder and the
Dock. `dock/dock.py` installs two front doors to one queue: a Finder Quick Action titled
**Lyricsmith: Find lyrics**, and a Dock app named **Lyricsmith**. Selecting one or more
album folders or supported audio files and choosing the Quick Action, or dropping them on the Dock
icon, queues each item and runs the album tool on each in turn, one at a time. The app's
window shows the queue, the running item's progress, and the history, and offers Undo, Sync
timing, Word times, and Accept on a finished run.

Everything but the manifest, the thin folder-or-track dispatcher in `dock.py`, and the icons
is the dock kit's: the queue, the runs, the run history, the notifications, the app, and
every option below. `dock.py` locates the kit, names `lyricsmith.dock.json`, and handles
`--dispatch <mode>` so a dropped supported audio
file routes to `--album <parent> --track <file>`, each album in a dropped folder routes to
`--album <folder>`, and global toolbar actions run without a dropped item. The kit's own docs,
`dock_kit.md`, `dock_kit_manifest.md`, and `dock_kit_app.md` in the kit's folder, cover the
queue, the history, the Quick Action, and the app in full.

## What a drop runs

For each dropped album folder or supported audio track, the dock dispatches through `dock.py` to this
project's `lyricsmith.py`, by its absolute path, whatever folder it was started from:

```text
python <this project>/lyricsmith.py album --album <the folder> --mode run --progress-lines
python <this project>/lyricsmith.py album --album <the parent folder> --track <the audio file> --mode run --progress-lines
```

`python` is the interpreter that installed the Quick Action or the app, so install with
the interpreter that holds the project's dependencies (`README.md`, "Install"). A
run embeds what it finds, writes its backup and manifest, and prints its usual summary
(`album/album.md`). `--progress-lines` adds two kinds of line: first, before any track,
one `backup: .lyricsmith/<run id>/` line naming the run's record once the backup has
written it, then one `track <n> of <total>` line per finished track. The app's window
reads the first to follow the record while the run goes on, and shows the others as the
run's progress. A run may take up to an hour; past that it is stopped and recorded as
timed out.

A drop does not get your shell's environment. Finder starts it with a minimal `PATH`, so
the Quick Action's install bakes in the `PATH` of the shell that ran it, which is how the
album tool finds `ffmpeg` for its silence check: install again after changing your
`PATH`. Nothing else is carried, and the shell reads only `~/.zshenv`, so a Genius key
exported as `GENIUS_ACCESS_TOKEN`, or a config folder moved with `XDG_CONFIG_HOME`, in a
shell profile is not seen. Configure both the Genius API access token and the MusicBrainz
contact directly in the Dock app's Settings window (via the native Secret Entry Sheet),
which saves them to `~/.config/lyricsmith/config.toml` with mode `0600` under `[genius]`
and `[musicbrainz]` (*The config file* in `album/album.md`).

**A dropped folder is split into albums.** An album is one job, disc folders and all. An
artist folder queues each of its albums, and a library folder each album of each artist;
an album holding no supported audio file is left out of them, and a drop that finds no
album says so and queues nothing. Inside the **Music library folder** of the Settings
window (`~/Music/Albums` until it is set) a folder's depth says which of the three it
is, as **Sweep library** reads it. Elsewhere its contents do; `library_walk.md` in the
shared library's folder has the rules and their limits. More than 50 albums asks before
queuing any. A dropped audio file is still one job, for that track alone.

A drop never runs `sync`, `sweep`, or `transcribe`, and never a mode but `run`. Album folders
and `.mp3`, `.flac`, `.m4a`, `.ogg`, and `.opus` files are taken; any other dropped file is refused, with a notification naming it.
On a finished run, **Undo** restores that run (for the whole album or the one dropped track),
**Sync timing** runs `sync --path <item> --mode run --extensions mp3,flac,m4a,ogg,opus --embed --progress-lines --record`
when any track got untimed lyrics, **Word times** runs the same command with `--word-times`
whether or not any did, and **Accept** (after confirmation) runs `album --mode accept
--apply` on the album folder to archive its manifests and remove `.lyricsmith/` backups.

## The notification

Its title is the album folder's name, and its message is read from the run's counts line
(*What goes to stdout and stderr* in `album/album.md`):

```text
<synced + unsynced> got lyrics, <removed> removed, <kept> kept, <not found + errors + flagged> need a look
```

So the counts line `synced 3 · unsynced 1 · unchanged 4 · not found 1 · … · errors 0 ·
flagged 1` reads `4 got lyrics, 0 removed, 0 kept, 2 need a look`; with one track to look at it reads
`needs`, as in `4 got lyrics, 0 removed, 0 kept, 1 needs a look`. A run that exits non-zero adds
`, exit N`. One that prints no counts line reads `finished (exit 0)` when it exits `0`.
With the app installed and allowed to post notifications, the app posts it; otherwise
the dock posts it itself.

## When a run fails

A run that fails without a counts line (a folder holding no supported audio file, say) is notified as
`failed: <reason>`, the reason being the last line the album tool wrote to stderr, with
the folder's full path cut to its name: `failed: no supported audio file under <the folder's name>`. With
no such line it reads `failed (exit N)`. A drop from Finder shows no alert of its own:
the notification is the whole report. Run by hand, the tool's stderr is still printed.

Stop, from the gear Finder shows in the menu bar while a Quick Action runs, ends the
whole run, the album tool included. That folder is not run again on its own: the next
drop records it in the history as `stopped before it finished`, with exit `-4` and one
notification, and goes on with its own folders. Drop the stopped folder again to run it.
A crash of the dock is recorded the same way, but the album tool may outlive it and still
be running; dropping that folder again then meets the album tool's own album lock, and
the run is refused until the first one ends.

## The Dock app

The window lists, under **Now**, the running folder with its `track <n> of <total>` and a
bar, and a line such as `3 waiting: Sample Album D and 2 more` that opens the waiting
folders; under **Done**, the history (a clean launch starts with an empty list and offers
**Restore history** in the toolbar to bring back earlier runs). A folder dropped on the icon or the window runs
**Find lyrics**; one dropped while another runs waits without taking the window from the
run in progress, and its pane reads `Starts after the run in progress.` Sync timing,
run with `--record`, keeps its own per-track record (`sync/sync.md`, "The run's record"),
as Word times does, so its pane lists each track timed, skipped, or failed, and why, as the
run fills it and once it ends: each action's own `record` rule reads sync's
`record: .lyricsmith/sync/<run id>/` line, and its own `tracks` rule reads the record,
tones `timed`, `re-timed`, and `word times added` as done, each skip and
`no word times` as quiet, and `not sung: left untimed`, `low confidence: time by hand`, and
each failure as needing a look, with the lines under its row as the reason. A finished row
offers **Find lyrics again**, **Timing** (**Sync timing**, **Word times**, **Transcribe**),
**Undo** (**Undo**, **Preview accept**, **Accept**, **Prune backups**), and **More**
(**Inspect**: **Check lyrics**, **Compare sources**; **Cleanup**: **Strip lyrics**), with
actionable review callouts on **Find lyrics**, **Sync timing**, **Word times**, and **Accept**:

| Action | Runs | Its summary |
| --- | --- | --- |
| **Find lyrics** | `album --mode run --progress-lines`, as a drop does. | `<N> got lyrics, <R> removed, <K> kept, <M> need a look`, as the notification. |
| **Sync timing** | `sync --path <the folder> --mode run --extensions mp3,flac,m4a,ogg,opus --embed --progress-lines --record`, in sync's own interpreter (*Install the app*); its `track <n> of <total>` lines draw the bar, by the same rule as Find lyrics. | `<N> tracks timed, <L> need a look`, from sync's footer count line (`sync/sync.md`, "Output and progress"). |
| **Word times** | Sync timing's command with `--word-times`, in the same interpreter and with the same bar: a `.ttml` holding a start and an end for every word, beside each `.lrc` it times and each one timed before, whoever timed it, unless sync finds a reason not to, such as low confidence, or line times that do not fit the singing (`sync/sync.md`, "Word times"). A `.lrc` timed before is not changed. | `<N> tracks timed, word times added to <M> timed before, <L> need a look`, from that count line. |
| **Transcribe** | `transcribe --mode transcribe --path <item> --extensions mp3,flac,m4a,ogg,opus --embed` (after confirmation); when `--vocals` is enabled in Settings, runs in sync's PyTorch interpreter from `roles.json`. | `<T> transcribed, <O> overwritten, <L> need a look`. |
| **Undo** | `album --mode undo`, after asking first: it undoes the newest Find lyrics run on the folder, and word times that no longer match the lyrics are removed. | `<N> tracks restored, <E> errors`, from undo's `undone … · already undone … · errors … · unchanged …` line: only the tracks undo put back count, not those it found as the backup left them. |
| **Preview accept** | `album --mode accept` (report only, album-wide even on a single-track drop). | `<N> runs to accept, <R> at risk, <E> errors`. |
| **Accept** | `album --mode accept --apply`, after asking first: archives the album's manifests and removes `.lyricsmith/` backups (album-wide even on a single-track drop). | `<N> runs accepted, <R> at risk, <E> errors`, from accept's `removed … · at risk … · errors …` line. |
| **Prune backups** | `album --mode prune`, after asking first: removes unneeded `.lyricsmith/` run folders (album-wide even on a single-track drop). | `<R> pruned, <K> kept, <E> errors`. |
| **Check lyrics** | `album --mode check`. | `<P> passed, <F> flagged, <E> errors`. |
| **Compare sources** | `album --mode compare`. | `<A> agree, <F> flagged, <N> no second source, <U> not judged, <E> errors`. |
| **Strip lyrics** | `album --mode strip`, after asking first (with Undo backup). | `<S> stripped, <E> errors`. |

The Dock app's toolbar also offers global (`scope: "global"`) actions that run
without dropping a file or folder, grouped under **Doctor**, **Setup** (**Models**,
**Config**, **Maintenance**), and **Library** (**Scan**, **Fix**, **Inspect**, **Backups**).
Each global action emits a schema-1 `dock-record:` JSON record with per-check, per-model,
per-album, or per-track rows and allowlisted inline fix actions (`open-settings`,
`reset-settings`, `run-global`, `open-secret`, `reveal`). **Doctor** and every **Setup**
action declare `requires_setting: false` so they stay runnable even when `library_path` is
unset or `tool-settings.json` is unreadable:

| Toolbar Action | Runs | Its summary |
| --- | --- | --- |
| **Doctor** | Preflight check of Python, core packages, `config.toml` secrets/permissions/XDG alignment, `roles.json` and sync's PyTorch stack, `history.jsonl` size, `ffmpeg`, `whisper-cli`, pinned models (size and SHA-256), the music library folder, and optional `tag_refresh`. | `<O> ok, <W> warnings, <F> failures`. |
| **Setup models** | `transcribe --mode fetch-models` followed by `sync --mode fetch-models`. | `<R> models ready, <F> failed`. |
| **Fetch large-v3** | `transcribe --mode fetch-models --whisper-model ggml-large-v3.bin` (after confirmation). | `<R> models ready, <F> failed`. |
| **Save config settings** | Persists explicitly set `[no_lyrics] genres` and `[tag_refresh]` settings into `config.toml` atomically (`0600`), surfaces any key still set in `config.toml` while blank in Dock Settings with an inline clear action, and skips no-op writes. | `<U> updated, <E> failed`. |
| **Clear no-lyrics genres** | Removes `[no_lyrics]` from `config.toml` to restore the built-in genre list. | `<U> updated, <E> failed`. |
| **Clear tag-refresh script** | Removes `[tag_refresh] script` from `config.toml`. | `<U> updated, <E> failed`. |
| **Clear auto tag refresh** | Removes `[tag_refresh] auto` from `config.toml`. | `<U> updated, <E> failed`. |
| **Apply sync Python** | Validates the configured Sync Python interpreter and saves `roles.json`'s `sync` role. | `sync interpreter: ok\|failed`. |
| **Fix config mode** | Restricts `config.toml` permissions to `0600` (`O_NOFOLLOW` + `fchmod`). | `<F> fixed, <E> failed`. |
| **Repair config** | Moves an unreadable `config.toml` aside and creates an empty mode-`0600` file (after confirmation). | `<R> repaired, <E> failed`. |
| **Trim history** | Moves `history.jsonl` aside under `history.lock` so the Dock queue starts fresh (after confirmation). | `<M> moved aside, <E> failed`. |
| **Survey library** | `sweep --mode survey` across the music library. | `<A> albums, <V> to visit`. |
| **Check silence** | `sweep --mode silence` across the music library. | `<A> albums, <S> silent, <U> unmeasured, <K> skipped, <L> left`. |
| **Sweep library** | `sweep --mode run` over the configured music library folder (after confirmation). | `<D> done, <E> errors, <O> offline, <N> albums left`. |
| **Rescan missing** | `sweep --mode rescan` over tracks missing lyrics (or untimed when configured) with optional `--ignore-history` and `--dry-run` (after confirmation). | `<G> got lyrics, <M> still missing, <S> skipped, <E> errors`. |
| **Triage low-confidence** | Scans active (non-undone) `.lyricsmith/` album manifests and sync records for low-confidence, not-sung, flagged, and errored tracks. | `<L> low confidence, <N> not sung, <F> flagged, <E> errors, <U> unreadable across <A> albums`. |
| **Accept all backups** | `sweep --mode accept --apply` across the music library (after confirmation). | `<C> cleared, <R> refused, <A> at risk, <E> errors`. |

### Settings and secrets

The Dock app's Settings window exposes settings across six groups (Library, Music.app, Providers, Fetching, Sync & Transcribe, and Rescan; see `dock/lyricsmith.dock.json` for the complete list) and two native secret entries:

- **Music library folder** (`library_path`): optional folder passed as `--library` to
  **Doctor**, **Sweep library**, **Survey library**, **Check silence**, **Rescan missing**,
  **Triage low-confidence**, and **Accept all backups** (defaults to `~/Music/Albums` when
  left blank).
- **Auto-refresh Music.app tags after writing lyrics** (`auto_tag_refresh`): optional
  switch that passes `--auto-tag-refresh` to **Find lyrics**, **Undo**, **Strip lyrics**,
  **Sync timing**, **Word times**, **Transcribe**, **Sweep library**, and **Rescan missing**,
  automatically running an optional external
  `tag_refresh` companion script (such as the one from `apple-music-toolbox`, or any custom
  script accepting `--tracks-from <file>` with one absolute track path per line) when any
  tracks changed. You can also enable it in `~/.config/lyricsmith/config.toml` under
  `[tag_refresh]` with `auto = true` and an optional `script = "..."` path (or put
  `tag_refresh` on `PATH`).
- **Rescan cooldown (days)** (`rescan_days`): optional integer (`0` to `3650`, default `90`)
  passed as `--rescan-days` (`--since`) to **Rescan missing** so recently checked tracks are
  skipped.
- **Tracks to rescan** (`rescan_kinds`): choice of `missing` (no lyrics only, default) or
  `missing+untimed` (no lyrics and untimed-only tracks), passed as `--rescan-kinds` to
  **Rescan missing**.
- **Genius API access token** and **MusicBrainz contact**: entered through the Dock app's
  native `SecureField` Secret Entry Sheet and saved atomically to
  `~/.config/lyricsmith/config.toml` (`0700` folder, `0600` file, symlink-refusing).

Every item follow-up action declares `offer_without_record: true`, so rows that kept no
record pointer (such as **Undo**, **Check lyrics**, **Compare sources**, **Prune backups**,
**Accept**, **Preview accept**, **Strip lyrics**, or **Transcribe**) remain actionable
instead of dead-ending. **Sync timing** is offered on **Find lyrics** rows when at least one
track is `unsynced`; all other follow-up actions use `offered_on: "*"` and stay available on
every finished item row.

The pane's buttons stay in one fixed row: Show in Finder, **Find lyrics again**, **Timing**,
**Undo**, **More**, Stop, and Remove (`dock_kit_app.md`, "The pane's buttons"). A grayed
**Sync timing** after a run with no `unsynced` track says `No track got untimed lyrics in this run`.

Sync's count line names only the outcomes a run saw, such as
`timed 1, skip: listed as not sung 2`, or reads `nothing to time`, so the pattern finds
`timed <N>` anywhere in it and matches it without one too; the summary's `defaults` then
reads the missing count as 0, and a run that timed no track reads `0 tracks timed`. Word
times reads `word times added <N>` the same way. A run that printed no count line at all still reads `finished (exit 0)`.

Stop, in the window, sends the Ctrl-C signal (`SIGINT`) to the running action, giving it
its manifest `stop.grace_seconds` window (360 seconds for write and long-running modes
such as `album` writes, `sync`, `words`, `transcribe`, `sweep`, `sweep-silence`, and
`rescan`; 15 to 60 seconds for read-only or quick setup actions) before it is killed.

The tracks pane reads the run's record, `<the folder>/.lyricsmith/<run
id>/manifest.json`, named by the run's `backup:` line. It reads it while the run goes on
and after: album rewrites the record after each track, so the rows fill in one by one.
While the run goes on, each track not reached yet reads `pending`, under the album's
cover and a progress bar; after it ends, such a track reads `not reached`. The cover
is the first of `cover.jpg`, `cover.jpeg`, `cover.png`, `folder.jpg`, `folder.jpeg`,
`folder.png`, `front.jpg`, and `front.png` in the folder, matched without regard to
case, then the picture embedded in the first track, and otherwise the app's icon.

Each track shows its outcome, its source, and its kind: `not found` and `error` are
marked for a look, and so is a track whose check flagged its lyrics; `no lyrics
expected` and `silent` are shown quietly; the rest are done. A track a Stop interrupted
is recorded as an `error` whose type is `KeyboardInterrupt`, and reads `stopped`,
quietly, not as an error. The source is the value the record keeps, such as `Lrclib`,
not the label the summary prints.

A track marked for a look has a gray line under its row for each reason the record gives:

| The track | Its line |
| --- | --- |
| flagged by the check | `flagged: <rule> (<detail>)`, one line per flag, as the summary's check column words it, such as `flagged: lyrics on a no-lyrics genre (Stand-up Comedy)` |
| failed | `failed at <stage>: <message>`, the stage and message the summary prints after `ERROR` |
| not found | `no lyrics source had this track` |

## Undo by hand

Undo a run by hand like any other album run, typed in this project's root folder:

```bash
python lyricsmith.py album --album "<the folder>" --mode undo
```

## Install the Quick Action

From this project's root folder, with the interpreter that holds the project's
dependencies, in the shell whose `PATH` drops should use:

```bash
python dock/dock.py --mode install-quick-action
```

That writes `~/Library/Services/Lyricsmith: Find lyrics.workflow` (Finder shows the colon in that file name as a slash), baking in that interpreter and
`dock/dock.py`'s own path and your `PATH`, so move the project, or change your `PATH`,
and install again.

macOS lists a new Quick Action switched off, in neither menu. One of install's closing lines
says how to switch it on, once: right-click a folder, choose Quick Actions > Customize…, and check
**Lyricsmith: Find lyrics**. It then sits under right-click > Quick Actions. The checkmark is kept under
the title, so installing again keeps it; the dock never changes that setting itself. Changing the manifest's title starts over: uninstall under the old title first, since uninstall finds the bundle by the current title, then check the new one once.

Finder keeps showing a Quick Action's old menu image, or none, until it is relaunched, so
install's last line says so: `Relaunch Finder to see the menu image: hold Option,
right-click Finder in the Dock, and choose Relaunch.` The dock never relaunches Finder
itself. To remove the Quick Action:

```bash
python dock/dock.py --mode uninstall-quick-action
```

## Install the app

The app's **Sync timing**, **Word times**, and **Transcribe** with `--vocals` run in the
`sync` interpreter, whose environment must hold both the project's core dependencies
(`pyproject.toml`, including `mutagen`, `requests`, `urllib3`, and `lyricsgenius`) and
sync's PyTorch stack (`sync/requirements-sync.txt`), which the project's main interpreter
need not carry.
`--python sync=<path>` is optional when installing: omit it to use the app for `album`
runs without installing sync's PyTorch stack, or pass it to enable **Sync timing**,
**Word times**, and **Transcribe --vocals**. From this project's root folder in the
repository's main checkout, with the interpreter that holds the project's dependencies
(and with the sync environment at, for example,
`$HOME/.local/share/lyricsmith/venv-sync` if you want those actions):

```bash
python dock/dock.py --mode install-app
# or, with sync's interpreter:
python dock/dock.py --mode install-app --python "sync=$HOME/.local/share/lyricsmith/venv-sync/bin/python"
```

That builds the app's Swift package, copies the pre-rendered `icon/AppIcon.icns` (or
renders it from the SVG drawings in `icon/` when `AppIcon.icns` is absent or regenerated;
see `signed_app`'s `signed_app.md`), signs it with the identity the signing setting names, and
installs `~/Applications/Lyricsmith.app`. Open it once afterward, so macOS asks whether
it may post notifications. Install needs Xcode's command-line tools and a signing identity
(plus Inkscape only when `icon/AppIcon.icns` is absent or being regenerated); the kit's
`dock_kit_app.md` lists each refusal and step. Install again
after moving the project or the sync environment: both paths are baked in. To remove it:

```bash
python dock/dock.py --mode uninstall-app
```

## Options

| Option | Default | Description |
| --- | --- | --- |
| `--mode` | required | `enqueue`, `drain`, `enqueue-and-drain`, `status`, `stop`, `remove`, `forget`, `install-quick-action`, `uninstall-quick-action`, `install-app`, or `uninstall-app`. |
| `--items` | none | The folders or supported audio files to queue; taken by `enqueue` and `enqueue-and-drain` only. |
| `--via-app` | off | `enqueue-and-drain` only: with the Dock app installed, open it on the first job queued, before the drain (what the Quick Action passes). |
| `--action` | `run` | What those two queue the items for: any action declared in `lyricsmith.dock.json` (`run`, `sync`, `words`, `transcribe`, `undo`, `accept-preview`, `accept`, `prune`, `check`, `compare`, `strip`, `doctor`, `setup-models`, `fetch-large-model`, `apply-config-settings`, `apply-sync-python`, `clear-no-lyrics-genres`, `clear-tag-refresh-script`, `clear-auto-tag-refresh`, `fix-config-permissions`, `repair-config`, `trim-history`, `sweep-survey`, `sweep-silence`, `sweep`, `rescan`, `triage`, or `sweep-accept`). |
| `--yes` | off | Those two only: queue more than 50 albums from dropped folders without asking first. |
| `--job` | none | The job `stop`, `remove`, and `forget` act on. |
| `--rows` | `5` | How many history rows `--mode status` shows. |
| `--format` | `text` | `--mode status`'s output: `text`, or `json` for the app. |
| `--python` | this interpreter | `install-app` only: `sync=<path>` for sync's interpreter, and `=<path>` for the one the app runs everything else with. |
| `--signing-config` | `~/.config/swift_gate/signing.toml` | `install-app` only: the signing setting naming the identity. |

`--mode status` prints how many folders are waiting, whether a run is going on, and the
newest history rows. The queue and history live in
`~/Library/Application Support/lyricsmith-dock`.

## Exit codes

These are for a run typed by hand. A drop from Finder ignores them, so it never raises an
alert; its notifications say how each folder went.

| Code | When |
| --- | --- |
| `0` | Every folder was queued and every run exited `0`. |
| `1` | A folder was refused, or its run failed. |
| `2` | The dock could not run (the kit's doc lists why), or a shared library it imports is missing or shadowed: see *Exit codes* in `README.md`. |

## Tests

`test_dock.py` loads the manifest from its real path, builds each action's command
without running it, renders the lines `album/album.md` and `sync/sync.md` show, checks
that every outcome the album records has a tone, that the stopped track's rule, each
reason, and the note name fields and values the album records, and runs `dock.py` with
`--help` and `--mode status` in a fresh interpreter under a temporary home, where it also
imports everything `install-app` reaches. Nothing there installs a Quick Action or the
app, or runs `album`. `album/tests/test_lyrics_dock_lines.py` and
`sync/tests/test_sy_dock_lines.py` read the manifest's patterns, through the kit's own
readers, against what a real run, undo and sync print, each on invented tracks; the
album's also builds each track's row from the record a real run wrote, a flagged, a
not-found, a failed, and a stopped track among them, as the window does.
