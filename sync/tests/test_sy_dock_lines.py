"""The Dock manifest's sync summaries, read by the kit itself, against what sync prints.

sync runs through `main` with `--embed`, as the Dock's sync action runs it, every outside
call faked as the command-line suite fakes it: a confident child, a recording album
runner, invented models. The dock kit's own `dk_manifest` reads its stdout the way the
Dock app's runner does, so a footer that drifts from the manifest's pattern fails here.

The count line names only the outcomes a run saw, comma-joined in `Outcome` order, or says
`nothing to time`; `SyncCountLineTest` renders every such line, each built by sync's own
`sy_summary` from its own `Outcome`, never typed by hand. The words action, sync with
`--word-times`, is read the same two ways, its run given the manifest's own options.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
import dock_kit  # noqa: E402, F401 - on sys.path through the bootstrap; puts its src/ there
import dk_argv  # noqa: E402 - on sys.path once dock_kit is imported
import dk_manifest  # noqa: E402 - on sys.path once dock_kit is imported
import dk_stream  # noqa: E402 - on sys.path once dock_kit is imported
import sy_models  # noqa: E402 - import follows the sys.path bootstrap above
import sy_modes  # noqa: E402 - import follows the sys.path bootstrap above
import sy_summary  # noqa: E402 - import follows the sys.path bootstrap above
import sync  # noqa: E402 - import follows the sys.path bootstrap above
from sweep_child import ChildResult  # noqa: E402 - follows the bootstrap above
from sy_types import Outcome, TrackResult  # noqa: E402 - follows the bootstrap above

fixtures = sy_cases.fixtures
#: The Dock manifest beside the dock entry file.
DOCK_MANIFEST = (
    Path(sync.__file__).resolve().parents[1] / "dock" / "lyricsmith.dock.json"
)
#: Three invented models standing in for the pinned ones.
TINY = sy_cases.invented_models("one.bin", "two.bin", "three.bin")
LINES = ("la la", "lo lo")
#: The exit a Ctrl-C while timing ends with.
EXIT_INTERRUPTED = 130
#: The album folder the built count lines' invented tracks sit in.
ROOT = Path("/Music/Some Artist/Some Album")
#: The album tool's words, as sync names it when dispatched.
ALBUM_WORDS = ("lyricsmith", "album")


def results_of(*outcomes: Outcome) -> list[TrackResult]:
    """One invented track per outcome in *outcomes*, numbered in order."""
    return [
        TrackResult(ROOT / f"{number:02d} Track.mp3", outcome)
        for number, outcome in enumerate(outcomes, start=1)
    ]


def album_ok(argv: Sequence[str], timeout: float) -> ChildResult:
    """A stand-in album runner whose every embed succeeds."""
    return ChildResult(0)


class SyncRunCase(sy_cases.IsolatedCase):
    """sync over an invented album, every outside call faked."""

    def setUp(self) -> None:
        """Invented models, and an album of two tracks, each with a text to time."""
        super().setUp()
        self.manifest = dk_manifest.load_manifest(DOCK_MANIFEST)
        self.enterContext(mock.patch.object(sy_models, "MANIFEST", TINY))
        self.models = sy_cases.model_folder(self.tmp / "models", TINY)
        self.whisper = sy_cases.invented_whisper_models(self, self.tmp / "whisper")
        self.album = self.tmp / "Album"
        text = "\n".join(LINES)
        tracks = (
            fixtures.TrackSpec("01 A.mp3", seconds=1.0, txt=text),
            fixtures.TrackSpec("02 B.mp3", seconds=1.0, txt=text),
        )
        self.audio = fixtures.build_album(self.album, tracks)

    def seams(self) -> sy_modes.Seams:
        """Every seam faked: a confident child, an album runner that embeds, an install."""
        return sy_modes.Seams(
            run=sy_cases.fake_child(sy_cases.reply_for(LINES)),
            embed=album_ok,
            album_entry=self.tmp / "album.py",
            find_spec=lambda name: object(),
            which=lambda name: f"/usr/bin/{name}",
            version=lambda name: "9.9.9",
        )

    def run_sync(
        self, seams: sy_modes.Seams | None = None, *, progress_lines: bool = False
    ) -> tuple[int, str]:
        """sync on the album with `--mode run --embed --record`, as the Dock runs it.

        With *progress_lines*, `--progress-lines` too, as the Dock's manifest gives it.
        """
        argv = ["--path", str(self.album), "--mode", "run", "--embed", "--record"]
        argv += ["--progress-lines"] if progress_lines else []
        return self.run_options(argv, seams)

    def run_options(
        self, options: Sequence[str], seams: sy_modes.Seams | None = None
    ) -> tuple[int, str]:
        """sync given *options* and the invented models; its exit code and stdout."""
        out, err = io.StringIO(), io.StringIO()
        argv = [*options, "--model-dir", str(self.models)]
        argv += ["--whisper-model-dir", str(self.whisper)]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sync.main(argv, seams=seams or self.seams(), prog="lyricsmith sync")
        return code, out.getvalue()


class SyncDockLinesTest(SyncRunCase):
    """sync's footer, rendered through the manifest's sync summary rule."""

    def render(self, stdout: str, code: int) -> str:
        """The sync action's summary of a run that printed *stdout* and exited *code*."""
        return dk_manifest.render_summary(self.manifest, stdout, code, action="sync")

    def test_the_footer_renders_the_tracks_timed(self) -> None:
        code, out = self.run_sync()
        self.assertEqual(code, 0, out)
        self.assertIn("embedded: ", out)
        self.assertEqual(self.render(out, code), "2 tracks timed, 0 need a look")

    def test_one_track_timed_reads_track(self) -> None:
        self.audio[1].with_suffix(".txt").unlink()
        code, out = self.run_sync()
        self.assertEqual(self.render(out, code), "1 track timed, 0 need a look")

    def test_a_row_naming_a_timed_track_is_never_the_count(self) -> None:
        _, out = self.run_sync()
        sync_rule = self.manifest.actions["sync"].summary.pattern
        matched = [line for line in out.splitlines() if sync_rule.search(line)]
        self.assertEqual(matched, ["timed 2"])

    def test_a_run_that_times_nothing_reads_zero(self) -> None:
        for audio in self.audio:
            audio.with_suffix(".txt").unlink()
        code, out = self.run_sync()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.render(out, code), "0 tracks timed, 0 need a look")

    def test_a_stopped_run_keeps_its_count_and_its_exit(self) -> None:
        timed = sy_cases.fake_child(sy_cases.reply_for(LINES))

        def child(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> subprocess.CompletedProcess[str]:
            """Times the first track; the stop's Ctrl-C lands while the second is timed."""
            if self.audio[0].with_suffix(".lrc").exists():
                raise KeyboardInterrupt
            return timed(argv, timeout=timeout, memory_limit=memory_limit)

        code, out = self.run_sync(dataclasses.replace(self.seams(), run=child))
        self.assertEqual(code, EXIT_INTERRUPTED)
        self.assertEqual(
            self.render(out, code), "1 track timed, 0 need a look, exit 130"
        )

    def test_progress_lines_count_each_finished_track(self) -> None:
        code, out = self.run_sync(progress_lines=True)
        self.assertEqual(code, 0, out)
        progress = self.manifest.actions["sync"].progress
        assert progress is not None  # narrows: the manifest names one
        readings = [
            dk_stream.read_progress(progress, line) for line in out.splitlines()
        ]
        values = [dict(each.values) for each in readings if each is not None]
        self.assertEqual(
            values, [{"done": "1", "total": "2"}, {"done": "2", "total": "2"}]
        )

    def test_a_stopped_run_counts_no_line_for_the_track_it_stopped(self) -> None:
        timed = sy_cases.fake_child(sy_cases.reply_for(LINES))

        def child(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> subprocess.CompletedProcess[str]:
            """Times the first track; the stop's Ctrl-C lands while the second is timed."""
            if self.audio[0].with_suffix(".lrc").exists():
                raise KeyboardInterrupt
            return timed(argv, timeout=timeout, memory_limit=memory_limit)

        seams = dataclasses.replace(self.seams(), run=child)
        code, out = self.run_sync(seams, progress_lines=True)
        self.assertEqual(code, EXIT_INTERRUPTED)
        self.assertIn("track 1 of 2", out.splitlines())
        self.assertNotIn("track 2 of 2", out.splitlines())

    def test_without_the_option_stdout_has_no_progress_line(self) -> None:
        code, out = self.run_sync()
        self.assertEqual(code, 0, out)
        self.assertNotIn("track 1 of 2", out)

    def test_the_summary_still_renders_with_progress_lines(self) -> None:
        code, out = self.run_sync(progress_lines=True)
        self.assertEqual(self.render(out, code), "2 tracks timed, 0 need a look")

    def test_the_sync_record_rule_finds_the_written_record(self) -> None:
        code, out = self.run_sync()
        self.assertEqual(code, 0, out)
        rule = self.manifest.actions["sync"].record
        assert rule is not None  # narrows: sync names its own rule
        paths = [dk_stream.record_path(rule, line) for line in out.splitlines()]
        found = [path for path in paths if path is not None]
        self.assertEqual(len(found), 1, out)
        self.assertTrue((self.album / found[0]).is_file())

    def test_the_album_record_rule_never_takes_a_sync_line(self) -> None:
        _, out = self.run_sync()
        self.assertIsNone(dk_stream.record_path(self.manifest.record, out))


class SyncCountLineTest(sy_cases.IsolatedCase):
    """Each count line sync can print renders the tracks timed, zero included."""

    def setUp(self) -> None:
        """The Dock manifest."""
        super().setUp()
        self.manifest = dk_manifest.load_manifest(DOCK_MANIFEST)

    def render(self, stdout: str, code: int = 0) -> str:
        """The sync action's summary of a run that printed *stdout* and exited *code*."""
        return dk_manifest.render_summary(self.manifest, stdout, code, action="sync")

    def counted(self, *outcomes: Outcome) -> str:
        """The summary of a run whose only line is the count line of *outcomes*."""
        return self.render(sy_summary.count_line(results_of(*outcomes)))

    def test_one_track_timed(self) -> None:
        line = self.counted(Outcome.TIMED, Outcome.SKIP_NOT_SUNG, Outcome.SKIP_NOT_SUNG)
        self.assertEqual(line, "1 track timed, 0 need a look")

    def test_none_timed_reads_zero(self) -> None:
        line = self.counted(Outcome.SKIP_NOT_SUNG, Outcome.SKIP_NOT_SUNG)
        self.assertEqual(line, "0 tracks timed, 0 need a look")

    def test_nothing_to_time_reads_zero(self) -> None:
        self.assertEqual(self.counted(), "0 tracks timed, 0 need a look")

    def test_each_outcome_alone(self) -> None:
        for outcome in Outcome:
            timed = 1 if outcome is Outcome.TIMED else 0
            noun = "track" if timed == 1 else "tracks"
            look = 1 if outcome in (Outcome.LOW_CONFIDENCE, Outcome.NOT_SUNG) else 0
            verb = "needs" if look == 1 else "need"
            expected = f"{timed} {noun} timed, {look} {verb} a look"
            with self.subTest(outcome=outcome.value):
                self.assertEqual(self.counted(outcome), expected)

    def test_every_outcome_at_once(self) -> None:
        self.assertEqual(
            self.counted(*Outcome, Outcome.TIMED), "2 tracks timed, 2 need a look"
        )

    def test_a_stopped_run_keeps_its_exit(self) -> None:
        line = sy_summary.count_line(results_of(Outcome.SKIP_LINKED))
        self.assertEqual(
            self.render(line, EXIT_INTERRUPTED),
            "0 tracks timed, 0 need a look, exit 130",
        )

    def test_only_the_count_line_of_a_whole_footer_counts(self) -> None:
        results = results_of(*Outcome, Outcome.TIMED)
        footer = sy_summary.footer_lines(
            results,
            album=ALBUM_WORDS,
            units=[ROOT],
            loose=[ROOT / "loose.mp3"],
            sidecars=[ROOT / "05 Track.flac"],
        )
        # Lines a run can print after the count line, each ending near a bare number:
        # none may become the last match and read as the count.
        footer += sy_summary.by_hand_lines(2, ROOT / "by-hand.tsv")
        footer.append(sy_summary.interrupted_line(3))
        rows = [line for row in results for line in sy_summary.result_lines(row, ROOT)]
        self.assertEqual(
            self.render("\n".join([*rows, *footer])), "2 tracks timed, 2 need a look"
        )

    def test_rows_alone_are_never_the_count(self) -> None:
        for outcome in Outcome:
            for name in ("12", "timed 3"):
                result = TrackResult(ROOT / name, outcome)
                rows = "\n".join(sy_summary.result_lines(result, ROOT))
                with self.subTest(outcome=outcome.value, name=name):
                    self.assertEqual(self.render(rows), "finished (exit 0)")

    def test_a_run_with_no_count_line_reads_finished(self) -> None:
        self.assertEqual(self.render("embedded: Some Album\n"), "finished (exit 0)")


class WordsDockLinesTest(SyncRunCase):
    """A Word times run's footer, the run given the options the button gives it."""

    def run_words(self) -> str:
        """The words action's summary of a run of its own command on the album."""
        dock_dir = self.manifest.tool_dir
        if str(dock_dir) not in sys.path:
            sys.path.insert(0, str(dock_dir))
        import dock

        action = self.manifest.actions["words"]
        pythons = {"": "python-x", "sync": "python-sync"}
        argv = dk_argv.action_argv(action, dock_dir, self.album, pythons)
        dispatched: list[list[str]] = []

        def record_cmd(cmd: list[str]) -> int:
            dispatched.append(cmd)
            return 0

        dock.main(argv[2:], runner=record_cmd)
        self.assertEqual(len(dispatched), 1)
        sync_cmd = dispatched[0]
        code, out = self.run_options(sync_cmd[sync_cmd.index("sync") + 1 :])
        self.assertEqual(code, 0, out)
        return dk_manifest.render_summary(self.manifest, out, code, action="words")

    def test_each_press_counts_what_it_timed_and_what_it_filled_in(self) -> None:
        words = [audio.with_suffix(".ttml") for audio in self.audio]
        self.assertEqual(
            self.run_words(),
            "2 tracks timed, word times added to 0 timed before, 0 need a look",
        )
        for path in words:
            path.unlink()
        self.assertEqual(
            self.run_words(),
            "0 tracks timed, word times added to 2 timed before, 0 need a look",
        )
        self.assertTrue(all(path.is_file() for path in words))
        self.assertEqual(
            self.run_words(),
            "0 tracks timed, word times added to 0 timed before, 0 need a look",
        )

    def test_one_run_can_do_both(self) -> None:
        self.run_words()
        self.audio[0].with_suffix(".lrc").unlink()
        self.audio[0].with_suffix(".ttml").unlink()
        self.audio[1].with_suffix(".ttml").unlink()
        self.assertEqual(
            self.run_words(),
            "1 track timed, word times added to 1 timed before, 0 need a look",
        )


class WordsCountLineTest(sy_cases.IsolatedCase):
    """Each count line sync can print renders both of the words action's counts."""

    def setUp(self) -> None:
        """The Dock manifest."""
        super().setUp()
        self.manifest = dk_manifest.load_manifest(DOCK_MANIFEST)

    def render(self, stdout: str) -> str:
        """The words action's summary of a run that printed *stdout* and exited 0."""
        return dk_manifest.render_summary(self.manifest, stdout, 0, action="words")

    def counted(self, *outcomes: Outcome) -> str:
        """The summary of a run whose only line is the count line of *outcomes*."""
        return self.render(sy_summary.count_line(results_of(*outcomes)))

    def test_nothing_to_time_reads_zero(self) -> None:
        self.assertEqual(
            self.counted(),
            "0 tracks timed, word times added to 0 timed before, 0 need a look",
        )

    def test_each_outcome_alone(self) -> None:
        for outcome in Outcome:
            timed = 1 if outcome is Outcome.TIMED else 0
            added = 1 if outcome is Outcome.WORDS_ADDED else 0
            look = 1 if outcome in (Outcome.LOW_CONFIDENCE, Outcome.NOT_SUNG) else 0
            noun = "track" if timed == 1 else "tracks"
            verb = "needs" if look == 1 else "need"
            expected = (
                f"{timed} {noun} timed, word times added to {added} timed before, "
                f"{look} {verb} a look"
            )
            with self.subTest(outcome=outcome.value):
                self.assertEqual(self.counted(outcome), expected)

    def test_each_count_beside_every_other_outcome(self) -> None:
        for absent in (None, Outcome.TIMED, Outcome.WORDS_ADDED):
            seen = [each for each in Outcome if each is not absent]
            timed = "0 tracks" if absent is Outcome.TIMED else "1 track"
            added = 0 if absent is Outcome.WORDS_ADDED else 1
            with self.subTest(absent=absent):
                self.assertEqual(
                    self.counted(*seen),
                    f"{timed} timed, word times added to {added} timed before, 2 need a look",
                )

    def test_counts_of_more_than_one_digit(self) -> None:
        line = self.counted(
            *[Outcome.TIMED] * 12, Outcome.RETIMED, *[Outcome.WORDS_ADDED] * 10
        )
        self.assertEqual(
            line,
            "12 tracks timed, word times added to 10 timed before, 0 need a look",
        )

    def test_rows_and_later_footer_lines_are_never_the_count(self) -> None:
        for outcome in Outcome:
            for name in ("12", "timed 3", "word times added 4"):
                results = [TrackResult(ROOT / name, outcome)]
                rows = sy_summary.result_lines(results[0], ROOT)
                later = sy_summary.footer_lines(results, album=ALBUM_WORDS)[1:]
                later += sy_summary.by_hand_lines(2, ROOT / "by-hand.tsv")
                later.append(sy_summary.interrupted_line(3))
                with self.subTest(outcome=outcome.value, name=name):
                    self.assertEqual(
                        self.render("\n".join([*rows, *later])), "finished (exit 0)"
                    )
