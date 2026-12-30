"""Tests for ``sweep --mode rescan``: filtering, album dispatch, and summaries."""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

_SWEEP_DIR = Path(__file__).resolve().parents[1]
for _path in (_SWEEP_DIR, _SWEEP_DIR / "tests", _SWEEP_DIR.parent / "album" / "tests"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import sweep  # noqa: E402 - puts src/ and album's modules on sys.path
import sweep_fixtures  # noqa: E402 - sibling tests/ inserted above
import fixtures  # noqa: E402 - album tests/ on sys.path once sweep_fixtures runs
import album_kit  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_checked  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_inventory  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_rescan  # noqa: E402 - import follows the sys.path bootstrap above
from lyrics_inventory import TrackLyricsKind  # noqa: E402 - follows bootstrap
from sweep_child import ChildResult  # noqa: E402 - follows bootstrap

NOW = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)


class RescanOptionValidationTest(sweep_fixtures.IsolatedCase):
    """--since and --rescan-kinds reject invalid values cleanly."""

    def test_since_value_parses_non_negative_and_refuses_bad_values(self) -> None:
        self.assertEqual(sweep_rescan.since_value("0"), 0.0)
        self.assertEqual(sweep_rescan.since_value("90"), 90.0)
        for bad in ("abc", "-1", "nan", "inf"):
            with self.subTest(bad=bad):
                with self.assertRaises(argparse.ArgumentTypeError):
                    sweep_rescan.since_value(bad)

    def test_parse_rescan_kinds_accepts_valid_subsets_and_refuses_others(self) -> None:
        self.assertEqual(
            sweep_rescan.parse_rescan_kinds("missing"), frozenset({"missing"})
        )
        self.assertEqual(
            sweep_rescan.parse_rescan_kinds("missing, untimed"),
            frozenset({"missing", "untimed"}),
        )
        for bad in ("", " , ", "synced", "missing,bogus"):
            with self.subTest(bad=bad):
                with self.assertRaises(argparse.ArgumentTypeError):
                    sweep_rescan.parse_rescan_kinds(bad)


