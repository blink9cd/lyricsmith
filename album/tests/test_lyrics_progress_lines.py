"""`--progress-lines`: the run's record named first, then one stdout line per finished track.

With the option, a run first prints `backup: .lyricsmith/<run id>/` to stdout, flushed,
once its backup has written the run's record and before any track, so a reader can
follow the record while the run goes on; a run refused before its backup prints none.
Then it prints `track <n> of <total>` to stdout as each track's record
is written and its stderr progress line sent, flushed at once, so a reader on a pipe
sees it while the run goes on. The line names no track, so a summary row picked out by
a track's name is still the only match, and the counts line is still the last line the
Dock manifest's summary pattern matches. Without the option stdout is as it was. A
track whose record cannot be written prints no line, and every mode but run refuses
the option. Every lyric is invented.
"""

from __future__ import annotations

import errno
import io
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent), str(_HERE.parent / "src")]

import album  # noqa: E402 - import follows the sys.path bootstrap above
import cli_fakes  # noqa: E402 - import follows the sys.path bootstrap above
import fixtures  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_records as lr  # noqa: E402 - import follows the sys.path bootstrap above
import run_fakes  # noqa: E402 - import follows the sys.path bootstrap above

TrackSpec = fixtures.TrackSpec

#: Three tracks: the first finds synced lyrics, the others nothing.
TRACKS = (
    TrackSpec("01 A.mp3", title="The Keeper"),
    TrackSpec("02 B.mp3", title="The Mill"),
    TrackSpec("03 C.mp3", title="The Bell"),
)
#: The progress lines a three-track run prints, in order.
EXPECTED = ["track 1 of 3", "track 2 of 3", "track 3 of 3"]
#: A progress line, as the Dock manifest's progress pattern reads one.
PROGRESS = re.compile(r"track (?P<done>\d+) of (?P<total>\d+)")
#: The early backup line naming the run's record, the whole line; the summary's own
#: backup line goes on to its `undo:` part, so this never matches it.
EARLY_BACKUP = re.compile(r"backup: \.lyricsmith/[^/\s]+/")
#: The Dock manifest whose summary pattern reads the counts line.
DOCK_MANIFEST = _HERE.parents[1] / "dock" / "lyricsmith.dock.json"
#: The stage's write_manifest call that records the second track. The fake backup
#: writes its own manifest without going through the stage.
SECOND_TRACK_RECORD = 2
#: The modes that refuse the option: every one but run.
REFUSING_MODES = (
    album.MODE_CHECK,
    album.MODE_UNDO,
    album.MODE_STRIP,
    album.MODE_COMPARE,
    album.MODE_PRUNE,
    album.MODE_ACCEPT,
    album.MODE_FIX_TEXT,
    album.MODE_PASTE,
)
#: How long the child may wait for the test to read its second line before its third
#: track fails, so a line that never arrives fails the test rather than hanging it.
GATE_WAIT_S = 20.0
#: How long the whole child may take.
CHILD_TIMEOUT_S = 90
#: The child: a run of the album with --progress-lines on faked wiring, whose one
#: provider holds the track titled by its last argument until the gate file exists,
#: failing it when its wait runs out, so the run then exits 1 and not 0.
CHILD = """
import os, sys, time
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import album, fixtures, run_fakes

album_dir, gate, wait_s, held = sys.argv[3], sys.argv[4], float(sys.argv[5]), sys.argv[6]
answers = {"The Keeper": fixtures.LIGHTHOUSE_LRC}
deadline = time.monotonic() + wait_s


def provider(query):
    while query.title == held and not os.path.exists(gate):
        if time.monotonic() > deadline:
            raise TimeoutError("the test never read the line it waits for")
        time.sleep(0.05)
    return answers.get(query.title)


table = {key: provider for key in run_fakes.table()}
wiring = album.Wiring(
    stages=run_fakes.make_stages(run_fakes.FakeRunFolder()),
    build_providers=lambda key, deadline_s, settings=None: table,
    acquire_lock=run_fakes.acquire,
    environ=dict(os.environ),
    now=lambda: run_fakes.STARTED,
)
sys.exit(album.main(["--album", album_dir, "--progress-lines"], wiring=wiring))
"""


