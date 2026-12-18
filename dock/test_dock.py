"""The dock entry file: its manifest, the commands it names, and a real run of the file.

Nothing here installs a Quick Action or the Dock app, runs `album` or `sync`, or touches
the real home folder: each action's command is only built, never run, and each run of the
entry file points ``HOME`` at a temporary folder. The patterns are read against the lines
the docs show here; `album/tests/test_lyrics_dock_lines.py` and
`sync/tests/test_sy_dock_lines.py` read them against what each tool really prints.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import operator
import os
import re
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import dock  # noqa: E402 - beside this file; its bootstrap puts the kit on sys.path
import lyricsmith_project  # noqa: E402 - on sys.path once dock is imported
from bounded_run import run_bounded  # noqa: E402 - on sys.path once dock is imported

import dk_actions  # noqa: E402 - on sys.path once dock is imported
import dk_argv  # noqa: E402 - on sys.path once dock is imported
import dk_manifest  # noqa: E402 - on sys.path once dock is imported
import dk_stream  # noqa: E402 - on sys.path once dock is imported

_PROJECT = _HERE.parent
sys.path.insert(0, str(_PROJECT / "album" / "src"))

import lyrics_outcomes  # noqa: E402 - album's src/, inserted above
from lyrics_records import (  # noqa: E402 - album's src/, inserted above
    CheckReason,
    OutcomeStatus,
    StageError,
)

_ALBUM_DOC = _PROJECT / "album" / "album.md"
_SYNC_DOC = _PROJECT / "sync" / "sync.md"
#: The album doc's section whose example counts line the summary must render.
_STREAMS_SECTION = "## What goes to stdout and stderr"
#: The sync doc's section whose example footer the sync summary must render.
_SYNC_OUTPUT_SECTION = "## Output and progress"
#: How long one run of the entry file may take.
_RUN_TIMEOUT_SECONDS = 60
_ALBUM = Path("/Music/Some Artist/Some Album")
#: The interpreters a test names for the default role and for sync's own environment.
_PYTHONS = {"": "python-x", "sync": "python-sync"}
#: The actions, in the order the window shows their buttons.
_ACTIONS = ["run", "undo", "sync", "accept"]
#: How long album and sync are given to finish a save in hand once stopped.
_GRACE_SECONDS = 360.0
#: The libraries `--mode install-app` reaches through signed_app.
_APP_LIBRARIES = ("signed_app", "launchd_agent", "inkscape_locate", "swift_gate")
#: A backup line as album prints it at the end of a run.
_BACKUP_LINE = (
    "backup: .lyricsmith/20261014T153012Z/   undo: album.py --album x --mode undo"
)
#: The backup line `--progress-lines` prints before the first track.
_EARLY_BACKUP_LINE = "backup: .lyricsmith/20261014T153012Z/"
#: Undo's counts line, ending with the count of tracks it found as the backup left them.
_UNDO_COUNTS_LINE = "undone 3 · already undone 0 · errors 0 · unchanged 3"
#: The cover file names the window tries, in order, before the embedded picture.
_COVER_FILES = (
    "cover.jpg",
    "cover.jpeg",
    "cover.png",
    "folder.jpg",
    "folder.jpeg",
    "folder.png",
    "front.jpg",
    "front.png",
)


def _example_line(doc: Path, heading: str, pattern: str) -> str:
    """The first line of *doc*'s section under *heading* that *pattern* matches."""
    text = doc.read_text(encoding="utf-8")
    section = text.split(heading, 1)[1].split("\n## ", 1)[0]
    match = re.search(pattern, section, re.MULTILINE)
    assert match is not None, f"{doc.name} shows no line matching {pattern}"
    return match.group(0)


def _example_counts_line() -> str:
    """The counts line the album doc shows in its stdout section, read from the doc."""
    return _example_line(_ALBUM_DOC, _STREAMS_SECTION, r"^synced \d+ · .*$")


