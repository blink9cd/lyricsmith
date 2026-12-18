# dock

Run `lyricsmith album` on album folders or individual audio tracks (`.mp3`, `.flac`, `.m4a`,
`.ogg`, `.opus`) from Finder and the
Dock. `dock/dock.py` installs two front doors to one queue: a Finder Quick Action titled
**Lyricsmith: Find lyrics**, and a Dock app named **Lyricsmith**. Selecting one or more
album folders or supported audio files and choosing the Quick Action, or dropping them on the Dock
icon, queues each item and runs the album tool on each in turn, one at a time. The app's
window shows the queue, the running item's progress, and the history, and offers Undo, Sync
timing, and Accept on a finished run.

Everything but the manifest, the thin folder-or-track dispatcher in `dock.py`, and the icons
is the dock kit's: the queue, the runs, the run history, the notifications, the app, and
every option below. `dock.py` locates the kit, names `lyricsmith.dock.json`, and handles
`--dispatch <run|undo|accept> --item <path>` so a dropped supported audio file routes to `--album <parent>
--track <file>` while a dropped folder routes to `--album <folder>`. The kit's own docs,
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
shell profile is not seen. Put the key in the config file instead, as `access_token`
under `[genius]` in `~/.config/lyricsmith/config.toml` (*The config file* in
`album/album.md`).

A drop never runs `sync`, `sweep`, or `transcribe`, and never a mode but `run`. Album folders
and `.mp3`, `.flac`, `.m4a`, `.ogg`, and `.opus` files are taken; any other dropped file is refused, with a notification naming it.
On a finished run, **Undo** restores that run (for the whole album or the one dropped track),
**Sync timing** runs `sync --path <item> --mode run --embed --progress-lines --record` when
any track got untimed lyrics, and **Accept** (after confirmation) runs `album --mode accept
--apply` on the album folder to archive its manifests and remove `.lyricsmith/` backups.

## The notification

Its title is the album folder's name, and its message is read from the run's counts line
(*What goes to stdout and stderr* in `album/album.md`):

```text
<synced + unsynced> got lyrics, <not found + errors + flagged> need a look
```

So the counts line `synced 3 · unsynced 1 · unchanged 4 · not found 1 · … · errors 0 ·
flagged 1` reads `4 got lyrics, 2 need a look`; with one track to look at it reads
`needs`, as in `4 got lyrics, 1 needs a look`. A run that exits non-zero adds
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
folders; under **Done**, the history. A folder dropped on the icon or the window runs
**Find lyrics**; one dropped while another runs waits without taking the window from the
run in progress, and its pane reads `Starts after the run in progress.` Sync timing,
run with `--record`, keeps its own per-track record (`sync/sync.md`, "The run's record"),
so its pane lists each track timed, skipped, or failed, and why, as the run fills it and
once it ends: the sync action's own `record` rule reads sync's
`record: .lyricsmith/sync/<run id>/` line, and its own `tracks` rule reads the record,
tones `timed` and `re-timed` as done, each skip and `not sung: left untimed` as quiet,
and `low confidence: time by hand` and each failure as needing a look, with the lines
under its row as the reason. A finished Find lyrics run that is still its folder's newest
row offers the other three actions as buttons, on its row and on its notification:

| Action | Runs | Its summary |
| --- | --- | --- |
| **Find lyrics** | `album --mode run --progress-lines`, as a drop does. | `<N> got lyrics, <M> need a look`, as the notification. |
| **Undo** | `album --mode undo`, after asking first: it undoes the newest Find lyrics run on the folder. | `<N> tracks restored, <E> errors`, from undo's `undone … · already undone … · errors … · unchanged …` line: only the tracks undo put back count, not those it found as the backup left them. |
| **Sync timing** | `sync --path <the folder> --mode run --embed --progress-lines --record`, in sync's own interpreter (*Install the app*); its `track <n> of <total>` lines draw the bar, by the same rule as Find lyrics. | `<N> tracks timed`, from sync's footer count line (`sync/sync.md`, "Output and progress"). |
| **Accept** | `album --mode accept --apply`, after asking first: it archives the album's manifests and removes `.lyricsmith/` backups. | `<N> runs accepted, <E> errors`, from accept's `removed … · at risk … · errors …` line. |

Undo and Accept are always offered; Sync timing only when the run's counts line reports at least one
`unsynced` track. The pane's buttons stay in one fixed row, Show in Finder, Undo
(`arrow.uturn.backward`), Sync timing (`metronome`), Accept (`checkmark.circle`), Stop, and Remove, and one that does not
apply is grayed, saying why on hover (`dock_kit_app.md`, "The pane's buttons"); a grayed
Sync timing after a run with no `unsynced` track says `No track got lyrics in this run`, and
Undo, Sync timing, or Accept on a finished undo, sync, or accept row says `Only on a Find lyrics run`.

Sync's count line names only the outcomes a run saw, such as
`timed 1, skip: listed as not sung 2`, or reads `nothing to time`, so the pattern finds
`timed <N>` anywhere in it and matches it without one too; the summary's `defaults` then
reads the missing count as 0, and a run that timed no track reads `0 tracks timed`. A run
that printed no count line at all still reads `finished (exit 0)`.

Stop, in the window, sends each of the four the Ctrl-C signal, so album finishes the
save in hand and records where it stopped, and sync prints its footer; each is given six
minutes before it is killed.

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

The app's Sync timing runs `sync` in its own interpreter, the one whose environment holds
sync's PyTorch stack (`sync/requirements-sync.txt`), which the project's main interpreter
need not carry. `--python sync=<path>` is optional when installing: omit it to use the app
for `album` runs without installing sync's PyTorch stack, or pass it to enable **Sync
timing**. From this project's root folder in the repository's main checkout, with the
interpreter that holds the project's dependencies (and with the sync environment at, for
example, `$HOME/.local/share/lyricsmith/venv-sync` if you want **Sync timing**):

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
| `--action` | `run` | What those two queue the items for: `run`, `undo`, `sync`, or `accept`. |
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
