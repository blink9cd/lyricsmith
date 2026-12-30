# Changelog

Notable changes to lyricsmith, newest first.

## 0.9.2 - 2026-12-29

### Fixed

- `dock`: documented and probed `venv-sync` as carrying both core dependencies (`mutagen`,
  `requests`, `urllib3`, and `lyricsgenius`) and `sync/requirements-sync.txt` for Sync
  timing, Word times, and Transcribe `--vocals`; extended `survey`, `sweep`, and `triage` summary regexes for truncated output
  and unreadable counts; normalized negative POSIX signal exit codes in `ld_child`; handled
  quoted TOML headers and dotted-key refusals in `ld_config_toml` and added a
  `clear-auto-tag-refresh` action; restricted `fresh`/`only_providers` conflict checks to
  modes that forward them; parsed multi-word sweep outcomes in single-space fallback rows;
  guarded `os.execv` to POSIX; checked link/junction safety across silence reveal ancestors
  and `PATH`-discovered `tag_refresh`; guarded NUL bytes in `ld_doctor` library paths; and
  caught `OSError` when spawning streaming children.
- `sweep`: bounded `sweep_expand_align.heard_sequence` DP allocation with explicit line and
  word caps (`TOO_LARGE`); escaped `tally.model` in `sweep_repeat_tally`; preserved first
  duplicate `(path, model)` hearing records and reported duplicate counts; re-rooted
  `sweep_hear_report` paths through `LibrarySpellings`; rejected `\r` in `has-it.tsv` rows;
  avoided redundant per-track tag/sidecar reads and traversing symlinked artist folders in
  `sweep_survey`; closed the silence list handle if header writes fail; removed dead `lang`
  argument forwarding in `sweep_expand`; and fixed stale option prose in `sweep_more_modes`.
- `album` and `fetch`: stopped resetting `--refetch-untimed` cooldown on provider refusals;
  rejected unknown statuses in `checked.json`; guarded subnormal durations in `lyrics_check`;
  excluded HTTP `304` from `REDIRECT_STATUSES`; asserted exact provider sets in `test_fetch`;
  and generalized platform-specific install hints and audio-track wording.
- `sync`, `transcribe`, `lyricsmith_project`, and shared kits: switched printed paste-back
  commands to Windows-aware quoting via `ak_summary.quote_command`; rejected ultra-short
  audio before `torch.cat` in `sy_child`; enforced `>= 1e-6` lower bound on `frame_seconds`
  in `sy_request`; bounded `lyricsmith_stems.decoded_bytes` via `bounded_run.stream_bounded`;
  hardened `at_place` and `at_modes` link/junction checks and `\Z` anchors in `transcribe`;
  added `ffmpeg` to `host_binaries`; updated `README.md` Quick Action types; handled
  cross-volume `EXDEV` in `dk_app_install` and documented it in `app_install`; and hardened
  `SecretFileStore.swift`, `Runner.swift`, and `StatusModel.swift` in `dock_kit`.

## 0.9.1 - 2026-12-26

### Fixed

- `dock/src/ld_argv.py` now validates that `--whisper-model` is a bare filename with no path
  separators or parent-directory traversal (`..`).
- `dock/tests/` test modules now bootstrap `lyricsmith_project` before importing `dock_kit`
  so standalone module imports succeed, and cover the POSIX UID mismatch and non-POSIX
  branches in `ld_config_admin`, `ld_config_toml`, and `ld_doctor`.
- Removed the mismatched dock screenshot pending a fresh finished-album capture, added
  `fetch/samples/README.md`, and listed `fetch` in `lyricsmith.py` and the public manifest.

## 0.9.0 - 2026-12-26

### Added

- `sweep --mode rescan` re-asks configured providers for tracks still missing lyrics (or
  untimed-only tracks with `--rescan-kinds missing,untimed`) whose last-checked timestamp in
  `<state_root>/lyricsmith/checked.json` is older than `--since` days (default `90`). Live
  `album` runs update that per-track history automatically, skipping tracks already marked
  `silent` or `no lyrics expected` unless `--ignore-history` is passed.
- The Dock app's **Rescan missing** toolbar button runs `sweep --mode rescan` (honoring
  **Auto-refresh Music.app tags**), and Settings now exposes **Rescan cooldown (days)** and
  **Tracks to rescan** (`missing` or `missing+untimed`).

### Fixed

- The Dock dispatcher (`ld_dispatch`, `ld_global`) now forwards `SIGINT` to child processes and
  honors the 360 s graceful-stop window instead of killing children immediately under
  `auto_tag_refresh`, handles timeouts without a traceback, and still refreshes tags for
  already-saved tracks. Doctor's `tag_refresh` warning now matches `config.toml` and `PATH`
  discovery.
- `sweep --mode rescan` now skips empty or unusable albums and unreadable tracks without
  crashing, acquires the library sweep lock on live runs, treats child exit `130` as
  interrupted, counts provider outage exits (`1`) toward `--stop-after`, handles `Ctrl-C`
  during the inter-track pause, and marks unreaped timed-out children as started when absorbing
  changed lists.
- Live `album` runs now guard `checked.json` read-modify-write updates with a sibling
  `run_lock` lock file, record `"untimed"` when `--refetch-untimed` keeps existing untimed
  lyrics, skip `checked.json` updates under `--only-providers`, and avoid stamping
  `"not found"` when `--no-*` flags omit providers.
- `sync --record` now coalesces instant `SKIP_*` record writes while still flushing on
  non-skip outcomes, exit, and `Ctrl-C`, and clears `NOT_SUNG` transcripts after recording so
  long runs do not retain them in memory.

## 0.8.0 - 2026-12-23

### Added

- `sync --word-times` also writes each timed track's word times, a start and an end for every
  word, to a `.ttml` beside its `.lrc`, for players that read word timing. A track timed before
  can get one too, whether `sync`, a provider, or a person timed it, its `.lrc` left alone. The
  words of a track someone else timed follow its `.lrc`'s line times. Some tracks get none, such
  as one `sync` timed whose median line confidence is under 0.30 or whose new line starts do not
  match its `.lrc`, one someone else timed whose line times do not fit the singing, or one whose
  `.lrc` has word times already; the track's row says why. Each file names the `.lrc` it was
  made from. When `album`, `transcribe`, or `sync` changes that `.lrc`, it removes the stale
  `.ttml` and says so, or warns when it cannot. `sync` also removes one whose `.lrc` a person
  edited or deleted, with or without the option. A `.ttml` that `sync` did not write, or that
  was edited since, is never touched.
- The Dock app's **Word times** button, beside Sync timing, runs `sync --word-times` on the
  album, one timed before included, whoever timed it. It is offered on finished Find lyrics,
  Sync timing, and Word times rows. A Word times run stopped after it began timing can be
  started again from its own row.
- The Dock app's toolbar now offers four global actions without dropping a folder: **Doctor**
  (preflight checks for Python, core packages, `config.toml` secrets and permissions,
  `ffmpeg`, `whisper-cli`, pinned models, the library folder, and optional `tag_refresh`),
  **Setup models** (downloads transcribe and sync models), **Sweep library** (`sweep --mode
  run` after confirmation), and **Triage low-confidence** (scans the library for
  low-confidence timings, flagged lyrics, and errors).
- The Dock app's Settings window (`Cmd+,`) now configures the music library folder, optional
  automatic `tag_refresh` after **Find lyrics**, **Undo**, **Sync timing**, **Word times**,
  and **Sweep library**, and stores the Genius API token and MusicBrainz contact atomically
  in `~/.config/lyricsmith/config.toml` (`0600`). Dropping an artist or library folder onto
  the Dock app or Quick Action now splits it into per-album jobs.
- `sync --changed-list <file>` (with `--embed`) appends every embedded track's path to the
  given file, matching `album` and `transcribe`.

### Fixed

- `sync` no longer writes over a `.lrc` that was added, changed, or removed after the run planned
  its track: the file is left as it is, the row reads `skip: .lrc changed during the run`, and
  the next run plans the track afresh.
- A track listed `not sung` whose timed `.lrc` was then given another text is tried again, as an
  untimed one always was. A run used to drop what it had heard of the track first, and then
  skipped it from then on, though its dry run said otherwise.
- `sync` stopped by Ctrl-C no longer counts the track in hand as timed when another program wrote
  its `.lrc` meanwhile, and keeps its `--by-hand-list` row and its `--heard-dir` record.