class ManifestTest(unittest.TestCase):
    """The manifest beside the entry file loads and names album's run, undo and sync."""

    def setUp(self) -> None:
        self.manifest = dk_manifest.load_manifest(dock.MANIFEST)

    def argv(self, action: str) -> list[str]:
        """*action*'s command for the test album, each role filled from `_PYTHONS`."""
        return dk_argv.action_argv(
            self.manifest.actions[action], self.manifest.tool_dir, _ALBUM, _PYTHONS
        )

    def test_the_manifest_is_the_one_beside_the_entry_file(self) -> None:
        self.assertEqual(dock.MANIFEST, _HERE / "lyricsmith.dock.json")
        self.assertEqual(self.manifest.name, "lyricsmith")
        self.assertEqual(self.manifest.tool_dir, _HERE)

    def test_it_takes_folders_and_supported_audio_files(self) -> None:
        self.assertTrue(self.manifest.accepts.folders)
        self.assertEqual(
            self.manifest.accepts.extensions, (".mp3", ".flac", ".m4a", ".ogg", ".opus")
        )

    def test_the_actions_come_run_undo_sync_then_accept(self) -> None:
        self.assertEqual(list(self.manifest.actions), _ACTIONS)
        labels = [action.label for action in self.manifest.actions.values()]
        self.assertEqual(labels, ["Find lyrics", "Undo", "Sync timing", "Accept"])

    def test_a_drop_dispatches_run_through_dock_py(self) -> None:
        argv = dk_manifest.item_argv(self.manifest, _ALBUM, "python-x")
        self.assertEqual(
            argv,
            [
                "python-x",
                str(_HERE / "dock.py"),
                "--dispatch",
                "run",
                "--item",
                str(_ALBUM),
            ],
        )
        self.assertEqual(self.argv("run"), argv)

    def test_a_drop_never_runs_sync(self) -> None:
        for name in ("run", "undo", "accept"):
            with self.subTest(action=name):
                self.assertNotIn("sync", self.manifest.actions[name].command)

    def test_undo_and_accept_dispatch_through_dock_py(self) -> None:
        for name in ("undo", "accept"):
            with self.subTest(action=name):
                self.assertEqual(
                    self.argv(name),
                    [
                        "python-x",
                        str(_HERE / "dock.py"),
                        "--dispatch",
                        name,
                        "--item",
                        str(_ALBUM),
                    ],
                )

    def test_sync_runs_in_its_own_interpreter_and_embeds(self) -> None:
        self.assertEqual(
            self.argv("sync"),
            [
                "python-sync",
                str(_PROJECT / "lyricsmith.py"),
                "sync",
                "--path",
                str(_ALBUM),
                "--mode",
                "run",
                "--embed",
                "--progress-lines",
                "--record",
            ],
        )

    def test_the_roles_are_the_default_and_sync(self) -> None:
        self.assertEqual(dk_actions.python_roles(self.manifest.actions), {"", "sync"})

    def test_sync_without_its_interpreter_is_refused_by_name(self) -> None:
        with self.assertRaisesRegex(dk_manifest.ManifestError, "'sync'"):
            dk_argv.action_argv(
                self.manifest.actions["sync"],
                self.manifest.tool_dir,
                _ALBUM,
                {"": "python-x"},
            )

    def test_every_action_is_stopped_as_a_ctrl_c(self) -> None:
        for action in self.manifest.actions.values():
            with self.subTest(action=action.name):
                self.assertEqual(action.stop.signal, dk_actions.StopSignal.SIGINT)
                self.assertEqual(action.stop.grace_seconds, _GRACE_SECONDS)

    def test_undo_and_accept_ask_first_naming_the_item(self) -> None:
        for name in ("undo", "accept"):
            with self.subTest(action=name):
                confirm = self.manifest.actions[name].confirm
                assert confirm is not None  # narrows: the manifest names one
                self.assertIn("{item_name}", confirm)
        self.assertIsNone(self.manifest.actions["run"].confirm)
        self.assertIsNone(self.manifest.actions["sync"].confirm)

    def test_sync_is_offered_after_a_run_with_unsynced_tracks(self) -> None:
        self.assertEqual(self.manifest.actions["sync"].offer_when, ("unsynced", 0))
        values = dk_manifest.summary_values(self.manifest, _example_counts_line())
        self.assertEqual(values["unsynced"], "1")

    def test_sync_grayed_says_why_in_the_owners_words(self) -> None:
        # The window grays Sync timing when its rule fails, and shows this on hover.
        reason = self.manifest.actions["sync"].offer_reason
        self.assertEqual(reason, "No track got lyrics in this run")

    def test_each_follow_up_has_its_own_symbol(self) -> None:
        # Undo, sync and accept carry these SF Symbols; run has no button in the pane.
        symbols = {name: each.symbol for name, each in self.manifest.actions.items()}
        self.assertEqual(
            symbols,
            {
                "run": None,
                "undo": "arrow.uturn.backward",
                "sync": "metronome",
                "accept": "checkmark.circle",
            },
        )