def run_action() -> dict[str, dict[str, str]]:
    """The Dock manifest's `run` action, as parsed JSON."""
    manifest = json.loads(DOCK_MANIFEST.read_text(encoding="utf-8"))
    action: dict[str, dict[str, str]] = manifest["actions"]["run"]
    return action


def record_pattern() -> re.Pattern[str]:
    """The Dock manifest's `record` pattern, which names the run's record by its line."""
    manifest = json.loads(DOCK_MANIFEST.read_text(encoding="utf-8"))
    return re.compile(manifest["record"]["pattern"])


def progress_lines(stdout: str) -> list[str]:
    """Every line of *stdout* that is a progress line, in order."""
    return [line for line in stdout.splitlines() if PROGRESS.fullmatch(line)]


def _is_added(line: str) -> bool:
    """True for a line only --progress-lines prints: a progress or early backup line."""
    text = line.rstrip("\n")
    return bool(PROGRESS.fullmatch(text) or EARLY_BACKUP.fullmatch(text))


def without_progress(stdout: str) -> str:
    """*stdout* with every progress and early backup line taken out, the rest as it was."""
    kept = stdout.splitlines(keepends=True)
    return "".join(line for line in kept if not _is_added(line))


class ProgressOutFailingStream(io.StringIO):
    """A stdout that takes the summary but refuses a progress line, as a closed pipe."""

    def write(self, text: str) -> int:
        """Raise the broken pipe a closed reader gives on a progress line."""
        if PROGRESS.fullmatch(text):
            raise BrokenPipeError(errno.EPIPE, "Broken pipe")
        return super().write(text)


class BackupLineFailingStream(io.StringIO):
    """A stdout that refuses the early backup line, as a pipe closed before any track."""

    def write(self, text: str) -> int:
        """Raise the broken pipe a closed reader gives on the early backup line."""
        if EARLY_BACKUP.fullmatch(text):
            raise BrokenPipeError(errno.EPIPE, "Broken pipe")
        return super().write(text)


class ProgressLinesCase(cli_fakes.CliCase):
    """A three-track album, its first track answered."""

    def setUp(self) -> None:
        """Build the album and answer its first track."""
        super().setUp()
        self.providers = run_fakes.table({"The Keeper": fixtures.LIGHTHOUSE_LRC})
        fixtures.build_album(self.album, TRACKS)

    def rebuild(self) -> None:
        """The album and its run folder as they were before any run."""
        shutil.rmtree(self.album)
        fixtures.build_album(self.album, TRACKS)
        self.folder = run_fakes.FakeRunFolder()


