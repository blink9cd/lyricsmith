"""Sync's own per-track record: one entry per planned track, rewritten as each ends.

sync runs through `main` with `--embed --record`, as the Dock's sync action runs it,
every outside call faked as `test_sy_dock_lines` fakes it: a confident child, an album
runner that embeds, invented models. Each run writes
``<album>/.lyricsmith/sync/<run id>/record.json`` and prints ``record:`` naming its folder
before the first track, so the Dock reads the record while the run goes on. Without
``--record``, as at a terminal, a run keeps no record and prints no such line.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import signal
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
import sy_by_hand  # noqa: E402 - import follows the sys.path bootstrap above
import sy_lrc  # noqa: E402 - import follows the sys.path bootstrap above
import sy_models  # noqa: E402 - import follows the sys.path bootstrap above
import sy_modes  # noqa: E402 - import follows the sys.path bootstrap above
import sy_record  # noqa: E402 - import follows the sys.path bootstrap above
import sync  # noqa: E402 - import follows the sys.path bootstrap above
from sweep_child import ChildResult  # noqa: E402 - follows the bootstrap above
from sy_types import Outcome, TrackResult  # noqa: E402 - follows the bootstrap above

fixtures = sy_cases.fixtures
#: Three invented models standing in for the pinned ones.
TINY = sy_cases.invented_models("one.bin", "two.bin", "three.bin")
LINES = ("la la", "lo lo")
#: The exit a Ctrl-C while timing ends with.
EXIT_INTERRUPTED = 130
#: Where every record of a run on the album sits, relative to it.
RECORDS = Path(".lyricsmith") / "sync"


def album_ok(argv: Sequence[str], timeout: float) -> ChildResult:
    """A stand-in album runner whose every embed succeeds."""
    return ChildResult(0)


class RecordCase(sy_cases.IsolatedCase):
    """An album of two tracks with text to time, and sync run on it as the Dock runs it."""

    def setUp(self) -> None:
        """Invented models, and the album."""
        super().setUp()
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
        self, seams: sy_modes.Seams | None = None, *extra: str, record: bool = True
    ) -> tuple[int, str]:
        """sync on the album with `--mode run --embed` and *extra*; its exit and stdout.

        With *record*, `--record` too, as the Dock's manifest gives it.
        """
        out, err = io.StringIO(), io.StringIO()
        argv = ["--path", str(self.album), "--mode", "run", "--embed", *extra]
        argv += ["--record"] if record else []
        argv += ["--model-dir", str(self.models)]
        argv += ["--whisper-model-dir", str(self.whisper)]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sync.main(argv, seams=seams or self.seams(), prog="lyricsmith sync")
        return code, out.getvalue()

    def records(self) -> list[Path]:
        """Every record file written on the album."""
        return sorted((self.album / RECORDS).glob(f"*/{sy_record.RECORD_FILE}"))

    def only_record(self) -> Path:
        """The one record file written on the album; any other count fails the test."""
        (found,) = self.records()
        return found

    def entries(self) -> list[dict[str, Any]]:
        """The tracks of the one record."""
        record = json.loads(self.only_record().read_text(encoding="utf-8"))
        tracks: list[dict[str, Any]] = record["tracks"]
        return tracks

    def stopping_child(self) -> sy_modes.Seams:
        """Seams whose child times the first track; a Ctrl-C lands while the second is."""
        timed = sy_cases.fake_child(sy_cases.reply_for(LINES))

        def child(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> subprocess.CompletedProcess[str]:
            """Times the first track; the stop's Ctrl-C lands while the second is timed."""
            if self.audio[0].with_suffix(".lrc").exists():
                raise KeyboardInterrupt
            return timed(argv, timeout=timeout, memory_limit=memory_limit)

        return dataclasses.replace(self.seams(), run=child)

    def stop_once_the_second_lands(self) -> None:
        """A Ctrl-C lands just after the second track's .lrc is written, its result unkept."""
        write = sy_lrc.write_lrc

        def write_then_stop(audio: Path, text: str) -> None:
            """Writes the .lrc; raises Ctrl-C after the second's."""
            write(audio, text)
            if audio == self.audio[1]:
                raise KeyboardInterrupt

        self.enterContext(mock.patch.object(sy_lrc, "write_lrc", write_then_stop))