class SummaryRulesTest(unittest.TestCase):
    """Each action's summary, progress and record rules read the lines the docs show."""

    def setUp(self) -> None:
        self.manifest = dk_manifest.load_manifest(dock.MANIFEST)

    def test_the_album_docs_counts_line_renders_its_counts(self) -> None:
        line = _example_counts_line()
        self.assertEqual(
            dk_manifest.render_summary(self.manifest, f"header\n{line}\n", 0),
            "4 got lyrics, 2 need a look",
        )

    def test_one_to_look_at_reads_needs(self) -> None:
        line = re.sub(r"flagged \d+", "flagged 0", _example_counts_line())
        line = re.sub(r"not found \d+", "not found 1", line)
        line = re.sub(r"errors \d+", "errors 0", line)
        self.assertEqual(
            dk_manifest.render_summary(self.manifest, line, 0),
            "4 got lyrics, 1 needs a look",
        )

    def test_the_sync_docs_footer_renders(self) -> None:
        line = _example_line(_SYNC_DOC, _SYNC_OUTPUT_SECTION, r"^timed \d+$")
        rendered = dk_manifest.render_summary(self.manifest, line, 0, action="sync")
        self.assertEqual(rendered, "1 track timed")

    def test_the_sync_docs_row_is_not_the_count(self) -> None:
        row = _example_line(_SYNC_DOC, _SYNC_OUTPUT_SECTION, r"^timed +\S+\.wav$")
        rendered = dk_manifest.render_summary(self.manifest, row, 0, action="sync")
        self.assertEqual(rendered, "finished (exit 0)")

    def test_the_progress_line_renders_and_the_counts_line_does_not(self) -> None:
        progress = self.manifest.actions["run"].progress
        assert progress is not None  # narrows: the manifest names one
        self.assertEqual(
            dk_stream.progress_text(progress, "track 2 of 11"), "track 2 of 11"
        )
        self.assertIsNone(dk_stream.progress_text(progress, _example_counts_line()))

    def test_the_progress_line_names_the_bars_done_and_total(self) -> None:
        # The app's strip draws its bar from these two groups alone.
        progress = self.manifest.actions["run"].progress
        assert progress is not None  # narrows: the manifest names one
        reading = dk_stream.read_progress(progress, "track 2 of 11")
        assert reading is not None  # narrows: the line is progress
        self.assertEqual(dict(reading.values), {"done": "2", "total": "11"})

    def test_sync_timings_progress_line_names_the_bars_done_and_total(self) -> None:
        # Sync timing's strip draws its bar from the same two groups.
        progress = self.manifest.actions["sync"].progress
        assert progress is not None  # narrows: the manifest names one
        reading = dk_stream.read_progress(progress, "track 2 of 11")
        assert reading is not None  # narrows: the line is progress
        self.assertEqual(dict(reading.values), {"done": "2", "total": "11"})

    def test_the_backup_line_names_the_record(self) -> None:
        self.assertEqual(
            dk_stream.record_path(self.manifest.record, _BACKUP_LINE),
            ".lyricsmith/20261014T153012Z/manifest.json",
        )

    def test_the_record_pattern_matches_the_early_backup_line(self) -> None:
        self.assertEqual(
            dk_stream.record_path(self.manifest.record, _EARLY_BACKUP_LINE),
            ".lyricsmith/20261014T153012Z/manifest.json",
        )

    def test_the_undo_pattern_matches_the_new_counts_line(self) -> None:
        # Only the tracks undo put back count as restored; the unchanged ones do not.
        rendered = dk_manifest.render_summary(
            self.manifest, _UNDO_COUNTS_LINE, 0, action="undo"
        )
        self.assertEqual(rendered, "3 tracks restored, 0 errors")

    def test_the_accept_pattern_renders_counts_and_no_run(self) -> None:
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest, "removed 1 · at risk 0 · errors 0", 0, action="accept"
            ),
            "1 run accepted, 0 errors",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest,
                "lyricsmith accept: Some Album has no run",
                0,
                action="accept",
            ),
            "0 runs accepted, 0 errors",
        )