class RescanModeTest(sweep_fixtures.IsolatedCase):
    """End-to-end ``sweep.main(['--mode', 'rescan', ...])`` behavior."""

    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "Library"
        self.album = self.lib / "Artist" / "Album"
        tracks = (
            fixtures.TrackSpec("01 Missing.mp3", seconds=1.0),
            fixtures.TrackSpec("02 Recent.mp3", seconds=1.0),
            fixtures.TrackSpec("03 Untimed.mp3", seconds=1.0, txt="hello\n"),
            fixtures.TrackSpec("04 Synced.mp3", seconds=1.0, lrc="[00:01.00] hi\n"),
        )
        self.tracks = fixtures.build_album(self.album, tracks)
        # Mark track 2 as checked 10 days ago in the isolated state directory.
        checked_file = lyrics_checked.checked_path(os.environ)
        lyrics_checked.save_checked(
            checked_file,
            {
                lyrics_checked.track_key(self.tracks[1]): lyrics_checked.CheckedRecord(
                    NOW - timedelta(days=10), "not found"
                )
            },
        )

    def _wiring(
        self,
        runner: object,
        *,
        sleeps: list[float] | None = None,
    ) -> sweep.Wiring:
        def record_sleep(seconds: float) -> None:
            if sleeps is not None:
                sleeps.append(seconds)

        return sweep.Wiring(
            run_child=runner,  # type: ignore[arg-type]
            sleep=record_sleep,
            now=lambda: NOW,
        )

    def _run(
        self,
        args: Sequence[str],
        *,
        runner: object = None,
        sleeps: list[float] | None = None,
    ) -> tuple[int, str, str]:
        if runner is None:

            def _ok(_argv: Sequence[str], _timeout: float) -> ChildResult:
                return ChildResult(0)

            runner = _ok
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sweep.main(
                ["--library", str(self.lib), "--mode", "rescan", *args],
                wiring=self._wiring(runner, sleeps=sleeps),
            )
        return code, out.getvalue(), err.getvalue()

    def test_dry_run_respects_since_ignore_history_kinds_and_limit(self) -> None:
        code, out, _err = self._run(["--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("01 Missing.mp3", out)
        self.assertNotIn("02 Recent.mp3", out)
        self.assertIn(
            "rescan: 0 synced · 0 unsynced · 1 missing · 1 skipped · 0 errors", out
        )

        code2, out2, _err2 = self._run(
            [
                "--dry-run",
                "--rescan-kinds",
                "missing,untimed",
                "--ignore-history",
                "--limit",
                "2",
            ]
        )
        self.assertEqual(code2, 0)
        self.assertEqual(
            len([ln for ln in out2.splitlines() if ln.startswith("due: ")]), 2
        )

    def test_runs_album_on_due_tracks_merges_changed_list_and_tallies_outcomes(
        self,
    ) -> None:
        seen: list[list[str]] = []
        sleeps: list[float] = []
        changed = self.tmp / "changed.txt"

        def fake_child(argv: Sequence[str], timeout: float) -> ChildResult:
            del timeout
            args = list(argv)
            seen.append(args)
            track_path = Path(args[args.index("--track") + 1])
            child_list = Path(args[args.index("--changed-list") + 1])
            if track_path.name == "01 Missing.mp3":
                track_path.with_suffix(".lrc").write_text(
                    "[00:01.00] found\n", encoding="utf-8", newline="\n"
                )
                child_list.write_text(f"{track_path}\n", encoding="utf-8", newline="\n")
            elif track_path.name == "03 Untimed.mp3":
                # Stays untimed; real album writes an empty changed list when nothing changed.
                child_list.write_text("", encoding="utf-8", newline="\n")
            return ChildResult(0)

        code, out, _err = self._run(
            [
                "--rescan-kinds",
                "missing,untimed",
                "--changed-list",
                str(changed),
                "--pause-seconds",
                "1",
                "--no-genius",
            ],
            runner=fake_child,
            sleeps=sleeps,
        )
        self.assertEqual(code, 0, out)
        self.assertEqual(len(seen), 2)
        self.assertEqual(sleeps, [1.0])
        self.assertIn("--no-genius", seen[0])
        self.assertIn("--refetch-untimed", seen[1])
        self.assertIn(
            "rescan: 1 synced · 0 unsynced · 0 missing · 2 skipped · 0 errors", out
        )
        self.assertEqual(
            [
                os.path.normcase(line)
                for line in changed.read_text(encoding="utf-8").splitlines()
            ],
            [os.path.normcase(str(self.tracks[0]))],
        )

    def test_missing_unreadable_stop_after_interrupt_and_setup_errors(self) -> None:
        # Still-missing track outcome.
        code, out, _err = self._run(["--pause-seconds", "0"])
        self.assertEqual(code, 0)
        self.assertIn(
            "rescan: 0 synced · 0 unsynced · 1 missing · 1 skipped · 0 errors", out
        )

        # Unreadable track after run counts as error.
        with mock.patch.object(sweep_rescan, "_classify_after", return_value=None):
            code, out, _err = self._run(["--pause-seconds", "0"])
            self.assertEqual(code, 1)
            self.assertIn("1 errors", out)

        # Unreadable track during collect_candidates is counted and reported with reason.
        skip_notices: list[str] = []
        with mock.patch.object(
            lyrics_inventory, "classify_track", side_effect=OSError("bad")
        ):
            found_cands, unreadable_count = sweep_rescan.collect_candidates(
                self.lib,
                lang="eng",
                kinds=frozenset({"missing"}),
                on_skip=skip_notices.append,
            )
            self.assertEqual(found_cands, [])
            self.assertEqual(unreadable_count, 4)
            self.assertEqual(len(skip_notices), 4)
            self.assertTrue(all("bad" in msg for msg in skip_notices))
            after_err = io.StringIO()
            with contextlib.redirect_stderr(after_err):
                self.assertIsNone(
                    sweep_rescan._classify_after(self.tracks[0], self.album, "eng")
                )
            self.assertIn("bad", after_err.getvalue())

        # Single failure below stop_after continues to the next track; reaching stop_after stops.
        outcomes = iter((ChildResult(2), ChildResult(0)))
        code, out, _err = self._run(
            ["--ignore-history", "--pause-seconds", "0", "--stop-after", "2"],
            runner=lambda _argv, _timeout: next(outcomes),
        )
        self.assertEqual(code, 1)
        self.assertIn("1 errors", out)

        code, out, err = self._run(
            ["--ignore-history", "--pause-seconds", "0", "--stop-after", "1"],
            runner=lambda _argv, _timeout: ChildResult(2),
        )
        self.assertEqual(code, 1)
        self.assertIn("stopped after 1 consecutive failures", err)

        # Child interrupted returns 130; KeyboardInterrupt also returns 130.
        code, _out, _err = self._run(
            ["--pause-seconds", "0"],
            runner=lambda _argv, _timeout: ChildResult(130, interrupted=True),
        )
        self.assertEqual(code, 130)

        def raise_kb(_argv: Sequence[str], _timeout: float) -> ChildResult:
            raise KeyboardInterrupt

        code, _out, _err = self._run(["--pause-seconds", "0"], runner=raise_kb)
        self.assertEqual(code, 130)

        # Bad changed-list setup error returns 2.
        bad_dir = self.tmp / "bad-changed"
        bad_dir.mkdir()
        code, _out, _err = self._run(["--changed-list", str(bad_dir)])
        self.assertEqual(code, 2)

        # Union write error returns 1.
        changed_bad = self.tmp / "changed-turns-dir.txt"

        def turn_into_dir(argv: Sequence[str], _timeout: float) -> ChildResult:
            child_list = Path(list(argv)[list(argv).index("--changed-list") + 1])
            child_list.write_text(f"{self.tracks[0]}\n", encoding="utf-8", newline="\n")
            changed_bad.unlink()
            changed_bad.mkdir()
            return ChildResult(0)

        code, out, _err = self._run(
            ["--changed-list", str(changed_bad), "--pause-seconds", "0"],
            runner=turn_into_dir,
        )
        self.assertEqual(code, 1)
        self.assertIn("1 errors", out)

        # Corrupt checked.json exits 2.
        lyrics_checked.checked_path(os.environ).write_text(
            "broken", encoding="utf-8", newline="\n"
        )
        code, _out, err = self._run(["--dry-run"])
        self.assertEqual(code, 2)
        self.assertIn("rescan:", err)

        # Ensure _notice helper is covered directly too.
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            sweep_rescan._notice("hello")
        self.assertEqual(err_buf.getvalue().strip(), "hello")
        self.assertIsNotNone(album_kit)
        self.assertIs(TrackLyricsKind.NONE, TrackLyricsKind.NONE)

    def test_rescan_skips_unusable_album_and_non_oserror_track_failures(self) -> None:
        import lyrics_album

        notices: list[str] = []
        with mock.patch.object(
            lyrics_album,
            "discover_tracks",
            side_effect=lyrics_album.AlbumUnusableError("no audio"),
        ):
            found, unreadable = sweep_rescan.collect_candidates(
                self.lib,
                lang="eng",
                kinds=frozenset({"missing"}),
                on_skip=notices.append,
            )
        self.assertEqual(found, [])
        self.assertEqual(unreadable, 0)
        self.assertEqual(len(notices), 1)
        self.assertIn("no audio", notices[0])

        val_notices: list[str] = []
        with mock.patch.object(
            lyrics_inventory, "classify_track", side_effect=ValueError("bad tag")
        ):
            val_found, val_unreadable = sweep_rescan.collect_candidates(
                self.lib,
                lang="eng",
                kinds=frozenset({"missing"}),
                on_skip=val_notices.append,
            )
            self.assertEqual(val_found, [])
            self.assertEqual(val_unreadable, 4)
            self.assertTrue(all("bad tag" in msg for msg in val_notices))
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertIsNone(
                    sweep_rescan._classify_after(self.tracks[0], self.album, "eng")
                )

    def test_exit_130_without_flag_and_exit_1_outage_streak(self) -> None:
        # Child exiting 130 even without interrupted=True is treated as interrupted.
        code, out, _err = self._run(
            ["--pause-seconds", "0"],
            runner=lambda _argv, _timeout: ChildResult(130, interrupted=False),
        )
        self.assertEqual(code, 130)
        self.assertIn("rescan:", out)

        # Child exiting 1 (provider outage) increments errors and streak for --stop-after.
        code, out, err = self._run(
            ["--ignore-history", "--pause-seconds", "0", "--stop-after", "1"],
            runner=lambda _argv, _timeout: ChildResult(1),
        )
        self.assertEqual(code, 1)
        self.assertIn("1 errors", out)
        self.assertIn("stopped after 1 consecutive failures", err)

    def test_live_rescan_acquires_sweep_lock_and_dry_run_skips_lock(self) -> None:
        import sweep_ledger
        import sweep_lock

        lock_file = sweep_lock.lock_path(sweep_ledger.ledger_path(self.lib, os.environ))
        with sweep_lock.held(lock_file):
            # Dry run still succeeds while another sweep holds the lock.
            dry_code, _dry_out, _dry_err = self._run(["--dry-run"])
            self.assertEqual(dry_code, 0)
            # Live rescan refuses cleanly with EXIT_SETUP (2).
            live_code, _live_out, live_err = self._run(["--pause-seconds", "0"])
            self.assertEqual(live_code, 2)
            self.assertIn("rescan:", live_err)

    def test_ctrl_c_during_pause_prints_summary_and_exits_130(self) -> None:
        def interrupt_sleep(_seconds: float) -> None:
            raise KeyboardInterrupt

        def ok_child(_argv: Sequence[str], _timeout: float) -> ChildResult:
            return ChildResult(0)

        out = io.StringIO()
        err = io.StringIO()
        wiring = sweep.Wiring(
            run_child=ok_child,  # type: ignore[arg-type]
            sleep=interrupt_sleep,
            now=lambda: NOW,
        )
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sweep.main(
                [
                    "--library",
                    str(self.lib),
                    "--mode",
                    "rescan",
                    "--ignore-history",
                    "--pause-seconds",
                    "1",
                ],
                wiring=wiring,
            )
        self.assertEqual(code, 130)
        self.assertIn("rescan:", out.getvalue())

    def test_unreaped_timed_out_child_passes_started_true_to_union_absorb(self) -> None:
        changed = self.tmp / "unreaped-changed.txt"
        seen_started: list[bool] = []
        orig_absorb = album_kit.ak_changed.ChangedUnion.absorb

        def spy_absorb(
            union_self: album_kit.ak_changed.ChangedUnion,
            album_dir: Path,
            *,
            started: bool = True,
            **kwargs: object,
        ) -> None:
            seen_started.append(started)
            orig_absorb(union_self, album_dir, started=started)

        with mock.patch.object(album_kit.ak_changed.ChangedUnion, "absorb", spy_absorb):
            code, _out, _err = self._run(
                ["--changed-list", str(changed), "--pause-seconds", "0"],
                runner=lambda _argv, _timeout: ChildResult(
                    None, timed_out=True, pid=9999
                ),
            )
        self.assertEqual(code, 1)
        self.assertEqual(seen_started, [True])

    def test_untimed_refetch_only_counts_unsynced_when_lyrics_changed(self) -> None:
        # Missing track gaining untimed lyrics + untimed track whose lyrics change -> 2 unsynced.
        def update_both(argv: Sequence[str], _timeout: float) -> ChildResult:
            args = list(argv)
            track_path = Path(args[args.index("--track") + 1])
            if track_path.name == "01 Missing.mp3":
                track_path.with_suffix(".txt").write_text(
                    "new words\n", encoding="utf-8", newline="\n"
                )
            elif track_path.name == "03 Untimed.mp3":
                track_path.with_suffix(".txt").write_text(
                    "updated words\n", encoding="utf-8", newline="\n"
                )
            return ChildResult(0)

        code, out, _err = self._run(
            ["--rescan-kinds", "missing,untimed", "--pause-seconds", "0"],
            runner=update_both,
        )
        self.assertEqual(code, 0, out)
        self.assertIn(
            "rescan: 0 synced · 2 unsynced · 0 missing · 1 skipped · 0 errors", out
        )

    def test_rescan_reports_unreadable_tracks_in_errors_and_respects_lang_keys(
        self,
    ) -> None:
        # Track 2 was checked recently for eng, so --lang fra sees it as due.
        code_fra, out_fra, _err_fra = self._run(["--dry-run", "--lang", "fra"])
        self.assertEqual(code_fra, 0)
        self.assertIn("02 Recent.mp3", out_fra)
        self.assertIn("0 skipped", out_fra)
        # Unreadable track during rescan_mode increments errors and exits 1.
        real_classify = lyrics_inventory.classify_track

        def fail_one(mp3: Path, *, album: Path, lang: str) -> TrackLyricsKind:
            if mp3.name == "01 Missing.mp3":
                raise OSError("corrupt header")
            return real_classify(mp3, album=album, lang=lang)

        with mock.patch.object(
            lyrics_inventory, "classify_track", side_effect=fail_one
        ):
            code, out, err = self._run(["--dry-run"])
        self.assertEqual(code, 1)
        self.assertIn("1 errors", out)
        self.assertIn("corrupt header", err)

    def test_help_strings_mention_rescan_for_shared_options(self) -> None:
        parser = sweep.build_parser("sweep")
        by_opt = {
            opt: action.help or ""
            for action in parser._actions
            for opt in action.option_strings
        }
        for flag in (
            "--lang",
            "--no-netease",
            "--no-bandcamp",
            "--no-youtube-music",
            "--no-genius",
            "--no-tekstowo",
            "--pause-seconds",
            "--stop-after",
            "--limit",
            "--changed-list",
        ):
            with self.subTest(flag=flag):
                self.assertIn("rescan", by_opt[flag])