class ProgressLinesTest(ProgressLinesCase):
    """With the option, a run prints one line per finished track before its summary."""

    def test_the_lines_come_in_order_before_the_summary(self) -> None:
        result = self.run_album("--progress-lines")
        self.assertEqual(result.code, album.EXIT_OK, result.stderr)
        lines = result.stdout.splitlines()
        self.assertIsNotNone(EARLY_BACKUP.fullmatch(lines[0]), result.stdout)
        self.assertEqual(lines[1 : 1 + len(EXPECTED)], EXPECTED)
        self.assertEqual(progress_lines(result.stdout), EXPECTED)

    def test_progress_lines_print_the_backup_line_first(self) -> None:
        result = self.run_album("--progress-lines")
        self.assertEqual(result.code, album.EXIT_OK, result.stderr)
        first, *rest = result.stdout.splitlines()
        self.assertEqual(first, f"backup: {lr.RUN_FOLDER_NAME}/{run_fakes.RUN_ID}/")
        # Printed once: the summary's own backup line goes on to its undo part.
        self.assertEqual([line for line in rest if EARLY_BACKUP.fullmatch(line)], [])

    def test_the_backup_line_matches_the_record_pattern(self) -> None:
        result = self.run_album("--progress-lines")
        first = result.stdout.splitlines()[0]
        matched = record_pattern().search(first)
        assert matched is not None, first  # narrows: the record rule reads this line
        self.assertEqual(matched["dir"], f"{lr.RUN_FOLDER_NAME}/{run_fakes.RUN_ID}")

    def test_no_line_names_a_track(self) -> None:
        result = self.run_album("--progress-lines")
        cells = cli_fakes.row_cells(result.stdout, "01 A.mp3")
        self.assertEqual(cells[0], "1")
        for line in progress_lines(result.stdout):
            self.assertNotIn(".mp3", line)

    def test_the_counts_line_is_still_the_last_summary_match(self) -> None:
        run = run_action()
        pattern = re.compile(run["summary"]["pattern"])
        result = self.run_album("--progress-lines")
        lines = result.stdout.splitlines()
        matches = [index for index, line in enumerate(lines) if pattern.search(line)]
        self.assertEqual(len(matches), 1)
        self.assertTrue(lines[matches[-1]].startswith("synced 1 · unsynced 0"))
        self.assertGreater(matches[-1], len(EXPECTED) - 1)

    def test_the_manifest_reads_each_progress_line_and_no_other(self) -> None:
        pattern = re.compile(run_action()["progress"]["pattern"])
        result = self.run_album("--progress-lines")
        matched = [line for line in result.stdout.splitlines() if pattern.search(line)]
        self.assertEqual(matched, EXPECTED)

    def test_without_the_option_stdout_is_unchanged(self) -> None:
        plain = self.run_album()
        self.rebuild()
        flagged = self.run_album("--progress-lines")
        self.assertEqual(progress_lines(plain.stdout), [])
        self.assertEqual(without_progress(flagged.stdout), plain.stdout)
        self.assertEqual(flagged.stderr, plain.stderr)

    def test_a_dry_run_prints_none(self) -> None:
        result = self.run_album("--dry-run", "--progress-lines")
        self.assertEqual(result.code, album.EXIT_OK, result.stderr)
        self.assertEqual(progress_lines(result.stdout), [])
        self.assertNotIn("backup: ", result.stdout)


class NoBackupLineTest(ProgressLinesCase):
    """A run refused before its backup has written the record names no record."""

    def test_a_run_refused_before_its_backup_prints_no_backup_line(self) -> None:
        def back_up(album: Path, tracks: object, **options: object) -> lr.Manifest:
            raise PermissionError("read-only album")

        self.overrides["back_up"] = back_up
        refused = self.run_album("--progress-lines")
        self.assertEqual(refused.code, album.EXIT_CANNOT_RUN, refused.stderr)
        self.assertEqual(refused.stdout, "")
        del self.overrides["back_up"]
        self.acquire_lock = lambda path: None
        held = self.run_album("--progress-lines")
        self.assertEqual(held.code, album.EXIT_CANNOT_RUN, held.stderr)
        self.assertEqual(held.stdout, "")