class WindowTest(unittest.TestCase):
    """The app section and the record's tracks rules."""

    def setUp(self) -> None:
        self.manifest = dk_manifest.load_manifest(dock.MANIFEST)

    def test_the_app_is_lyricsmith_with_its_three_drawings(self) -> None:
        app = self.manifest.app
        assert app is not None  # narrows: the manifest names one
        self.assertEqual(app.display_name, "Lyricsmith")
        icons = _HERE / "icon"
        self.assertEqual(app.icon, icons / "app-icon.svg")
        self.assertEqual(app.small_icon, icons / "app-icon-small.svg")
        self.assertEqual(app.menu_icon, icons / "menu-icon.svg")

    def test_the_help_line_names_the_quick_action(self) -> None:
        app = self.manifest.app
        assert app is not None  # narrows: the manifest names one
        self.assertIn(self.manifest.action_title, app.help_line)

    def test_every_outcome_album_records_has_a_tone(self) -> None:
        tracks = self.manifest.tracks
        assert tracks is not None  # narrows: the manifest names one
        expected = {status.value for status in OutcomeStatus}
        self.assertEqual(set(tracks.outcomes), expected)

    def test_only_nothing_found_and_errors_need_a_look(self) -> None:
        tracks = self.manifest.tracks
        assert tracks is not None  # narrows: the manifest names one
        look = {value for value, tone in tracks.outcomes.items() if tone == "look"}
        self.assertEqual(look, {"not found", "error"})


class TrackReasonsTest(unittest.TestCase):
    """The override, reasons, and note name fields and values album really records."""

    def setUp(self) -> None:
        tracks = dk_manifest.load_manifest(dock.MANIFEST).tracks
        assert tracks is not None  # narrows: the manifest names one
        self.tracks = tracks

    def test_the_override_names_the_recorded_error_field(self) -> None:
        (override,) = self.tracks.overrides
        fields = {field.name for field in dataclasses.fields(StageError)}
        self.assertIn("exc_type", fields)
        stopped = lyrics_outcomes.TrackState().failed(KeyboardInterrupt())
        track = {"after": dataclasses.asdict(stopped)}
        recorded = functools.reduce(operator.getitem, override.path.split("."), track)
        self.assertEqual(recorded, override.equals)
        self.assertEqual((override.outcome, override.tone), ("stopped", "quiet"))

    def test_reason_fields_exist_in_the_record(self) -> None:
        names = {
            "after.check.flags": {
                field.name for field in dataclasses.fields(CheckReason)
            },
            "after.error": {field.name for field in dataclasses.fields(StageError)},
        }
        self.assertEqual([reason.path for reason in self.tracks.reasons], list(names))
        for reason in self.tracks.reasons:
            with self.subTest(path=reason.path):
                placeholders = set(re.findall(r"\{([a-z_]+)\}", reason.text))
                self.assertTrue(placeholders)
                self.assertLessEqual(placeholders, names[reason.path])

    def test_the_note_names_a_real_outcome(self) -> None:
        self.assertEqual(list(self.tracks.notes), [OutcomeStatus.NOT_FOUND.value])

    def test_each_note_is_for_an_outcome_that_needs_a_look(self) -> None:
        # A note shows only on a row whose tone is look.
        for outcome in self.tracks.notes:
            self.assertEqual(self.tracks.outcomes[outcome], "look")


