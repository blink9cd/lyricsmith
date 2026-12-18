# lyricsmith dock samples

A hand run of `dock/dock.py` on the album tool's invented sample album, with no real
music and no change to your own home folder. It drops the sample album through the dock's
queue, as the Quick Action would, under a temporary `HOME`, so the queue, the history and
any Quick Action land there. Only the drain step reaches the network: it runs the album
tool for real, as a drop does. That step, and the refused file below, each post a real
notification.

Run it from this project's root folder with Python 3.12 or later and the project's
dependencies installed (`README.md`, "Install"). Build the sample album first, as
`album/samples/README.md` describes, into a temporary folder:

```bash
PROJECT_DIR="$PWD"  # run from the project's root folder
HOME="$(mktemp -d "${TMPDIR:-/tmp}/dock_sample.XXXXXX")"
export HOME
python "$PROJECT_DIR/album/samples/build_sample_album.py" --out "$HOME/sample_album"
python "$PROJECT_DIR/dock/dock.py" --mode status
```

`status` prints `pending: 0`, `drainer: not running` and `history: none yet`.

The next command runs the album tool for real on the sample album, asking the lyrics
providers over the network, as a drop does. It posts one notification titled
`sample_album`, and prints that folder's summary line and `ran 1 item`:

```bash
python "$PROJECT_DIR/dock/dock.py" --mode enqueue-and-drain --items "$HOME/sample_album"
python "$PROJECT_DIR/dock/dock.py" --mode status
python "$PROJECT_DIR/dock/dock.py" --mode enqueue-and-drain --action undo --items "$HOME/sample_album"
```

The summary reads `<N> got lyrics, <M> need a look`, the counts the album run's own
counts line gives (`../dock.md`, "The notification"); `status` then shows that line as
its one history row. The last command undoes the run through the queue, as the app's
Undo button does, posting a second notification: `<N> tracks restored, 0 errors`, read
from undo's own counts line, where `<N>` counts only the tracks the run changed and undo
put back, not those it found as the backup left them.

To see the lines the app's window reads without the queue or a notification, run the
album tool itself as a drop runs it, offline so nothing reaches the network:

```bash
python "$PROJECT_DIR/lyricsmith.py" album --album "$HOME/sample_album" --mode run --progress-lines --offline
```

It first prints `backup: .lyricsmith/<run id>/`, naming the run record the window's
tracks pane reads while the run goes on, then `track 1 of 6` to `track 6 of 6`, one per
finished track, before its summary. With `ffmpeg` on your `PATH`, the counts line there
reads `synced 1 · unsynced 1 · … · silent 3 · … · flagged 1`, which the dock renders
`2 got lyrics, 1 needs a look`. In the window, the three silent tracks read quietly, and
`05 The Short Bit.mp3` is marked for a look, with the gray line `flagged: lyrics on a
no-lyrics genre (Stand-up Comedy)` under it. Without `ffmpeg`, the silence check is off,
so `02 Orchard Wall.mp3` and `03 The Mill Bell.mp3` read `not found`, each with the line
`no lyrics source had this track`.

Undoing that run the same way prints `undone 3 · already undone 0 · errors 0 ·
unchanged 3`, which the dock renders `3 tracks restored, 0 errors`: the silent tracks
were never changed, so they are not counted.

```bash
python "$PROJECT_DIR/lyricsmith.py" album --album "$HOME/sample_album" --mode undo
```

Dropping an unsupported file is refused:

```bash
touch "$HOME/notes.txt"
python "$PROJECT_DIR/dock/dock.py" --mode enqueue --items "$HOME/notes.txt"
```

It prints `refused <HOME>/notes.txt: this tool takes folders or .mp3 or .flac or .m4a or .ogg or .opus files` and
`queued 0 items, refused 1`, and exits `1`.

`--mode install-quick-action` with the same temporary `HOME` writes
`$HOME/Library/Services/Lyricsmith: Find lyrics.workflow`, and `--mode uninstall-quick-action`
removes it. Finder does not offer an action from a temporary home; install under your real
home only to use it (`../dock.md`, "Install the Quick Action"). The sample installs no
Dock app: `--mode install-app` builds and signs a real one (`../dock.md`, "Install the
app").