class RecordContentTest(RecordCase):
    """Each planned track's entry, with its outcome and reason once it ends."""

    def test_a_run_writes_one_entry_per_track_with_its_outcome(self) -> None:
        code, out = self.run_sync()
        self.assertEqual(code, 0, out)
        record = json.loads(self.only_record().read_text(encoding="utf-8"))
        self.assertEqual(record["schema"], 1)
        self.assertEqual(
            [(each["path"], each["outcome"]) for each in record["tracks"]],
            [("01 A.mp3", "timed"), ("02 B.mp3", "timed")],
        )

    def test_the_record_line_comes_before_the_first_track(self) -> None:
        code, out = self.run_sync()
        lines = out.splitlines()
        self.assertEqual(code, 0, out)
        self.assertTrue(lines[0].startswith("record: .lyricsmith/sync/"), lines)
        folder = self.only_record().parent.relative_to(self.album).as_posix()
        self.assertEqual(lines[0], f"record: {folder}/")

    def test_a_track_not_reached_has_no_outcome(self) -> None:
        code, _ = self.run_sync(self.stopping_child())
        self.assertEqual(code, EXIT_INTERRUPTED)
        self.assertEqual(
            [(each["path"], each["outcome"]) for each in self.entries()],
            [("01 A.mp3", "timed"), ("02 B.mp3", None)],
        )
        self.assertIsNone(self.entries()[1]["reason"])

    def test_a_track_whose_lrc_a_ctrl_c_followed_is_timed(self) -> None:
        # The footer counts the track in hand timed once its .lrc is written: so does
        # the record.
        self.stop_once_the_second_lands()
        code, out = self.run_sync()
        self.assertEqual(code, EXIT_INTERRUPTED)
        self.assertTrue(self.audio[1].with_suffix(".lrc").is_file())
        self.assertIn("timed 2", out)
        self.assertEqual(
            [(each["path"], each["outcome"]) for each in self.entries()],
            [("01 A.mp3", "timed"), ("02 B.mp3", "timed")],
        )
        self.assertEqual(self.entries()[1]["reason"], [])

    def test_a_ctrl_c_held_through_the_list_save_keeps_the_entry(self) -> None:
        # The list's save holds a Ctrl-C and raises it once saved: the track's entry is
        # still filled, as its row was kept.
        listed = self.tmp / "by-hand.tsv"
        save = sy_by_hand._save

        def save_then_stop(target: Path, rows: Sequence[sy_by_hand.Row]) -> None:
            save(target, rows)
            signal.raise_signal(signal.SIGINT)

        low = sy_cases.fake_child(sy_cases.reply_for(LINES, score=0.05))
        seams = dataclasses.replace(self.seams(), run=low)
        with mock.patch.object(sy_by_hand, "_save", save_then_stop):
            code, _ = self.run_sync(seams, "--by-hand-list", str(listed))
        self.assertEqual(code, EXIT_INTERRUPTED)
        self.assertEqual(len(sy_by_hand.read_by_hand_list(listed)), 1)
        self.assertEqual(
            [(each["path"], each["outcome"]) for each in self.entries()],
            [("01 A.mp3", Outcome.LOW_CONFIDENCE.value), ("02 B.mp3", None)],
        )

    def test_a_skip_keeps_its_outcome_with_no_reason(self) -> None:
        self.audio[1].with_suffix(".txt").unlink()
        code, out = self.run_sync()
        self.assertEqual(code, 0, out)
        second = self.entries()[1]
        self.assertEqual(second["outcome"], Outcome.SKIP_NO_TEXT.value)
        self.assertEqual(second["reason"], [])

    def test_a_refused_track_keeps_its_reason(self) -> None:
        lrc = self.audio[1].with_suffix(".lrc")
        os.symlink(self.tmp / "elsewhere.lrc", lrc)
        self.run_sync()
        second = self.entries()[1]
        self.assertEqual(second["outcome"], Outcome.ERROR_TEXT.value)
        self.assertEqual(
            second["reason"], [{"line": "02 B.lrc is a link: never replaced"}]
        )

    def test_the_record_is_rewritten_after_each_track(self) -> None:
        timed = sy_cases.fake_child(sy_cases.reply_for(LINES))
        seen: list[list[tuple[str, str | None]]] = []

        def child(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> subprocess.CompletedProcess[str]:
            """Note the record as it stands when each track's child starts."""
            seen.append([(each["path"], each["outcome"]) for each in self.entries()])
            return timed(argv, timeout=timeout, memory_limit=memory_limit)

        self.run_sync(dataclasses.replace(self.seams(), run=child))
        self.assertEqual(
            seen,
            [
                [("01 A.mp3", None), ("02 B.mp3", None)],
                [("01 A.mp3", "timed"), ("02 B.mp3", None)],
            ],
        )

    def test_a_dry_run_writes_no_record(self) -> None:
        code, out = self.run_sync(None, "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.records(), [])
        self.assertNotIn("record:", out)

    def test_without_the_option_a_run_keeps_no_record(self) -> None:
        code, out = self.run_sync(record=False)
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(self.album / ".lyricsmith"))
        self.assertNotIn("record:", out)
        self.assertTrue(self.audio[1].with_suffix(".lrc").exists())

    def test_a_run_with_no_track_keeps_no_record(self) -> None:
        for track in self.album.iterdir():
            track.unlink()
        code, out = self.run_sync()
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(self.album / ".lyricsmith"))
        self.assertNotIn("record:", out)

    def test_two_runs_keep_two_records(self) -> None:
        self.run_sync()
        self.run_sync(None, "--overwrite")
        self.assertEqual(len(self.records()), 2)