- A text whose stamps repeat its lines past the lyrics cap, each line and its line break counted
  once for each of its stamps, is refused as one over the cap is, in every tool. A small file
  could stand for gigabytes. A `.lrc` is its track's error (`ERROR sidecar` in `album`, `ERROR
  text` in `sync`), a provider's answer gives way to the next provider's, a paste is not
  written, and a FLAC, M4A, OGG, or OPUS tag is treated as an oversized frame.
  `strip` and `undo` still work on such a track, and `undo` now restores such a tag word for word.
- The Dock app's **Sync timing** action now passes `--extensions mp3,flac,m4a,ogg,opus` so
  non-MP3 tracks in dropped album folders are no longer skipped.

## 0.7.0 - 2026-12-17

### Added

- `transcribe --vocals` separates each track's vocals with htdemucs in a bounded,
  network-refusing child process (`transcribe/src/at_vocals_child.py`) before running
  `whisper-cli` with the shipped settings so timestamps stay the track's. Shared decode
  and separation helpers (`lyricsmith_project/src/lyricsmith_stems.py`) and the shared
  `album --offline` embedding step (`lyricsmith_project/src/lyricsmith_embed.py`) are reused
  by both `sync` and `transcribe`; full-mix `transcribe` stays free of PyTorch. Added
  `--tracks-from` (UTF-8, LF-terminated list of one absolute track path per line, no
  symlinks), `--min-words` (default `10` under `--vocals`; shorter transcripts write
  nothing and are counted as `under the floor`), `--embed`, and `--changed-list`
  (requires `--embed`). Missing PyTorch/demucs packages or pinned htdemucs models fail
  at setup (exit `2`) naming `sync`'s interpreter and `sync/requirements-sync.txt`.

- FLAC, M4A, OGG, and OPUS support across `album`, `sweep`, `dock`, and `sync --embed`
  alongside MP3. FLAC, OGG, and OPUS store synced LRC text in `LYRICS` and plain text in
  `UNSYNCEDLYRICS` (Vorbis comments); M4A stores synced or plain text in the `\xa9lyr` MP4
  atom. Neither carries an `id3_version` or native `SYLT` frame (`id3_version` is `null` in
  manifests; `id3_version` on a non-MP3 track is refused). Stem collisions (for example
  `01 Song.mp3` and `01 Song.flac` in the same folder) continue to fail the second track at
  backup so sidecars and exports never overwrite each other. `album`'s ffmpeg silence
  demuxer allowlist now includes `flac`, `mov`, and `ogg`; `dock` accepts `.flac`, `.m4a`,
  `.ogg`, and `.opus` drops and Quick Actions (with `org.xiph.ogg` and `org.xiph.opus` UTIs
  added to `dock_kit`).
- `sweep --mode expand` fixes a machine-timed track sung more often than its text writes
  it. For each track of `--tracks-from` (the repeat survey's list) it reads the track's
  hearing as the survey does, copies into its text each line of four words or more the
  transcript sings again (a similarity of `--match`, `0.75` unless given), in the order
  heard, and stages the expanded text in `--out`. `--preview` stops there; otherwise
  `sync` times a staged copy of the track and `album --mode expand` writes the result.
  The transcript is aligned to the text as a whole, scoring each reading (a gain per
  word a match hears, a cost per line left unheard and per repeat started), so a chorus
  heard again past a verse whisper missed is the text's own later chorus, one heard
  again before that verse is a repeat, and a longer near twin further on never takes a
  line sung again. A line is copied only as often as it is sung beyond the times the
  text writes it, so a line heard out of order but sung once, as two lines swapped, or a
  chorus sung as often as written, gains no copy, and a cold-open chorus is copied right
  after the text's first chorus. A looped short phrase copies nothing; a transcript
  holding one line back to back four or more times, counted on the line's words so a
  line the text writes twice, or a letter apart, loops too, leaves its track unchanged
  (`transcript loops`), while two lines sung in turn do not; the lines between two
  copies come along only when none of them could be matched; a blank line or a header is
  never copied; and a track whose text changed since it was heard is passed over. The
  summary counts the tracks left unchanged and passed over by reason. `samples/expand/`
  holds a hand run of the matcher.
- `album --mode expand --track <file> --lrc-from <staged .lrc>` writes a staged,
  re-timed expansion into one track, under the album's lock and backup: both lyrics
  frames and the `.lrc`, its `[by:machine timed]` label kept. It refuses a staged file
  that is not machine timed or holds more than copies of the track's own lines (exit
  `4`), and `--mode undo` puts the old frames and `.lrc` back.
- `sync --record` keeps a per-track record of a run that times tracks, at
  `.lyricsmith/sync/<run id>/record.json` in the `--path` folder, naming it first on
  stdout as `record: .lyricsmith/sync/<run id>/`: each planned track with its outcome and
  the lines under its row, rewritten as each track ends. Without the option a run keeps
  none. The Dock app's Sync timing runs with it, and its pane now lists those tracks as
  the run fills them and once it ends, in place of the earlier Find lyrics run's list it
  used to show. Album's undo never takes a sync record for a run and prune leaves it;
  album's accept removes it with the rest of the album's `.lyricsmith` folder.
- `sync --progress-lines` makes a run also print `track <n> of <total>` to stdout after
  each finished track's rows, flushed at once, as album's option of the same name does.
  The Dock app's Sync timing now runs with it, so its strip draws a bar.
- The Dock app's window follows a run's record while it goes on, filling in each
  track's row as it finishes, under the album's cover and a progress bar. The cover is
  the first of `cover` or `folder` as `.jpg`, `.jpeg`, or `.png`, or `front.jpg` or
  `front.png`, in the folder, else the first track's embedded picture, else the app's
  icon. A track a Stop interrupted reads `stopped`,
  quietly, rather than `error`. A track marked for a look has a gray line under it for
  each reason: `flagged: <rule> (<detail>)` for each check flag, `failed at <stage>:
  <message>` for an error, and `no lyrics source had this track` for one not found.
- The dock's `install-app` mode installs **Lyricsmith**, a Dock app. A folder dropped
  on its icon or its window is queued and run as the Quick Action runs it, now with
  `--progress-lines`, and the window shows the queue, the running folder's
  `track <n> of <total>`, the history, and each finished run's tracks with their
  outcome, source, and kind. A folder's newest run offers **Undo**, after asking, and
  **Sync timing**, when the run wrote untimed lyrics, which runs
  `sync --mode run --embed` in the interpreter named by `--python sync=<path>` at
  install. A Stop sends Ctrl-C's signal and gives the run six minutes to finish the
  save in hand. The dock's shared libraries now include `signed_app` and the libraries
  it imports, which the app's install and removal need.
- `album --progress-lines` makes a run also print `track <n> of <total>` to stdout as
  each track's record is written, flushed at once, before the summary, so a program
  reading stdout through a pipe can show the run's progress. The line names no track,
  a track whose record cannot be written prints none, and a dry run prints none. Every
  mode but `run` refuses the option with exit `2`. Without it stdout is unchanged.
  Before any track, once the backup has written the run's record, it first prints
  `backup: .lyricsmith/<run id>/`, flushed, naming the record so a reader can follow
  each track's outcome while the run goes on; a run refused before its backup prints
  none.
- `sweep --mode repeat-survey` lists the machine-timed tracks sung more often than
  their text writes them: each the hearing log holds a `sung` hearing of by `--model`
  whose transcript has at least `--multiple` (default `1.6`) times the words of the
  track's text now. Any other considered record is passed over and counted by its
  reason: path not lexically normal, outside the library, reached through a link, path
  a list cannot hold, track missing, text unreadable, no machine-timed text now, text
  changed since heard, or a text of no words. A record logged through a link to
  `--library` (as `sync` logs a hearing over a linked library) is taken, and listed by
  its path below the resolved library. The list goes to `--out` in the
  `--changed-list` format, written atomically; the summary prints only counts and a
  histogram of the ratios.
- `dock/dock.py` installs a Finder Quick Action, **Lyricsmith: Find lyrics**, that queues each
  selected album folder and runs `album --mode run` on it in turn, then posts one
  notification per folder: `<N> got lyrics, <M> need a look`, or `1 needs a look` for
  one. It never runs `sync`. It is listed under right-click > Quick Actions once checked
  there in Customize..., which install says how to do. A failed folder's notification
  gives the album tool's own reason, with the folder named but not its path, and no
  Automator alert is shown. A run stopped from Finder's menu-bar gear is recorded as
  stopped and is not run again until the folder is dropped again.

### Changed

- `dock --mode install-app` no longer requires `--python sync=<path>`: omit it to install
  `Lyricsmith.app` for `album` runs without setting up sync's PyTorch stack (running
  **Sync timing** without it reports a missing interpreter cleanly).
- `dock` now ships a pre-rendered `dock/icon/AppIcon.icns` beside its SVG drawings;
  `install-app` reuses it automatically (via `signed_app`) so Inkscape is only needed when regenerating the
  icon from edited SVGs.
- The Dock app's running and waiting folders sit under a **Now** heading, drawn as the
  **Done** list's rows, with a bar under the running folder's `track <n> of <total>`; the
  waiting line names the first folder, `1 waiting: <name>` or
  `3 waiting: <name> and 2 more`. A folder dropped while another runs no longer moves
  the window off the run in progress, and its pane reads
  `Starts after the run in progress.` Sync timing's pane names its action
  (`Sync timing: track 2 of 6`) and shows the tracks of the run it times, under
  `Timing the tracks of the run below.`, where it read
  `No track list has been recorded for this run.`

- `album --mode undo` counts only the tracks it put back. A track already as its backup
  found it, one the run found nothing for or never reached, is left unwritten and its row
  reads `unchanged` instead of `undone`; it is still marked undone in the run's manifest.
  The counts line adds `unchanged <n>` at its end, after `errors`, so a reader of its
  first three counts reads them as before:
  `undone 2 · already undone 0 · errors 0 · unchanged 9`. A newer run sharing only
  unchanged tracks is no longer warned of, since this undo overwrote nothing of it, and
  an undo that put nothing back reads no newer run at all.

- `album --mode fix-text` no longer removes a text that a provider's answer agrees
  with. When the transcript sings no candidate but a provider's answer has a word
  similarity of 0.90 or more to the stored text, the removal is withheld and the row
  reads `kept existing: removal withheld, another source agrees (<source>, similarity
  <n>)`. An answer identical to the stored text counts too; another track's text
  never does. Agreement is asked after the failed-provider guards and before
  `--hold-for-genius` and the spoken-album guard, so an agreed track is never put on
  the hold list. The `removal withheld:` line in `album`'s summary and `sweep`'s report
  counts it as `another source agrees <n>`, and `sweep`'s ledger records it as
  `agreed`, read as `0` from an older line.

- `album`'s Genius step runs on lyricsgenius 3.19.0, whose song search asks Genius's
  keyed API (`api.genius.com/search`) first and the unkeyed site's searches only when it
  finds no match. So the Genius key now goes, as a bearer header, on each lookup's
  first request, as it already did on a song lookup; the unkeyed searches and the lyrics
  page still carry none. A refused or revoked key (`401`) is now the Genius step's error
  on every track, where it once read as nothing found for a song Genius lacks. A
  challenge on any search is still retried on the step's schedule and then recorded as
  an error, never as nothing found; a refusal on the first search now names the keyed
  API as its host.

### Fixed

- The Dock app's Sync timing row now gives its count, `<N> tracks timed`, where it read
  `finished (exit 0)` whenever the run timed no track: sync's count line names only the
  outcomes a run saw, or reads `nothing to time`, and the manifest read only a line that
  began with `timed`. It now finds `timed <N>` anywhere in the count line and reads a
  count line without one as `0 tracks timed`, through the dock kit's new summary
  `defaults`. A run that printed no count line still reads `finished (exit 0)`.

## 0.6.0 - 2026-12-07

### Security

- Zlib-compressed ID3 frames (v2.3, or v2.4 with the compression flag) inflate within a
  cap of 32 MiB and 64 KiB, applied both per frame and cumulatively across a single tag
  load, when `album`, `sweep`, or `sync` reads a tag. mutagen inflated compressed frames
  whole with no limit, so a tag of a few kilobytes could declare one or many frames of
  hundreds of MiB. Each frame is now counted a chunk at a time against the remaining tag
  budget first, and any frame or tag total past the cap fails the read as a malformed tag
  does: that track is unreadable, an error of its own that writes nothing, while the other
  tracks go on. Frames within the cap, and streams that are not zlib, read as before.
- Every native-tool call now runs under a process-tree memory bound in addition to its
  timeout: `album`'s `ffmpeg` silence measurement (1 GiB), `sync`'s `ffmpeg` decode
  (1 GiB), `transcribe` and `sync`'s `whisper-cli` calls (8 GiB), and `sync`'s child
  process (scaled by track length and model). Past either bound, the whole process tree is
  killed and the track fails cleanly. On Windows, where the bundled `bounded_run` library
  cannot yet enforce a memory bound, calls remain bounded in time only.
- `album`'s `ffmpeg` silence measurement now restricts input to the `file` protocol, a
  `file:` path prefix, and an audio demuxer whitelist (`mp3,wav`), so a disguised track
  holding an ffconcat or HLS playlist cannot open other files.

### Added

- The bundled `bounded_run` library adds whole-tree memory enforcement (`memory_limit=`,
  failing closed when the process tree cannot be watched), `stream_bounded` for streaming
  subprocesses under tree kill and memory bounds, and validation rejecting non-finite or
  non-positive timeouts before spawning.

### Changed

- `album --mode fix-text` and `--mode paste` word the reason they skip a track holding
  timed lyrics, or no text, as `it does not hold untimed lyrics alone`, where it was
  `its lyrics are not untimed only`. Nothing else about the skip changes.
- `sweep.md` states its two link rules once, under "The two link rules": an album
  reached through a link, and a name that is itself a link or junction. The sections
  that restated them point there.
- `transcribe/samples/README.md` clarifies the working folder (`transcribe/`), uses
  `python` from the active venv, separates the two `diff` commands, and documents expected
  `[re:]` version and timestamp differences in `jfk.lrc`.
- Sample docs template `mktemp` paths portably across platforms, and cross-platform test
  and path handling fixes keep the suites passing on Linux and Windows as well as macOS.

## 0.5.1 - 2026-11-17

### Added

- The bundled `run_lock` library's `acquire` and `is_held` take `private=True`, for a lock
  guarding private state. A symlink at the lock path raises `OSError` rather than being
  followed, and a lock file that is not a regular file, belongs to another user, or has
  more than one link raises `OSError` (`EPERM`). `acquire` creates the lock file `0600`
  and each missing parent folder `0700`, and refuses anything planted at a missing parent
  in the meantime unless it is a real folder of this user's with no group or other
  permissions; a parent that existed before the call is left as it is. Any `mode=` beside
  it raises `ValueError`, and on Windows, which has no `O_NOFOLLOW`, it raises `OSError`
  (`ENOSYS`) before anything is created. Without it, nothing changes, and the lyricsmith
  tools' own locks are unchanged.

### Changed

- `bounded_run.md` records that the Windows job-object path, its three live tests
  included, now passes on a Windows runner at 100% branch coverage, where it said before
  that the path had not yet run on Windows.
- Tests and comments only, with no behavior change: the `album` and `sweep` tests and the
  bundled libraries' tests write the invisible format-control characters they check as
  escapes, the property tests load a Hypothesis profile renamed `deterministic`, unused
  `noqa` comments are removed, and comments and docstrings gain serial commas.

## 0.5.0 - 2026-11-10

### Added

- `album --mode paste --track <mp3> --heard-dir <dir> --text-from <file>` writes one
  text a person copied from the track's Genius page in a browser, in place of the wrong
  text `sync` found not sung, only when the track's transcript sings it, by the fix's own
  rule. The text is cleaned as Genius's is (its header and `Embed` trailer, and the `You
  might also like` line a browser copy picks up), judged against the track's length,
  and written by one run, backed up and undoable, recorded as Genius's with the origin
  `pasted by hand`, its frame under `--lang` as a fix writes one. It asks no provider. A
  paste not sung writes nothing and exits `6`, saying the share heard, a code no other
  end shares; a track the fix's guards refuse, or whose tags or sidecars cannot be read,
  exits `4`; and every open of the track under the lock must be the file its record was
  matched to.
- `sweep --mode paste --from <has-it.tsv> --heard-dir <dir>` walks the Genius check's
  `has-it.tsv` at a terminal on macOS: it opens each page in the browser, and on Enter
  pastes the clipboard through `album --mode paste`, asking again only when the paste is
  not sung (`album`'s exit `6`), any other failed child being that row's; `s` skips and
  `q` stops. It takes `--lang`, passed to each paste. `pbpaste` and `open` are found on
  `PATH` once and run by the absolute path found; neither, nor any child, is handed the
  Genius key; and `pbpaste` runs under a UTF-8 `LC_ALL` as well as `LANG`. A row
  already pasted, with no record, outside the library or not on a Genius URL is passed
  over, so a rerun resumes, and every child's `--changed-list` is merged into the walk's
  own. A track reached through a link, its artist, album or disc folder or the track
  itself, is passed over before its page opens, as is a row whose path cannot be looked
  at, never a traceback; a list holding a NUL is refused whole; and a `pbpaste` cut
  short, by its bound or a Ctrl-C, is killed and waited for.
- `sweep --mode genius-check --tracks-from <list> --out <dir>` splits a track list, such
  as a fix's `--hold-for-genius` list, by what Genius has, asking only Genius's keyed API:
  one search a track, with the key, paced, retried, and held back by Genius's breaker as
  `album`'s Genius step is, and never Genius's site or a lyrics page, which Cloudflare
  challenges for a script. It writes `has-it.tsv` (a matching song with complete lyrics),
  `not-on-genius.txt` (a track list, only when the search clearly found nothing close:
  every hit read, a page short of full, the track asked by its tags) and `unsure.tsv`
  (any doubt), and never writes a track. It exits `1` when a search was refused or a
  track not asked by the breaker, and refuses an `--out` inside the library. It reads
  only the library's tracks: a listed path that resolves outside `--library` is listed
  unsure as `outside the library`, never read or asked, and counted. A track whose tags
  raise anything at all is that track's `track unreadable`, and the three files are
  written before any early end, a Ctrl-C from just after the last search held until all
  three are. A track whose path a TSV row cannot hold (a tab, a line break, a lone
  surrogate) is listed unsure, saying so, rather than written to `has-it.tsv` changed,
  where the walk could not find it.

### Changed

- The license is now two files. `LICENSE` holds the GNU AGPL v3 text exactly as the Free
  Software Foundation publishes it, so GitHub and other tools recognize it. `NOTICE`
  holds the copyright line and the "or any later version" grant. The terms are
  unchanged: AGPL-3.0-or-later.

### Fixed

- `album --mode fix-text` refuses a track swapped for another file after its turn's
  identity check, at the open that would write it: every open of the MP3 from that check
  on is told by the opened file itself, where only the name was checked before, so a
  text judged against one file's hearing can no longer be written into another.
- A provider call stopped by an error outside Python's `Exception` (a
  `KeyboardInterrupt` or a `SystemExit` raised by the call's own code) is raised as
  itself, where it was lost as an `IndexError`. `album`, its fix modes, and `--mode
  compare` recorded that as the step's error and went on to the next provider, and
  `sweep --mode genius-check` as the track's `refused: IndexError`, going on to the next
  track. A `KeyboardInterrupt` now stops each as Ctrl-C does (in `genius-check`, the
  track in hand and every one after it `not asked: interrupted`), and a `SystemExit`
  ends the process with its own code. No breaker is told of either.
- A Ctrl-C taken while the provider watchdog starts a call's thread is raised as itself,
  even when Python's threading code wraps it in a lock error of its own (`RuntimeError:
  release unlocked lock`). Before, it was read as the provider's error: in `album` and
  its fix modes the step's, and in `sweep --mode genius-check` a refused search, told to
  Genius's breaker, the check going on to the next track.
- `album --mode fix-text` refuses a track whose name, by its turn under the lock, names
  another file than the one its transcript record was matched to, as `--mode paste`
  does: it is the track's error, `it is no longer the file its transcript was heard
  from`, with nothing changed and no provider asked. Before, a file swapped in between the
  plan and the write, its sidecar unchanged, took a text judged against another file's
  hearing.

## 0.4.0 - 2026-11-09

### Added

- `album --mode fix-text --hold-for-genius <file>` and `sweep --mode fix-text
  --hold-for-genius <file>` never ask Genius, which now challenges every script, and keep
  instead of removing a wrong text that every provider asked answered without singing:
  the track ends `kept existing`, its removal withheld as `held for Genius`, and its path
  is listed in `<file>` in the `--changed-list` format for a later pass. A provider that
  failed still keeps the track as an error, and a later provider's sung answer still
  replaces the text. The sweep keeps the union of its albums' lists, a resumed sweep
  adding to it, and an album whose open tracks were all held is done, so it never feeds
  the stop rule. Refused beside `--no-genius`, with any other mode, and when it names
  the same file as `--changed-list`, since each list is written whole. The
  `removal withheld:` line now names each reason it counts.
- `sync --mode hear` separates, transcribes, and judges each selected track without
  timing it: it aligns nothing and writes no `.lrc`, frame, or sidecar. `--kinds` picks
  provider-timed texts by default, and machine-timed or untimed ones when asked;
  `--tracks-from` takes a list in the `--changed-list` format. Every verdict goes to
  `--hearing-log <dir>`, one private JSON record a track and model with its transcript,
  and a rerun skips a track already heard with the same text and model. A text not sung
  also gets its `--heard-dir` record and by-hand row, as a timing run writes them. A
  track `sweep --mode draw` listed is found when `--path` reaches the library through a
  link.
- `transcribe --mode fetch-models --whisper-model ggml-large-v3.bin` fetches the full
  `large-v3` model, pinned by hash beside the turbo, for a comparison hearing with
  `sync --mode hear --whisper-model`. The default fetch is unchanged.
- `sweep --mode draw` draws a seeded, stratified sample of a library's provider-timed
  tracks, read from its sidecars, run manifests, and ledger: every track on an album
  where a wrong text was found, and up to 250 from each recorded provenance, writing a
  track list and `strata.tsv`. `--withheld` lists instead the tracks whose removal was
  withheld.
- `sweep --mode hear-report` reports a hearing log over a drawn sample: each group's
  `not sung` rate, a library-wide estimate weighted by each group's size, a shift test of
  each `not sung` transcript against its album's other texts with the misses tallied by
  genre, and, with `--compare-model`, how many tracks rise past the sung share under a
  second model. It prints approximate figures and writes nothing. A strata row may sit in
  a disc folder of its album, as a multi-disc album's `Disc 1/` holds its tracks. A link
  or junction at the track or at a folder between it and its album is refused, and so is
  a row whose path or album is not lexically normal, which a `..` past a link could
  otherwise read through.
- `bounded_run`'s `run_bounded` takes `inherit_stderr=True`, which gives the child the
  caller's own stderr instead of a pipe, so a long run's progress lines appear as they
  are written rather than when it ends. The result's `stderr` is then `""`.

### Changed

- `sweep`'s survey also names a synced track whose timed `.lrc` no machine labeled, as
  `unembedded: <album>/<track> (unlabeled)`, and a run visits its album to embed the
  file, but only while the track's frames hold no timed lyrics. Frames holding timed
  lyrics are left to serve, even where `album` would replace them with the file.
- `album --mode fix-text` also fixes provider-timed texts a hearing found not sung. Their
  candidates are the album's other texts, timed ones by their words alone, then the whole
  chain, its synced steps first. A sibling's timing is never copied: a sibling or an
  untimed answer is written untimed for `sync` to time, while a synced answer keeps its
  stamps. A machine-timed `.lrc` is skipped. `sweep --mode fix-text` visits an all-synced
  album when a track of it holds both a record and a provider's timed text.
- `sync`: a `--heard-dir` record is spent when its track is gone, when `sync` itself timed
  it, or when a provider's timed text differs from the one heard; before, any timed track
  spent it, which would have erased a provider-timed text's record before its fix.

### Fixed

- `sweep` runs on Windows: `--mode run` and `--mode fix-text` no longer refuse a host that
  is not POSIX. Past its bound an `album` child is terminated there, since Windows cannot
  send it Ctrl-C, and the stop is recorded as on POSIX, exit 130 and timed out.
  The ledger's lock is `run_lock`'s, `msvcrt.locking` on Windows, still `0o600` in a
  `0o700` folder. `--mode accept` runs on Windows too, through `album`'s own delete, and
  resuming a run refuses a link at the silent list's name there as on POSIX.
- `album`'s `--mode prune` and `--mode accept` run on Windows. Where `shutil.rmtree` does
  not resist links (every Windows Python), the delete is `album`'s own walk, which never
  enters a symbolic link, junction, or other reparse point and stops when a folder is
  swapped while it walks. A junction is refused wherever a link is: a run folder, the
  `.lyricsmith` folder itself, and an album walk, whose notice now names it. On Windows,
  where an open lock blocks the folder's rename, accept moves the run folder's entries
  one at a time under the lock and removes the emptied folder last, saying when it keeps
  it.
- `album`: a read or write that must not follow a link refuses one on Windows too, where
  `O_NOFOLLOW` does not exist: the name is looked at first, then the opened file is
  checked to be the one looked at. A link target Windows reads back as `\\?\C:\...` is recorded
  as it was made.
- `sync` and `transcribe`: a track's path below the folder walked is printed with `/` on
  every host, as `album`'s manifests name tracks; on Windows a report row read `One\01`.
  A path outside it still prints in the host's form.
- `album`: a Bandcamp page that redirects to an `https` address off Bandcamp, as the
  pages of an artist serving them from its own domain do, is now nothing found (`page
  elsewhere`), not a refusal recorded as `unrecognized`. The step never follows the
  redirect, and the domain was seen to redirect straight back, so the page holds nothing
  it could use. `fix-text` no longer keeps such a track an error on every pass. It is
  passed over among same-titled `/music` entries as a gone page is. A redirect naming no
  target, a third one, and one to a plain `http` address, another port, or a login stay
  Bandcamp's error, as before.
- Two of `bounded_run`'s tests failed on Windows and now run only where their subject
  does. The check that an unkillable `ps` is abandoned runs on POSIX alone, as its only
  caller does, and the late-tracking live test waits for a grandchild process on POSIX
  alone, since on Windows the child is still suspended at that point.

## 0.3.0 - 2026-11-02

### Added

- `album --mode fix-text --heard-dir <dir>` fixes the untimed texts `sync` found are not
  sung, such as another song's words stored on a track. For each track with a record in
  the folder `sync --heard-dir` kept, it tries the album's other untimed texts first, with
  no request, then each provider's untimed step in the chain's order, and writes the first
  text the kept transcript sings, backed up as a run's writes are and undone the same way.
  A text taken from another track names that track in the row and the manifest. When
  nothing is sung, the wrong text is removed, backed up, as `wrong text removed`, but only
  when every provider the run meant to ask answered; a failure, a timeout, an open
  breaker, or a cool-down keeps the text and makes the track an error. On an album that
  looks spoken, where a transcript of speech matches no text, a removal is withheld
  instead: any track tagged `Comedy`, `Spoken Word`, `Stand-up Comedy`, or `Stand-Up` (in
  any case, an ID3v1 numeric genre read by name), or more than half its tracks holding a
  kept `not sung` transcript, keeps its text and reads `kept existing: removal withheld,
  spoken word (<why>)`, counted on a `removal withheld:` line, never an error. A text the
  transcript sings is still written there. `--dry-run` prints each track's plan and asks
  nothing. The fix only reads the folder and keeps every record.
- `sweep --mode fix-text --heard-dir <dir>` runs that fix over a library: it visits only
  the albums holding a record in the folder, with the run's ledger, pace, resume, Ctrl-C
  handling, and changed list, and keeps its own done albums. A fix is never owed; one that
  kept a wrong text ends as track errors and is retried whole.
- `sync --heard-dir <dir>`, beside `--by-hand-list`, keeps what `whisper-cli` heard of each
  track it finds not sung: one private JSON file a track (`0o600` in a `0o700` folder),
  written in the same Ctrl-C hold as its `not sung` row. A listed track whose text has
  changed is judged against that transcript without hearing it again; still not sung, its
  row and record are written again, otherwise it is timed without running `whisper-cli`.
  A timed track's record is removed, and a run's start removes the records of tracks under
  `--path` that are gone or timed. A transcript over 64 KB is never stored.
- `album`: a refusal from Genius records which of its two hosts refused, `api.genius.com`
  (the keyed API) or `genius.com` (the unkeyed site), as the manifest entry's `host`, and
  the summary's `refusals:` line names it. An entry written before the field reads as no
  host.
- `help_formatter`: `UnsetHidingFormatter`, the counterpart of `RawNoneHidingFormatter`
  for a help whose epilog argparse may rewrap, hides a `None` or empty-list default.
- `sync`: each track's text is checked against its vocals before it is timed, so another
  song's lyrics are no longer timed with confidence. Once the vocals are separated, and
  before wav2vec2 loads, the vocal stem is transcribed by `whisper-cli` with the
  transcribe tool's fixed call, in English, and the share of the transcript's distinct
  word pairs found among the text's is the verdict. A share under 0.25, with 20 or more
  pairs heard, is `not sung: left untimed`: no `.lrc`, a planned outcome that exits `0`.
  Under 20 pairs the check cannot judge, and the track is timed as before with a note.
  Measured on about 190 test-library tracks: wrong texts scored at most 0.16, right ones at
  least 0.34. `--by-hand-list` gains two reasons: `not sung` (the share; a rerun plans
  it as `skip: listed as not sung`) and `little heard` (the pair count; information
  only). A run now needs `whisper-cli` on `PATH` and the transcribe tool's two models,
  which the setup check names with `lyricsmith transcribe --mode fetch-models`;
  `--whisper-model-dir` reads them from elsewhere. It adds a median 7.8 s a track,
  against separation's 59 s; a `whisper-cli` that fails is the track's `ERROR align`,
  never a pass.
- `sync`: `--by-hand-list <file>` keeps a list of each track left for a person, so a
  library timed in resumable legs never times a low-confidence track twice. As each track
  ends, a low-confidence track adds a `low confidence` row (its median line confidence)
  and a track written with a flagged first line a `first line` row (the stamp to check),
  each a line of three tab-separated fields: the absolute path, the reason, and the
  detail. The file is replaced atomically with Ctrl-C held, `0o600` in `0o700` folders,
  and never written through a link, so an interrupted leg keeps every row it reached. The
  next run reads it before timing anything, and a listed low-confidence track plans as
  `skip: listed for timing by hand`, `--overwrite` or not; removing the row times it
  again. A list that cannot be read or breaks the format exits `2`, naming the line; a
  row that cannot be written is said beneath the track's row and exits `1`.

### Changed

- `--help` of every tool no longer prints `(default: False)` beside an on/off option, as
  it already printed no default for an option left unset. Such an option left off now
  parses as None rather than False; every value a run keeps is still False.
- The README's install steps now make a virtual environment first, since Homebrew and
  Debian Python refuse a system-wide `pip install`. They give the download sizes of
  `transcribe`'s models (about 1.6 GB) and `sync`'s (about 460 MB), say that `sync`'s
  install pulls in PyTorch and that `sync` needs `transcribe`'s `whisper-cli` and models,
  and say how to get a Genius key.
- `sync/sync.md` and `sync/requirements-sync.txt` no longer say the sync stack is kept out
  of the `pyproject.toml` extras, which hold a `sync` extra naming sync's direct imports;
  they say instead why the whole stack is pinned apart.
- The docs, comments, and help text read more plainly: dashes used as punctuation,
  scattered bold and capitals for emphasis, and pointers to files that do not ship are
  rewritten.
- `pyproject.toml` keeps only the settings a shipped tool or test reads.

### Fixed

- `bounded_run`: the `ps` snapshot a tree kill reads on macOS and Linux could stall for
  minutes under heavy load, and the kill waited for it to be reaped. An overdue `ps` is now
  killed, given one second to be reaped, and then abandoned, so the kill goes on.
- `album`: a Bandcamp page that MusicBrainz links but that answers `404` or `410` is
  now nothing found (`page gone`), not a refusal recorded as `unrecognized`: such links
  outlive the pages they name, so an album whose page is gone is no longer counted as
  refused by Bandcamp or by a run's stop. A gone page among same-titled `/music` entries
  is passed over for the next. A `403`, a `5xx`, and every other error status stay
  Bandcamp's error, as before.
- `sweep`: a track holding a machine-labeled timed `.lrc` (`sync`'s `[by:machine timed]`,
  or a transcript) whose frames have not taken it, holding no timed lyrics or its lines at
  other times, now makes its album one to visit, so `sweep --mode run --offline` embeds
  what `sync` timed. The survey read the sidecar alone and counted such a track as
  synced, so an album whose owed tracks had all just been timed was never visited. The
  survey names each one, `unembedded: <album>/<track> (machine timed)`; the fix pass does
  not visit for it, since a fix embeds nothing, and an album the ledger holds as done
  is passed over for it without `--restart`, as for any other track it owes.
- `album`: LRCLIB's search by title and artist answers a server error,
  `ServerOverloaded`, for a song LRCLIB does not hold, so nearly every such track recorded
  LRCLIB as overloaded. A field search still failing with a server error once retried is
  now followed by one search by `q` (the artist, then the title), unretried, only while
  the call's deadline has room and with its timeout cut to fit what is left, whose hits
  go through the same matcher; its empty list is a real "no match". If it fails too, the
  refusal is recorded exactly as before, as overloaded, so the breaker and the sweep's
  refusal tally still count it. A server error is never read as "not found".
- `album`: under `--refetch-untimed` or `--refetch-implausible`, a lyrics frame over the
  65,536-character cap is judged implausible junk, as a `.txt` too large to read already
  was, instead of ending the track as `ERROR sidecar: a USLT frame is too large`. The
  track is asked again as though it held nothing; a plausible answer replaces every old
  frame, and the check's `unlike backup` row is a `SKIP` naming the backed-up frame. With
  no answer every lyrics frame is removed, its sidecars judged apart, so an oversized
  `.txt` beside it goes too; undo restores both. Without either option the track is its
  error, as before. It is marked `refetch_implausible` under either option. `sweep`'s
  survey under either option names such a track implausible, with that reason, rather
  than unreadable.
- `album`: the backup refuses a lyrics frame whose export or exact copy would pass the
  manifest's 16 MiB cap, as that track's `backup` error, so the track is never written.
  Undo reads each copy under that cap, so the backup once held a frame undo could not
  restore, and a strip or a refetch could remove it for good.
- `album`: enhanced LRC's inline word stamps (`<00:01.50>`) are no longer embedded as
  text. A timed line read from a `.lrc` or a provider's answer kept everything after its
  line stamps, so the stamps reached every `SYLT` entry and the `USLT`. Each is now
  removed, keeping the line's timing and collapsing its spacing; a line stamp behind one
  still times the line, and a partly timed answer's untimed lines lose theirs too. A
  `.lrc` holding them is left as it is on disk, a line with none reads exactly as before,
  and untimed text stays verbatim. The check reads the same pattern, so a malformed stamp
  (seconds past 59) now counts as words there too, and a `SYLT` entry holding one takes
  the backup's exact copy.
- `sync`: machine-timed tracks keep the blank lines between verses. The `.lrc` held only
  the sung lines, and the album tool embeds the untimed lyrics from the `.lrc`, so every
  stanza break was lost. Each blank line between two lines of the text is now written as an
  empty line stamped with the next line's start, just before it; leading and trailing blank
  lines are still dropped, no sung line's stamp moves, a re-time keeps them, and the row does
  not count them as lines with nothing to align.
- `sync`: lines are no longer spread across a long instrumental break. The child reads each
  model frame's level of the vocal stem against the rest of the band, and a stretch of 12 s
  or longer where the vocals sit more than 12 dB under the band (smoothed over 1 s, 1.5 s
  trimmed from each edge) that starts after the second line is closed to every letter, and
  the text aligned again. On a reference track with a 48 s break, the lines more than 3 s
  off fell from between 6 and 9, across five separation seeds, to 3. Of 60 held-out
  tracks, 9 improved and 5 got worse; the rest were unchanged, and each worse one already
  held a line 20 s or more off. A track with no such stretch is timed exactly as before.

## 0.2.0 - 2026-10-27

### Added

- `sweep`: an owed album whose last visit was challenged by a provider it still owes (a
  lookup sent and refused as `blocked`, such as Genius's `403` from a challenge page) is
  visited after every other album to visit, in the run and in the survey's list alike,
  and the run names each such album on stderr before the first visit
  (`<album>: visited last, its last visit challenged by Genius`). The challenge is still
  sent once a sweep and still stops the provider, but only after every other album has
  asked it. A lookup an open breaker kept unsent, counted as `breaker open`, is no
  challenge. Each ledger entry records the providers that challenged it in
  `challenged_providers`; a line without it reads as none. `--restart` visits in the
  walk's order.
- `sweep`: a run passes over an owed album whose whole debt waits: every provider it
  owes, less those its `--no-*` options turn off, still cooling down or behind an open
  breaker, read afresh before each owed album through the album tool's own readers. Such
  an album is not run, writes no ledger line, takes no `--limit` place and no pause, and
  leaves the stop rule's count as it was; stderr says `<album>: passed over, waits on:
  Tekstowo (cool-down)`, the report lists it under `owed, waiting on a cool-down or
  breaker: <count>`, and the sweep exits at least 1, since it is still owed. An album
  only partly held is visited as before. `--mode survey` lists such albums apart from
  those a run would visit. A state file the reader ignores is no hold.
- `sweep`: `--mode silence` also writes the whole list as an HTML page beside it,
  `silent-<stamp>.html`, after every run: finished, stopped by `--limit`, interrupted by
  Ctrl-C, or a `--resume` of a list with nothing left, which measures nothing and only
  writes the page again. The page counts each verdict, then lists each verdict's tracks
  (album, file, track number, title, length, peak and reason), likely ripping mistakes first
  and likely meant last, every leg of a resumed list included. It is one self-contained
  file laid out by the shared HTML page library (`html_page`), naming the list
  by its file name only, and it is replaced atomically. It replaces only a page the pass
  itself wrote, marked in its head: a file of that name the pass did not write, a page
  from before that mark included, or one that is the list itself, is refused and kept,
  and the page is not written. A FIFO or a symbolic link there is refused at once,
  neither waited on nor read through. The summary names it in a
  `page:` line under `list:`; a page that cannot be written is named on stderr, the list
  is kept, the resume command that writes it again is printed, and the exit is 1. Ctrl-C
  during the page's write still prints the summary and the resume command, and exits 130.
- `sweep`: `--mode silence` measures every track of a library with `ffmpeg`, whatever
  its lyrics, and lists the silent ones in a tab-separated file under
  `$XDG_STATE_HOME/lyricsmith/silence/` (else `~/.local/state/lyricsmith/silence/`), one
  row each with a verdict and its reason: `likely meant` for a short placeholder-titled
  gap or spacer-run track, `likely a ripping mistake` for a real title over 10 seconds,
  `unsure` otherwise, and `not measured` for a track `ffmpeg` could not read. It writes
  nothing in the library. Each album's rows end with a done marker, written in one write,
  so `--resume <list>` goes on in the same list, cutting off an album left unfinished;
  `--limit` previews the first albums, and the end prints the counts by verdict and the
  command that resumes. It takes only `--library`, `--limit` and `--resume`, and every
  other mode refuses `--resume`. Without `ffmpeg` it exits 2; a track not measured, or
  an album that cannot be read, makes its exit 1. A `--resume` list none of whose albums
  is in this library was begun on another one, and exits 2 untouched. A track or folder
  reached through a link is named on stderr and not measured; a disc folder that cannot
  be read leaves its album unfinished and counted as left. Every name it prints, on the
  terminal and on the page alike, is escaped the same way.
- `sweep`: `--owe-earlier-runs` catches up the albums swept before the `owed` outcome
  existed. An album whose newest ledger line reads `done` but holds no `owed_providers`
  owes each refusing provider the line names, and what its run's manifest owes by the
  owed rule's cool-down half; it is revisited asking only those, as an owed album is,
  and one owing nothing stays done. `--mode survey` takes it too and lists each album it
  adds with what it owes (`<album>  owes: LRCLIB, Tekstowo`), so the pass starts with a
  dry run. A resume command carries it; it is refused with `--restart`, `--offline` and
  `--mode accept`.
- `album`: `--mode accept` keeps an album as it is and drops every run's backup. By
  default it only reports: the tracks whose only copy would go (lyrics a run removed,
  stripped or replaced, a sidecar undo set aside, a track whose check flags), then each
  run, then the counts. `--apply` copies each run's manifest to
  `$XDG_STATE_HOME/lyricsmith/accepted/` (else `~/.local/state/lyricsmith/accepted/`),
  reads each copy back, and only then removes the album's `.lyricsmith` folder, undo
  with it. An unfinished run, an unreadable manifest, a run folder it cannot list or an
  entry lyricsmith did not write refuses the album with nothing touched. Afterward undo
  and check say the album has no run, and compare treats its tracks' lyrics as
  unrecorded. Its `at risk` count
  counts tracks; a records failure exits 2 naming any partial records folder. It needs
  a POSIX system: on Windows it is refused before anything is read. `sweep --mode accept`
  does the same for every album of a library, each refused only for itself, under the
  ledger's lock and writing no ledger line, and ends with one summary counting the
  refusals by reason in plain words (`album locked`, `unfinished run`). Each album is
  checked again just before it is accepted, and one swapped for a link since the walk
  began is skipped, never followed. A refused or failing album makes its exit 1.
- `album`: each refusal in the manifest keeps its class and facts beside its detail:
  `reason` (`rate limited`, `overloaded`, `unreachable`, `blocked` or `unrecognized`),
  the refusing `status`, the `retries` made, the `retry_after_s` the reply asked for before
  its cap, and the reply's `server` header. No reply body is kept. A refusing client
  error other than 401, 403, 407, 429 and 451 (a 400, 404, 410 or 422, say) is that
  track's own error, `unrecognized`: it neither counts toward a provider's breaker nor
  opens it, and the track does not owe the provider. YouTube Music stops for the run on
  any reply but 200, so its stop on such a client error is `blocked` and the album stays
  owed to it. Any server error (5xx) is `overloaded` and counts toward the breaker, and a
  connection dropped while a reply's body is read is `unreachable`; it is not retried. A
  manifest written before them reads its `reason` from each refusal's detail, by these
  same classes; the schema stays 1.
- `album`: LRCLIB, NetEase, Genius and Bandcamp (with MusicBrainz) each have a breaker.
  Three overloaded, unreachable or rate-limited refusals in a row stop asking that
  provider for 5 minutes, then one track tries again: an answer closes it, a refusal
  doubles the wait, up to 60 minutes. One blocked refusal stops it for 60 minutes at once.
  A breaker left waiting for that one track more than 60 minutes past its wait reads as
  closed.
  A track it skips records a refusal, `breaker open until HH:MM:SS UTC`, marked `unsent`
  in the manifest (a refusal without the mark reads as sent). Each breaker's state is
  kept in `<provider>_breaker.json` beside the cool-down files, so it carries across a
  sweep's albums and a resume; `--offline` and `--dry-run` never touch it, and a run that
  does not ask the provider (its `--no-*` option, `--only-providers`, or Genius with no
  key) neither reads nor writes its file.
- `album`: the retries made after a refusal, Genius's challenge retries included, are
  counted by provider and reason, kept in the manifest's optional `retried` map and
  shown on the `providers:` line, such as `LRCLIB 40/50 (3 refused, 7 retried)`. A new
  `refusals:` line counts the tracks each provider refused, by reason: `refusals: LRCLIB
  overloaded 12, unreachable 1`. A lookup an open breaker skipped counts under `breaker
  open`, after every reason, not as one more refusal of the class that opened it: one
  Genius challenge and twenty skipped lookups read `Genius blocked 1, breaker open 20`.
  The `providers:` line counts a track whose only refusals from a provider were skipped
  this way as `breaker open` too, `Genius 0/21 (1 refused, 20 breaker open)`.
- `album`: the run summary splits its written tracks by what each held and got, `written:
  upgraded 3, new synced 1, embedded 2`, and its removed tracks by why their old lyrics
  went, `removed: placeholder 1, past end 1`, each line only when it counts a track. The
  `providers:` line splits each provider's kept answers by kind: `LRCLIB 30/50 (24 synced,
  6 untimed; 3 refused, 7 retried)`. What each track held before the run is recorded in
  the manifest's optional `held` (`nothing`, `untimed` or `synced`), read from the files
  before anything changes, and the categories are decided by it.
- `album --only-providers <name>[,<name>...]` asks only the named providers (`lrclib`,
  `netease`, `youtube-music`, `bandcamp`, `genius`, `tekstowo`), in a run and a compare.
  A provider left out is not asked, records nothing, has its breaker and cool-down files
  left alone, and shows as not asked in the summary; one also turned off by its `--no-*`
  option stays off. An unknown, empty or repeated name is a usage error, and the option
  is refused with `--offline` and by the modes that ask no provider. The sweep's revisit
  of an album still owed answers is what it is for.
- `sweep`: an album a provider refused, for any reason but `unrecognized`, on a track that
  still holds no synced lyrics now ends `owed`, not `done`, its owed providers listed in
  the ledger. A resumed sweep visits it again with `--only-providers` naming only those,
  until it owes nothing more; an owed album never adds to `--stop-after`'s run of refused
  albums, makes the sweep exit `1`, and is forgotten by `--restart`. An album is owed,
  too, a provider its run left out by a cool-down while that provider could still answer
  a track: YouTube Music for a track not holding synced lyrics, Tekstowo only for one
  holding no lyrics at all, which ended `not found` or `removed` or kept wordless frames
  or a held kind not read. That holds in every run, so a revisit made while the
  cool-down still holds stays `owed` rather than losing the debt. A provider with a
  cool-down that a refusal stopped part-way (YouTube Music, Tekstowo) is owed by the
  stopping track and every later track it left unasked that it could still answer,
  whatever the stop's reason, YouTube Music's `reply not JSON`, recorded
  `unrecognized`, included. An untimed-only provider (Bandcamp, Genius, Tekstowo) that
  refused a track already holding untimed lyrics is not owed for it: an ordinary run
  looks such a track up with the synced steps only, so that provider could never improve
  it. A track a refetch asked again (`refetch_untimed` or `refetch_implausible` in its
  manifest) counts as holding nothing for such a provider, so a refetch run's debt to it
  is kept, by a refusal, a cool-down or a stop alike; and a track that ended in an error,
  at any stage, which left it as it was, is judged by what it held. A provider the sweep
  turns off is never owed, and a revisit that drops a debt for that reason says so on
  stderr. A debt to Genius on a track the revisit serves from its own untimed lyrics is
  not asked again, so that revisit ends `done`. An album swept by 0.1.0 keeps its `done`
  line; `--owe-earlier-runs` catches such albums up, and reads their debt by the same
  rule. Whether a revisit was refused is judged by the synced providers it actually
  asked, so a revisit asking LRCLIB alone that LRCLIB refuses counts as refused.
- `sweep`: the ledger's lines gain optional `owed_providers`, `refusals` (tracks by
  provider and reason, with the `breaker open` count beside the reasons), `retried`, and
  in `counts` `removed`, `written_by` and `removed_by`; older lines still read. A
  removed track is now counted in `removed`, not in `not_found`, though an older line's
  `not_found` still includes its removals. The final table gains a `removed` column, and
  below it `written:`, `removed:`, `refusals:` and `retried:` totals in `album`'s words
  and the providers each owed album owes. Every 25 albums visited, a progress line on
  stderr gives the albums visited, done and owed, and the refusals by provider and
  reason so far. The progress and total `refusals:` lines count a lookup an open breaker
  skipped under `breaker open`, as `album`'s does, and the sweep still owes the provider
  for it.

### Changed

- Every tool takes its shared libraries from the folders the project's `pyproject.toml`
  names under `[tool.lyricsmith] shared_libraries`, each relative to that file, read by
  one manifest reader in `lyricsmith_project/`. Nothing searches the folders above the
  project any more, and a named folder that is missing fails at once, naming the folder
  and the key.
- `sync` and its per-track child process no longer search upward without a bound for
  their shared libraries: they read the same list as every other tool.
- The project's version, for the dispatcher's `--version`, the album tool's User-Agent
  and the labels `transcribe` and `sync` write, is read by that one reader.
- The `--help` formatter that hides a `None` default and the escape for the characters a
  terminal acts on each have one copy, in the shared libraries
  (`help_formatter.RawNoneHidingFormatter`, `stdio_utf8.spell_unsafe`); each tool's own
  copy is gone. `--help` and every escaped name print as before.
- `album`: a request to LRCLIB's search, NetEase or MusicBrainz is tried again after any
  server error (5xx), not only 502, 503 and 504.
- `album --mode compare` names each run whose manifest it cannot read, and so passes
  over, on stderr before any provider is asked, newest first:
  `passed over the run .lyricsmith/<id>: its manifest cannot be read (<error type>)`.
- `album`: on a file system that refuses opening a file for update, a network share
  through FUSE, say, no track can be embedded, stripped or undone: each is that track's
  error before anything of it changes, where an embed used to fall back to rewriting
  the file whole.
- `sweep --mode survey`, `accept` and `silence` refuse `--pause-seconds` and
  `--stop-after` off their defaults, as they refuse the run's other options.
- `sync`: its printed commands name the tools as it was run, `album.py` and `sync.py`
  run alone or `lyricsmith album` and `lyricsmith sync` through the dispatcher, where
  they always said `lyricsmith`. `--extensions` refuses `lrc` and `txt`, as
  `transcribe`'s does. A written `.lrc` beside a track that is not an MP3 is named in
  the footer as staying a sidecar, and `--embed` embeds MP3s only. Accented letters
  fold to their base letter before the words are aligned.
- The dispatcher's `--help` names its prerequisites.

### Fixed

- `album`: a run whose `manifest.json` is a dangling symbolic link is a run to undo and
  check, as it is to prune, so a plain `--mode undo` or `--mode check` refuses it (exit
  2, naming the run, why its manifest could not be read, and `--run-id` as the way to
  another run) instead of passing over it to an older run, and an undo of an older run
  warns that a newer run's changes to the same tracks were overwritten. A run folder
  that cannot be searched is now refused the same way rather than passed over, and so is
  one whose `manifest.json` is a FIFO pipe or other non-regular file, refused at once and
  never waited on. A folder named with another script's digits in place of a run id's
  ASCII ones is no longer read as a run.
- Nothing waits on a FIFO pipe or device swapped in for a file a tool reads. In
  `album`, a frame export, exact copy or sidecar copy in a run folder, a sidecar beside
  a track, or the track's MP3, at its read or its save, is that track's error at once; a
  cool-down or breaker file that is not a regular file is ignored with a warning
  (`NotRegularFileError`). `transcribe` reads such a `.lrc` as present and not its own,
  and `sync` reads such a track's length as unknown.
- `album`: an embed no longer re-creates a track deleted while it was written, as a file
  holding only the ID3v1 tail. The read-back after a write refuses a symbolic link
  swapped in for what was just written, rather than reading through it.
- `album`: a Genius challenge retry whose turn runs out of time ends on the challenge,
  `blocked`, rather than as a timeout.
- `sweep`: a Ctrl-C while the next album's holds or link are read, or while its visit is
  set up, still prints the report so far and the resume command, and exits 130. That
  album gets no entry, and a `--changed-list` already handed to it lists every MP3 of it.
- `sync`: a Ctrl-C while timing stops there, prints the footer with the album commands
  for every track that got its `.lrc`, the one in hand included once its new `.lrc` is
  in place, skips `--embed` and exits 130. A trailing line with nothing to align is
  stamped at the last sung line's end, not its start. A re-time whose words hold
  nothing to align is skipped. `--dry-run` prints a track's detail on its own line. The
  `[re:]` label's versions are escaped.
- The escape for characters a terminal acts on also covers U+061C, the Arabic letter
  mark.

### Security

- Each tool loads every shared library and sibling tool only from the folder the
  project's manifest names, checked before any is imported. A same-named module earlier
  on `sys.path`, from `PYTHONPATH` or `site-packages` say, or a planted `album.py`, is
  refused rather than run, and the manifest reader is moved first on the path. Such a
  refusal, from an entry file or through the dispatcher, exits 2 with one line naming
  the error, where it was a traceback and exit 1. A library module file that is itself
  a link still loads from its named folder.
- State files are readable by their user only: the sweep's ledger, lock, silence list and
  page, the album's cool-down and breaker files, and accept's records are written 0o600,
  and a state folder the tools create is made 0o700 at its creation. A folder already
  there keeps its mode. The `--changed-list` file and files beside the library keep the
  default mode.
- A state file or an operator-named list is read bounded and without blocking. A
  `--resume` list or the ledger that is a link, a FIFO pipe, a device, or larger than
  its cap (64 MiB for a list, 256 MiB for the ledger) is refused at once with exit 2, a
  link named as one. A ledger that is a FIFO pipe or a folder is now an error where it
  read as empty. An existing `--changed-list` that is no regular file, or over 64 MiB,
  is refused with exit 2; a link there is still followed. Cool-down and breaker files
  are read no further than one byte past their 1 KiB cap. A resumed silence list is cut
  and appended to only through a descriptor checked to be a regular file, never through
  a link, and is written with LF line endings on Windows too.
- `album`: a breaker file whose `window_s` is out of range is a notice and no breaker,
  where it ended every online run, and every sweep album, with a traceback at startup.
- `album --mode accept --apply` reads each manifest again for its copy through the run
  folder's checks, so a link out of the run folder, a link swapped in since the
  judgment, or a manifest over 16 MiB is a records failure (exit 2) and nothing is
  deleted. Accept lists an `undo/` folder however deeply it nests, where a deep one
  ended it with a traceback.
- `album`: the backup's proof of a frame export or exact copy refuses a link found under
  the name, so that track's backup fails rather than being taken as proven.
- `sync` judges each walked name as `transcribe` does: a link is `skip: linked`, and a
  FIFO pipe, a device or an unreadable name is `ERROR audio`, where a FIFO could hang the
  run. `--embed` decides its library depth from walked tracks only, ignoring links and
  FIFO pipes.
- `sync` makes `--path` and `--model-dir` absolute and hands ffmpeg a `file:` path with
  only the file protocol and the track's own audio demuxer allowed, so a track whose bytes
  are a playlist reads no other file and is `ERROR align`, its detail carrying ffmpeg's
  own last error lines. `--extensions` accepts only an extension with a known demuxer and
  refuses any other with exit 2; `aifc`, `m4b` and `mp2` are added.
- `sync` caps a track at an hour: a track tagged longer is `skip: track too long` and no
  child runs, ffmpeg decodes no more than an hour, and the child's time bound is capped
  with it.
- `sync`'s first-time TIME refuses a link at the `.lrc` name, as RETIME already did.
- `sync`'s offline guard also refuses `connect_ex`, `sendto` and `sendmsg`.

## 0.1.0 - 2026-10-25

### Added

- Four tools, `album`, `sweep`, `transcribe` and `sync`, each run alone or through
  `python lyricsmith.py COMMAND`.
- `album` finds an album's lyrics, embeds them and checks them, strips them, compares
  them with a second source, and undoes a run. Each run is backed up under
  `<album>/.lyricsmith/<run-id>/` before anything changes, and `--mode prune` removes the
  run folders nothing needs.
- `album`: an LRCLIB, NetEase or MusicBrainz request answered with HTTP 429, 502, 503 or
  504, or whose connection dropped, is tried again up to three times, after 2, 5 and 10
  seconds or the wait a `Retry-After` header asks (at most 10 seconds), always within the call's
  30-second deadline. A refusal a retry got past is not recorded, so a server that is
  briefly overloaded does not send a track on to NetEase or Genius, or to `not found`, and
  a brief overload does not stop `sweep` on an album whose providers only refused. A
  request that still fails is recorded with the retries made, such as `HTTP 503 after 3
  retries`.
- `album`: a Genius challenge's retry wait that would end at or past the call's deadline
  is not begun, so the call ends at once on that challenge, recorded with the retries made
  (such as `HTTP 429 after 1 retry`), instead of sleeping on until it times out.
- `album`: a timed `.lrc` labeled `[by:machine transcript]` is credited to the source
  `machine transcript`, still asks the timed providers, and keeps its file.
- `album`: a timed `.lrc` labeled `[by:machine timed]` is credited to the source
  `machine timed`, the same way.
- `album`: a labeled `.lrc` whose lines match the embedded synced lyrics, only the times
  different, is embedded again, so a stamp corrected by hand or a re-timed file reaches
  the tags; undo puts the earlier times back.
- `album`: a track whose file name takes nearly the 255-byte limit is backed up like any
  other. A backup file whose name would pass the limit keeps the head of the track's name
  and a short hash of the whole, and every temporary file a write makes keeps its name
  within the limit too; undo and check read each file by the name its manifest records.
- `album` judges every provider answer against the track's length, in every run: an
  answer whose timed lines start past the audio's end, or that holds more words a second
  than any song is sung at, is declined as a placeholder is, and the chain moves on, the
  attempt naming the check row that ruled it out. A length that cannot be read declines
  nothing. A timed answer declined with its lines running past one and a half times the
  track's length is another song, so a later untimed answer of the same words, in that
  track's fetch, is declined too.
- `album --refetch-implausible` asks the providers again for each track whose serving
  lyrics are implausible by those two rows; a plausible answer replaces them, and with
  none the implausible side, its sidecars or its frames, is removed, backed up for undo.
  It combines with `--refetch-untimed`, and each track it asked again is marked
  `refetch_implausible` in the manifest. `sweep` passes it to every album it visits,
  within its own pass, and carries it in its restart hint and resume line; with it, a
  sweep also visits an album whose every track is synced when one serves implausible
  lyrics, its survey naming each such track and why.
- `sweep` runs `album` over every album of a library holding a track without synced
  lyrics, one album at a time, recording each in a ledger it resumes from.
- Every lyrics source stays on by default, and each can be left out: `album` gains
  `--no-netease`, which leaves out both NetEase steps, and `sweep` passes on
  `--no-netease`, `--no-bandcamp`, `--no-youtube-music`, `--no-genius` and `--no-tekstowo`,
  refused by a survey and carried by a resumed sweep. Under `--no-netease` a sweep's stop
  rule reads LRCLIB's timed refusal alone as every timed step refusing.
- `sweep --changed-list` adds to a list file that already exists, so a resumed sweep keeps
  the tracks its stopped leg listed until they are refreshed, and the `resume:` line
  carries the option. A `--restart` starts the list empty; an existing list the sweep
  cannot read stops it before the first album, left as it was. `album`'s own
  `--changed-list` still replaces its file.
- `README.md`'s *Lyrics sources and their terms* says the tools are meant for home use
  and write lyrics only into your own files, republishing none, and sets out each source's
  terms with a link: YouTube Music, Tekstowo, NetEase, Genius and Bandcamp limit their use,
  and LRCLIB and MusicBrainz are open. Each `--no-*` option's help, and `album`'s
  `Providers:` help, name the source's terms and point there.
- `transcribe` turns audio into a timed `.lrc` and a plain `.txt` offline with
  whisper.cpp, labeled `[re:lyricsmith transcribe ...]` and `[by:machine transcript]`; a
  file is the tool's own by that by-line.
- `sync` times a track's untimed lyrics against its own audio, offline, into a `.lrc`
  labeled `[re:lyricsmith sync ...]` and `[by:machine timed]`, with demucs to separate
  the vocals and wav2vec2 to align them; the models are fetched once with
  `--mode fetch-models` and checked against pinned digests. `--embed` then runs `album`
  offline on each album that gained a `.lrc`.

### Security

- `album`'s undo keeps every copy it sets aside inside the run folder: a link leading out
  of it is that track's undo error, and nothing is written through it.
- `album` reads every reply, sidecar, backup copy and lyrics frame under a cap, so a huge
  or endlessly inflating file or reply is refused rather than read whole, and an `.lrc`
  time stamp with an absurdly long minutes field reads as no stamp.
- `album`'s Genius session keeps no cookies, sends no netrc login, follows a redirect only
  over `https` to Genius's own hosts and at most twice, and drops the key off the API
  host. NetEase requests carry no `Referer` and no cookie. Tekstowo stops for the run
  less readily: a refused redirect fails only its track, lyrics that merely quote a
  challenge page's words stop nothing, a page it does not recognize fails only its track
  until three search pages, or three song pages, in a row stop it, and an instrumental's
  page, which has no lyrics block, is nothing found.
- `sweep` escapes what it prints from tags and file names, and keeps going past an album
  it cannot read.
- `transcribe` takes regular files only, skips links met while walking a folder, hands
  `whisper-cli` absolute paths and never the Genius key, follows a model download's
  redirects only over `https`, and gives each download a deadline.
- Every tool finds its shared helpers only inside its own repository, or its own project
  folder outside one, so a same-named folder planted higher up is never imported.