class ProgressLineNotSentTest(ProgressLinesCase):
    """A track whose record or report fails prints no line, or loses the report."""

    def test_a_failed_record_prints_no_line_for_its_track(self) -> None:
        real, calls = self.folder.write_manifest, []

        def write_manifest(run_dir: Path, manifest: lr.Manifest) -> None:
            calls.append(manifest)
            if len(calls) == SECOND_TRACK_RECORD:
                raise OSError(errno.ENOSPC, "No space left on device")
            real(run_dir, manifest)

        self.overrides["write_manifest"] = write_manifest
        result = self.run_album("--progress-lines")
        self.assertEqual(result.code, album.EXIT_RECORD_NOT_WRITTEN, result.stderr)
        self.assertEqual(progress_lines(result.stdout), ["track 1 of 3"])
        self.assertNotIn("[2/3]", result.stderr)

    def test_a_line_stdout_refuses_is_a_lost_report(self) -> None:
        stdout = ProgressOutFailingStream()
        result = self.main(
            "--album", str(self.album), "--progress-lines", stdout=stdout
        )
        self.assertEqual(result.code, album.EXIT_RECORD_NOT_WRITTEN)
        self.assertIn("[1/3]", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIsNotNone(self.folder.manifests[-1].tracks[0].after)

    def test_a_backup_line_stdout_refuses_is_a_lost_report_before_any_track(
        self,
    ) -> None:
        stdout = BackupLineFailingStream()
        result = self.main(
            "--album", str(self.album), "--progress-lines", stdout=stdout
        )
        self.assertEqual(result.code, album.EXIT_RECORD_NOT_WRITTEN)
        self.assertNotIn("[1/3]", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(len(self.folder.backed_up), 1)
        self.assertFalse(run_fakes.lock_held(self.album))


class ProgressLinesRefusedTest(ProgressLinesCase):
    """Every mode but run refuses the option with exit 2."""

    def test_undo_refuses_it(self) -> None:
        result = self.main(
            "--album", str(self.album), "--mode", "undo", "--progress-lines"
        )
        self.assertEqual(result.code, album.EXIT_CANNOT_RUN)
        self.assertIn("--progress-lines cannot be used with --mode undo", result.stderr)

    def test_every_other_mode_refuses_it(self) -> None:
        for mode in REFUSING_MODES:
            with self.subTest(mode=mode):
                result = self.main(
                    "--album", str(self.album), "--mode", mode, "--progress-lines"
                )
                self.assertEqual(result.code, album.EXIT_CANNOT_RUN)
                refusal = f"--progress-lines cannot be used with --mode {mode}"
                self.assertIn(refusal, result.stderr)


class ProgressThroughPipeTest(fixtures.IsolatedCase):
    """The lines reach a reader on a real pipe while the run is still going."""

    def setUp(self) -> None:
        """A three-track album, a gate file not yet made, and a log for stderr."""
        super().setUp()
        self.album = self.tmp / "album"
        fixtures.build_album(self.album, TRACKS)
        self.gate = self.tmp / "gate"
        self.log = self.tmp / "stderr.log"

    def child_env(self) -> dict[str, str]:
        """The environment with a PATH of one empty folder and no unbuffered output.

        No host ffmpeg is found, and stdout to the pipe stays block-buffered, as it is
        for the runner that reads it, so only a flush sends a line early.
        """
        empty = self.tmp / "empty-path"
        empty.mkdir()
        env = {**os.environ, "PATH": str(empty)}
        env.pop("PYTHONUNBUFFERED", None)
        return env

    def test_the_second_line_arrives_before_the_third_track_ends(self) -> None:
        early, running, rest, code = self.run_child("The Bell", lines=3)
        stderr = self.log.read_text(encoding="utf-8")
        self.assertIsNotNone(EARLY_BACKUP.fullmatch(early[0].rstrip("\n")), stderr)
        self.assertEqual(early[1:], ["track 1 of 3\n", "track 2 of 3\n"], stderr)
        self.assertTrue(running, "the second line came only once the run had ended")
        self.assertEqual(code, album.EXIT_OK, stderr)
        self.assertEqual(progress_lines(rest), ["track 3 of 3"])
        self.assertIn("synced 1 · unsynced 0", rest)

    def test_the_backup_line_arrives_before_the_first_track(self) -> None:
        early, running, rest, code = self.run_child("The Keeper", lines=1)
        stderr = self.log.read_text(encoding="utf-8")
        self.assertIsNotNone(EARLY_BACKUP.fullmatch(early[0].rstrip("\n")), stderr)
        self.assertTrue(running, "the backup line came only once the run had ended")
        self.assertEqual(code, album.EXIT_OK, stderr)
        self.assertEqual(progress_lines(rest), EXPECTED)

    def run_child(self, held: str, *, lines: int) -> tuple[list[str], bool, str, int]:
        """Run the child holding track *held*; read *lines* lines, then open the gate.

        Return the lines read early, whether the child was still running once they
        arrived, the rest of its stdout, and its exit code.
        """
        argv = [sys.executable, "-c", CHILD, str(_HERE), str(_HERE.parent)]
        argv += [str(self.album), str(self.gate), str(GATE_WAIT_S), held]
        with (
            self.log.open("wb") as sink,
            subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=sink,
                env=self.child_env(),
                text=True,
                encoding="utf-8",
            ) as child,
        ):
            try:
                assert child.stdout is not None  # narrows the PIPE stream
                early = [child.stdout.readline() for _ in range(lines)]
                running = child.poll() is None
                self.gate.touch()
                rest = child.stdout.read()
                code = child.wait(timeout=CHILD_TIMEOUT_S)
            finally:
                if child.poll() is None:
                    child.kill()
        return early, running, rest, code


if __name__ == "__main__":  # pragma: no cover - run directly; the gate uses test_album
    unittest.main()