class RecordRefusedTest(RecordCase):
    """A record that cannot be kept is said once; the timing goes on without it."""

    def test_a_linked_run_folder_keeps_no_record(self) -> None:
        outside = self.tmp / "outside"
        outside.mkdir()
        os.symlink(outside, self.album / ".lyricsmith")
        code, out = self.run_sync()
        self.assertEqual(code, 0, out)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertIn("record: not kept: ", out)
        self.assertNotIn("record: .lyricsmith", out)
        self.assertTrue(self.audio[1].with_suffix(".lrc").exists())

    def test_a_linked_sync_folder_keeps_no_record(self) -> None:
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.album / ".lyricsmith").mkdir()
        os.symlink(outside, self.album / RECORDS)
        code, out = self.run_sync()
        self.assertEqual(code, 0, out)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertIn("record: not kept: ", out)

    def test_a_folder_that_cannot_be_made_keeps_no_record(self) -> None:
        with mock.patch.object(
            sy_record, "make_exclusive_dir", side_effect=OSError("read-only")
        ):
            code, out = self.run_sync()
        self.assertEqual(code, 0, out)
        self.assertIn("record: not kept: read-only", out.splitlines())

    def test_a_failed_rewrite_stops_the_record_once(self) -> None:
        real = sy_record.replace_atomically
        calls: list[Path] = []

        def fail_after_the_plan(target: Path, data: bytes) -> None:
            calls.append(target)
            if len(calls) > 1:
                raise OSError("disk full")
            real(target, data)

        with mock.patch.object(sy_record, "replace_atomically", fail_after_the_plan):
            code, out = self.run_sync()
        self.assertEqual(code, 0, out)
        self.assertEqual(out.splitlines().count("record: stopped: disk full"), 1)
        self.assertEqual(len(calls), 2)
        self.assertEqual([each["outcome"] for each in self.entries()], [None, None])


class EntryTest(sy_cases.IsolatedCase):
    """One result as its record entry: its path below the root, outcome, and reason."""

    def test_a_result_with_notes_gives_each_line_as_a_reason(self) -> None:
        root = self.tmp / "Album"
        result = TrackResult(
            root / "CD1" / "01 A.mp3",
            Outcome.LOW_CONFIDENCE,
            ("median confidence 0.20",),
            unaligned=1,
        )
        entry = sy_record.entry(result.audio, root, result)
        self.assertEqual(entry["path"], "CD1/01 A.mp3")
        self.assertEqual(entry["outcome"], Outcome.LOW_CONFIDENCE.value)
        reasons = entry["reason"]
        assert isinstance(reasons, list)  # narrows: a reached track's reasons
        self.assertEqual(reasons[0], {"line": "median confidence 0.20"})
        self.assertEqual(len(reasons), 2)

    def test_an_entry_not_reached_has_null_outcome_and_reason(self) -> None:
        root = self.tmp / "Album"
        entry = sy_record.entry(root / "01 A.mp3", root, None)
        self.assertEqual(entry, {"path": "01 A.mp3", "outcome": None, "reason": None})