class CoverTest(unittest.TestCase):
    """The window looks for an album's cover by its usual file names, then embedded."""

    def test_the_cover_names_the_usual_files_then_the_embedded_picture(self) -> None:
        app = dk_manifest.load_manifest(dock.MANIFEST).app
        assert app is not None  # narrows: the manifest names one
        cover = app.cover
        assert cover is not None, "the manifest names no cover"
        self.assertEqual(cover.files, _COVER_FILES)
        self.assertTrue(cover.embedded)


class SharedLibrariesTest(unittest.TestCase):
    """The project's manifest names the kit and the libraries it needs beside the others."""

    def test_the_kit_and_its_app_install_libraries_are_shared_libraries(self) -> None:
        names = {folder.name for folder in lyricsmith_project.shared_library_folders()}
        self.assertLessEqual({"dock_kit", "atomic_write", *_APP_LIBRARIES}, names)

    def test_the_dock_folder_and_the_app_libraries_are_type_checked(self) -> None:
        # The project's pyproject.toml at the repository root.
        with (_PROJECT / "pyproject.toml").open("rb") as stream:
            mypy_path = tomllib.load(stream)["tool"]["mypy"]["mypy_path"]
        self.assertIn("$MYPY_CONFIG_FILE_DIR/dock", mypy_path)
        named = {Path(entry).name for entry in mypy_path}
        self.assertLessEqual(set(_APP_LIBRARIES) - {"swift_gate"}, named)


class EntryFileTest(unittest.TestCase):
    """The entry file run as a script, in a fresh interpreter, under a temporary home."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name).resolve()

    def run_entry(self, *argv: str) -> tuple[int, str, str]:
        """Run the entry file with *argv*; (exit code, stdout, stderr)."""
        env = {**os.environ, "HOME": str(self.home), "PYTHONDONTWRITEBYTECODE": "1"}
        done = run_bounded(
            [sys.executable, "-I", str(_HERE / "dock.py"), *argv],
            timeout=_RUN_TIMEOUT_SECONDS,
            env=env,
            cwd=self.home,
        )
        return done.returncode, done.stdout, done.stderr

    def test_help_finds_every_library(self) -> None:
        code, out, err = self.run_entry("--help")
        self.assertEqual(code, 0, err)
        self.assertIn("--mode", out)
        self.assertIn("Prerequisites", out)

    def test_the_app_install_modes_find_every_library_they_import(self) -> None:
        # Imported only, never run: install-app would build, sign and install the app.
        probe = (
            f"import sys; sys.path.insert(0, {str(_HERE)!r}); import dock, dock_kit;"
            " import dk_app_install, signed_app, launchd_agent, inkscape_locate;"
            " import swgate_signing; print('imported')"
        )
        env = {**os.environ, "HOME": str(self.home), "PYTHONDONTWRITEBYTECODE": "1"}
        done = run_bounded(
            [sys.executable, "-I", "-c", probe],
            timeout=_RUN_TIMEOUT_SECONDS,
            env=env,
            cwd=self.home,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "imported")

    def test_the_status_document_carries_the_cover_and_the_override(self) -> None:
        code, out, err = self.run_entry("--mode", "status", "--format", "json")
        self.assertEqual(code, 0, err)
        document = json.loads(out)
        self.assertEqual(document["cover"]["files"], list(_COVER_FILES))
        self.assertEqual(document["tracks"]["overrides"][0]["outcome"], "stopped")

    def test_status_reads_an_empty_queue(self) -> None:
        code, out, err = self.run_entry("--mode", "status")
        self.assertEqual(code, 0, err)
        self.assertIn("pending: 0", out)
        self.assertFalse((self.home / "Library" / "Services").exists())


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """Include the grouped suites under ``tests/`` when this suite runs."""
    tests.addTests(loader.discover(str(_HERE / "tests"), pattern="test_*.py"))
    return tests


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
