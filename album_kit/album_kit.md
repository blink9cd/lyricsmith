# album_kit

Shared album-run, file-safety, state, and sweep library for command-line album tools.
`album_kit` knows no specific audio format or tag schema: every consumer supplies a
`ToolLayout` describing its names and track-matching predicate, and the kit supplies the
reusable filesystem, locking, recording, undo, prune, accept, and sweep engines.

`album_kit` is import-only (no CLI) and uses only the Python 3.12+ standard library plus
three sibling standard-library utilities (`run_lock`, `library_walk`, and `stdio_utf8`).

## Public facade and `ToolLayout`

Import `album_kit` from `album_kit.py`. Importing the facade puts `src/` on `sys.path`
and resolves the sibling utilities (`run_lock`, `library_walk`, `stdio_utf8`) via an
upward search that works identically when libraries sit under `utilities/<name>/` or flattened
at `<root>/<name>/`.

`album_kit` re-exports `ToolLayout` and all `ak_*` modules in `__all__`.

`ToolLayout` (`src/ak_layout.py`) binds the tool-specific parameters shared across the
kit:

| Field | Role |
| --- | --- |
| `tool_name` | Single path segment naming the tool (used for state directories and scratch prefixes). |
| `run_folder_name` | Per-album folder holding run directories and the album lock (for example, `.mytool-runs`). |
| `is_track_name` | Predicate `Callable[[str], bool]` deciding which filenames count as tracks during discovery. |
| `lock_name` | Filename of the kernel lock inside `run_folder_name` (default `"lock"`). |
| `ignored_entries` | Optional `frozenset[str]` of single-segment names skipped during album walks and prune scans. |
| `lock_folder_name` | Optional single-segment name of another album-level folder holding the lock (default `None`: the lock lives in `run_folder_name`). |
| `lock_sharers` | Optional `frozenset[str]`, on the layout that owns a lock folder: the run folders of the layouts sharing its lock (default empty). |

Every configured segment is validated on construction: empty strings, `.`, `..`, and path
separators are rejected with `ValueError`.