class SkipCoalescingAndTranscriptTest(RecordCase):
    """Instant skips coalesce record writes; NOT_SUNG transcripts are not retained in RAM."""

    def test_skip_outcomes_coalesce_writes_and_flush_on_exit(self) -> None:
        # Mark both tracks already timed so every planned track is an instant SKIP_TIMED.
        for track in self.audio:
            track.with_suffix(".lrc").write_text(
                "[00:00.50] la la\n", encoding="utf-8", newline="\n"
            )
        real = sy_record.replace_atomically
        writes: list[Path] = []

        def spy_write(target: Path, data: bytes) -> None:
            writes.append(target)
            real(target, data)

        with mock.patch.object(sy_record, "replace_atomically", spy_write):
            code, out = self.run_sync()
        self.assertEqual(code, 0, out)
        # 1 initial plan write + 1 final flush on exit (not 1 + N per skip).
        self.assertEqual(len(writes), 2)
        self.assertEqual(
            [each["outcome"] for each in self.entries()],
            [Outcome.SKIP_TIMED.value, Outcome.SKIP_TIMED.value],
        )

    def test_skip_coalescing_flushes_on_ctrl_c(self) -> None:
        # Track 1 is SKIP_TIMED (coalesced); track 2 raises KeyboardInterrupt.
        self.audio[0].with_suffix(".lrc").write_text(
            "[00:00.50] la la\n", encoding="utf-8", newline="\n"
        )
        code, _out = self.run_sync(self.stopping_child())
        self.assertEqual(code, EXIT_INTERRUPTED)
        self.assertEqual(
            [each["outcome"] for each in self.entries()],
            [Outcome.SKIP_TIMED.value, None],
        )

    def test_log_flush_triggers_on_count_interval_and_non_skip(self) -> None:
        record_file = self.tmp / "coalesce-record.json"
        tracks = [self.album / f"0{i} T.mp3" for i in range(1, 5)]
        entries = [sy_record.entry(t, self.album, None) for t in tracks]
        log = sy_record.Log(record_file, self.album, entries)
        writes: list[int] = []
        with (
            mock.patch.object(log, "write", side_effect=lambda: writes.append(1)),
            mock.patch.object(sy_record, "SKIP_FLUSH_COUNT", 2),
            mock.patch.object(sy_record, "SKIP_FLUSH_INTERVAL_S", 10.0),
        ):
            # First skip buffers without writing.
            log.add(TrackResult(tracks[0], Outcome.SKIP_TIMED))
            self.assertEqual(len(writes), 0)
            # Second skip hits SKIP_FLUSH_COUNT=2 and flushes.
            log.add(TrackResult(tracks[1], Outcome.SKIP_TIMED))
            self.assertEqual(len(writes), 1)
            # No-op flush when not dirty.
            log.flush()
            self.assertEqual(len(writes), 1)
            # Non-skip outcome flushes immediately.
            log.add(TrackResult(tracks[2], Outcome.TIMED))
            self.assertEqual(len(writes), 2)
            # Interval flush on skip when clock advanced past SKIP_FLUSH_INTERVAL_S.
            log._last_write -= 20.0
            log.add(TrackResult(tracks[3], Outcome.SKIP_TIMED))
            self.assertEqual(len(writes), 3)

    def test_not_sung_transcript_cleared_from_results_after_recording(self) -> None:
        from sy_heard_dir import Keeper, Kept
        from sy_types import Action, Planned

        seen_transcripts: list[str | None] = []
        planned = Planned(self.audio[0], Action.TIME, LINES)
        unsung = TrackResult(
            self.audio[0],
            Outcome.NOT_SUNG,
            transcript="big heard transcript " * 100,
        )
        kept = Kept(sy_by_hand.Recorder(None, ()), Keeper(None, ()), None)
        orig_record = Kept.record

        def spy_record(self_kept: Kept, p: Planned, r: TrackResult) -> TrackResult:
            seen_transcripts.append(r.transcript)
            return orig_record(self_kept, p, r)

        opts = sy_modes.Options(
            mode="run",
            path=self.album,
            extensions=frozenset({"mp3"}),
            embed=False,
            overwrite=False,
            dry_run=False,
            model_dir=self.models,
            whisper_model_dir=self.whisper,
        )
        label = sy_modes.Label("0.8.0", "1.0", "2.0")
        whisper = sy_modes.Whisper(Path("/usr/bin/whisper-cli"), self.whisper)
        out = io.StringIO()
        with (
            mock.patch.object(sy_modes, "time_or_skip", return_value=unsung),
            mock.patch.object(Kept, "record", spy_record),
            contextlib.redirect_stdout(out),
        ):
            results, interrupted = sy_modes._time_each(
                (planned,), opts, label, self.seams(), self.album, kept, whisper
            )
        self.assertFalse(interrupted)
        self.assertEqual(seen_transcripts, [unsung.transcript])
        self.assertIsNone(results[0].transcript)