`lock_folder_name` lets two layouts take one album lock: for example, a tool's metadata
half and artwork half can keep separate run folders (and so separate run histories) while
both naming the primary half's folder as the lock folder, so their runs never overlap on
an album. `lock_folder` is the folder holding the lock and `shares_lock` is true when it
differs from the run folder. A sharing layout's `drop_lock_folder` removes only its own
empty run folder and never touches the shared lock folder, and `refuse_linked_run_folder`
checks the run folder, the lock folder, and the lock for links. The owning layout names
the sharers' run folders in `lock_sharers`: its `drop_lock_folder` (the path taken where
a held folder cannot be renamed) keeps the lock and its folder quietly on POSIX (and on
Windows while any sharer's run folder exists). Accept releases the lock before that step,
so a sharer's run may already hold it; unlinking a held lock would let a third run lock
a new file beside it.

## Layer 1 primitives

The lower layer provides small, composable modules with no tool-specific policy:

- `ak_layout`: `ToolLayout` configuration and path-segment validation.
- `ak_errors`: Shared exception hierarchy (`AlbumKitError`, `AlbumUnusableError`,
  `NoRunError`, `ReadBackError`, `TrackNotInRunError`).
- `ak_pinned`: Pinned-path validation and containment guards.
- `ak_files`: Regular-file reads without following links (`read_regular`), link/junction
  classification (`is_link_entry`), folder syncing (`sync_folder`), atomic file
  replacement (`replace_atomically`), and `RECORD_ERRORS`.
- `ak_delete`: Safe recursive folder deletion (`chosen_delete`, `same_folder`) that
  never follows symlinks or Windows junctions and stops on an `OSError` (such as a busy
  or read-only entry), leaving remaining entries untouched. Where
  `shutil.rmtree.avoids_symlink_attacks` is false (such as Windows), `delete_tree`
  re-verifies each folder's `os.lstat` identity around each path-based step.
- `ak_state`: Private user state directory resolution (`state_root`, `make_state_folder`,
  `write_state_file`) using mode `0o700`.
- `ak_run_folders`: UTC run-id formatting and regex derivation (`RUN_ID_FORMAT`,
  `RUN_ID_PATTERN`), exclusive run-folder creation (`make_exclusive_dir`), link/junction
  guards (`refuse_linked_run_folder`, `run_parent`), and run selection/ordering
  (`run_ids`, `select_run`, `newer_runs`, `runs_newest_first`).
- `ak_album`: Recursive track discovery (`walk_album`, `discover_tracks`,
  `track_selection`), kernel album locking (`album_lock`, `LockHeldError`), and
  `deferred_interrupt()` for holding `SIGINT` across in-place writes.
- `ak_manifest_fields`: Reusable manifest field validators and serialization helpers.
- `ak_exit`: Standard exit-code constants (`EXIT_OK`, `EXIT_CANNOT_RUN`, and siblings)
  and lost-report error helpers (`ReportNotWrittenError`, `report_not_written`).
- `ak_changed`: `--changed-list` codec, atomic save helpers, and `ChangedUnion` for
  multi-album sweeps.
- `ak_summary`: Plain-text count lines and report formatting (`counts_line`,
  `report_text`).
- `ak_sweep_base`: Sweep-level helpers including `finished_despite_ctrl_c` and sweep
  locking.
- `ak_sweep_child`: Bounded child-process runner (`ChildRunner`, `ChildResult`) and
  post-run `new_run_ids` detection. Each child runs in the caller's process group and
  terminal (with stdout redirected to stderr and stdin closed), so terminal Ctrl-C
  reaches the child and any grandchildren in that process group; on timeout only the
  direct child is signaled and then killed, so callers spawning grandchildren must manage
  their own cleanup. Callers building `argv` with untrusted paths are responsible for
  option termination (`--`).
- `ak_sweep_ledger`: Incremental sweep ledger persistence and resume support.

## Layer 2 lifecycle engines

The upper layer builds generic workflows parameterized by `ToolLayout` and typed
caller hooks:

- `ak_recorder` (`RunRecorder`): Rewrites the run manifest after each track with
  `deferred_interrupt()` held, announces `backup: <run_folder_name>/<run_id>/`, emits
  per-track progress lines, and halts the run if a manifest write fails or fails read-back.
- `ak_undo` (`run_undo_loop`, `UndoHooks`): Validates optional `--track` selection,
  enforces per-track refusal guards (missing file, symlink/junction, non-regular file, or
  path escaping the album), wraps each restore and manifest update in
  `deferred_interrupt()`, and marks the run undone once every track is undone.
- `ak_prune` (`prune_album`, `classify`, `judge`): Scans run folders, keeps unfinished or
  undisplaced-not-undone runs, protects the newest readable run whenever an older kept run
  is not undone, renames removable folders to `.pruning` before deleting, and cleans up
  leftovers first.
- `ak_accept` (`accept_library`, `make_records_folder`, `write_records`,
  `remove_run_folder`, `drop_lock_folder`, `finish_leftover`): Archives run manifests and
  `album.txt` under the user's state directory with read-back verification before renaming
  the album's run folder to `.accepting` and removing it, including a move-entries fallback
  for hosts that refuse to rename a folder holding an open lock file.
- `ak_sweep_run` (`visit_all`, `tally_made_run`, `linked_now`): Drives paced, stoppable
  library sweeps with `--limit`, `--pause-seconds`, consecutive refusal streaks, pre-visit
  link rechecks, child-list absorption, and idempotent ledger recording. Each album's
  printed progress line is its label, `[i/N] <album>`, plus an `ak_progress` suffix;
  *should_pass_over* gets the bare label. Its `clock` parameter (default
  `time.monotonic`) is injectable for tests.
- `ak_progress` (`SweepTimer`, `format_duration`, `MIN_VISITS_FOR_ESTIMATE`): The
  elapsed and time-left suffix of a sweep's progress line, as in
  `[611/1623] Artist/Album · 29m elapsed · about 48m left`. Elapsed shows from the first
  album; the estimate, the elapsed time divided by the albums actually visited, times
  the albums still pending (the current one included), shows once
  `MIN_VISITS_FOR_ESTIMATE` albums were visited. Passed-over and dropped albums are
  not counted as visits, since they take next to no time and would shrink the average.
  Durations are compact and rounded down: `45s`, `12m`, `1h 05m`.

## Safety invariants

- **No silent symlink or junction traversal:** `walk_album`, `refuse_linked_run_folder`,
  `track_refusal`, `refuse_unsafe_accepting`, and `linked_now` detect symbolic links and
  Windows junctions without following them, refusing or skipping entries that could read
  or mutate files outside the album or library.
- **Kernel-released locking:** `album_lock` delegates to an injected `AcquireLock`
  callable (typically `run_lock.acquire`) so locks are released by the kernel on crash.
- **Deferred interrupts and atomic writes:** Manifest writes, `--changed-list` updates,
  and per-track undo restores run under `deferred_interrupt()` and atomic file replacement
  so a `Ctrl-C` never leaves half-written state or unrecorded track edits.
- **Rename-before-delete:** Both prune (`.pruning`) and accept (`.accepting`) rename
  folders out of active run-id names before recursive deletion, ensuring an interrupted
  delete never looks like a valid run.
- **Read-back verification:** Accepted archive records are read back without following
  links (`read_regular`) and compared byte-for-byte before the album's run folder is
  removed.

## `--changed-list` contract

`ak_changed` implements the shared `--changed-list` file format consumed by downstream
tools that reload modified tracks in a music player:

- Encoding: UTF-8, one lexically normalized absolute path per line.
- Line endings: every line is terminated by `\n` (LF); a trailing line without `\n` is
  rejected by `parse_changed_list` so a partial write is never mistaken for a complete
  list.
- Refused paths: paths containing `\n` or NUL, ending in `\r`, not valid UTF-8, or
  relative are omitted with per-path notices rather than corrupting the list.
- Sweep union: `changed_union` and `ChangedUnion` hand each child a private scratch list,
  parse it strictly, merge into the running union, and replace the target list atomically;
  if a child fails to produce a readable list under `CHANGED`, every track of that album
  is added conservatively so no modified track is missed.

## Vendoring

Standalone repositories vendor `album_kit` whole alongside its sibling libraries (`run_lock`,
`library_walk`, and `stdio_utf8`). At export time each vendored library lands
flattened at the export root, where `album_kit.py`'s upward-search bootstrap
resolves its siblings without path edits.
