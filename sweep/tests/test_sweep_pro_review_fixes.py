"""Regression tests for Round 1 Pro Review fixes in `sweep/`."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SWEEP_TESTS = Path(__file__).resolve().parent
_SWEEP_SRC = _SWEEP_TESTS.parent / "src"
for _entry in (str(_SWEEP_TESTS), str(_SWEEP_SRC)):
    if _entry not in sys.path:  # pragma: no cover - import bootstrap
        sys.path.insert(0, _entry)

import sweep_expand  # noqa: E402
import sweep_expand_align as ea  # noqa: E402
import sweep_expand_text as et  # noqa: E402
import sweep_fixtures  # noqa: E402
import sweep_genius_lists as gl  # noqa: E402
import sweep_hear_format as hf  # noqa: E402
import sweep_hear_report as hr  # noqa: E402
import sweep_hear_tally as ht  # noqa: E402
import sweep_repeat_tally as rt  # noqa: E402
import sweep_silence  # noqa: E402
import sweep_survey  # noqa: E402
from lyrics_hearing_log import HeardKind, HeardVerdict, HearingRecord  # noqa: E402
from sweep_repeat_survey import LibrarySpellings  # noqa: E402
from sweep_strata import Strata, StrataGroup, StrataRow  # noqa: E402


class SweepProReviewFixesTest(sweep_fixtures.IsolatedCase):
    """Targeted regression tests for sweep Round 1 Pro Review findings."""

    def test_heard_sequence_caps_lines_and_words(self) -> None:
        too_many_lines = [
            f"alpha beta gamma delta {i}" for i in range(ea.MAX_MATCHABLE_LINES + 1)
        ]
        with self.assertRaises(ea.AlignmentTooLargeError):
            ea.heard_sequence(too_many_lines, "alpha beta gamma delta 0")

        too_many_words = "word " * (ea.MAX_TRANSCRIPT_WORDS + 1)
        with self.assertRaises(ea.AlignmentTooLargeError):
            ea.heard_sequence(["alpha beta gamma delta"], too_many_words)

        exp = et.expand_text(too_many_lines, "alpha beta gamma delta 0")
        self.assertTrue(exp.too_large)
        self.assertEqual(exp.copies, 0)
        self.assertEqual(exp.lines, tuple(too_many_lines))

    def test_expand_walk_passes_over_too_large_track(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track = root / "Artist" / "Album" / "01.mp3"
            track.parent.mkdir(parents=True)
            track.write_bytes(b"")
            lrc = track.with_suffix(".lrc")
            body = "".join(
                f"[00:01.00] alpha beta gamma delta {i}\n"
                for i in range(ea.MAX_MATCHABLE_LINES + 1)
            )
            lrc.write_text(
                f"[by:machine timed]\n{body}", encoding="utf-8", newline="\n"
            )
            rec = HearingRecord(
                path=str(track),
                model="m",
                kind=HeardKind.MACHINE_TIMED,
                verdict=HeardVerdict.SUNG,
                share=0.9,
                pairs=10,
                fingerprint=sweep_expand.text_fingerprint(
                    sweep_expand.machine_text(track) or ""
                ),
                transcript="alpha beta gamma delta 0",
            )
            walk = sweep_expand.Walk(
                run_child=mock.Mock(),
                library=LibrarySpellings(root.resolve(), root.resolve()),
                records={track.resolve(): rec},
                out=root / "out",
                threshold=0.75,
                preview=True,
                env={},
            )
            walk.visit(1, str(track.resolve()))
            self.assertEqual(len(walk.ends), 1)
            self.assertEqual(walk.ends[0].end, sweep_expand.End.PASSED)
            self.assertEqual(walk.ends[0].detail, sweep_expand.TOO_LARGE)

    def test_repeat_tally_escapes_control_chars_in_model(self) -> None:
        tally = rt.RepeatTally(model="bad\x1b[31mmodel", multiple=1.5)
        summary = rt.format_summary(tally)
        self.assertIn("model: bad\\x1b[31mmodel\n", summary)

    def test_index_hearings_keeps_first_duplicate_and_reports_count(self) -> None:
        row = StrataRow("/lib/A/B/01.mp3", StrataGroup.WITHHELD, "A/B")
        r1 = HearingRecord(
            path=row.path,
            model="m",
            kind=HeardKind.UNTIMED,
            verdict=HeardVerdict.SUNG,
            share=0.9,
            pairs=10,
            fingerprint="f1",
            transcript="first",
        )
        r2 = HearingRecord(
            path=row.path,
            model="m",
            kind=HeardKind.UNTIMED,
            verdict=HeardVerdict.NOT_SUNG,
            share=0.1,
            pairs=10,
            fingerprint="f2",
            transcript="second",
        )
        hearings = ht.index_hearings([r1, r2], [row])
        self.assertEqual(hearings.duplicates, 1)
        self.assertEqual(hearings.by_key[(row.path, "m")].transcript, "first")

        report = ht.HearReport(
            seed=1,
            models=("m", None),
            tallies={},
            estimate=None,
            left_out={},
            genres={},
            untested=0,
            unread=0,
            outside=0,
            problems=(),
            comparison=None,
            duplicates=2,
        )
        self.assertIn("duplicate hearing records ignored:", hf.format_report(report))

    def test_hear_report_reroot_path_normalizes_spelled_library(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            spelled = root / "alias"
            resolved = root / "real"
            spellings = LibrarySpellings(resolved=resolved, spelled=spelled)
            raw = str(spelled / "Artist" / "Album" / "01.mp3")
            self.assertEqual(
                hr._reroot_path(raw, spellings),
                str(resolved / "Artist" / "Album" / "01.mp3"),
            )
            outside = str(root / "other" / "01.mp3")
            self.assertEqual(hr._reroot_path(outside, spellings), outside)

            album = resolved / "Artist" / "Album"
            album.mkdir(parents=True)
            track = album / "01.mp3"
            track.write_bytes(b"")
            strata = Strata(
                1,
                (
                    StrataRow(
                        str(spelled / "Artist" / "Album" / "01.mp3"),
                        StrataGroup.WITHHELD,
                        "Artist/Album",
                    ),
                ),
            )
            self.assertIsNone(hr.outside_row(strata, resolved, spellings=spellings))

    def test_read_has_it_rejects_carriage_return(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "has-it.tsv"
            header = b"track\tgenius url\tgenius title\tgenius artist"
            p.write_bytes(header + b"\r\n")
            with self.assertRaisesRegex(gl.HasItError, "header"):
                gl.read_has_it(p)
            p.write_bytes(
                header
                + b"\n"
                + f"{os.path.abspath('/a/b.mp3')}\tu\tt\ta\r\n".encode("utf-8")
            )
            with self.assertRaisesRegex(gl.HasItError, "carriage return"):
                gl.read_has_it(p)

    def test_open_list_closes_handle_if_header_write_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "silence.tsv"
            fake_out = mock.MagicMock()
            fake_out.write.side_effect = OSError("disk full")
            with (
                mock.patch.object(sweep_silence, "_new_list", return_value=99),
                mock.patch.object(sweep_silence.os, "fdopen", return_value=fake_out),
                self.assertRaises(OSError),
            ):
                sweep_silence.open_list(target, None)
            fake_out.close.assert_called_once()

    def test_resume_command_quotes_for_windows_and_posix(self) -> None:
        import ak_summary

        lib = Path("C:/My Music")
        out = Path("C:/out/list.tsv")
        with mock.patch.object(ak_summary.os, "name", "nt"):
            cmd = sweep_silence.resume_command(["lyricsmith", "sweep"], lib, out)
            self.assertIn(f'"{lib}"', cmd)
        with mock.patch.object(ak_summary.os, "name", "posix"):
            cmd = sweep_silence.resume_command(["lyricsmith", "sweep"], lib, out)
            self.assertIn(f"'{lib}'", cmd)

    def test_linked_albums_skips_regular_files_and_does_not_iterdir_linked_artist(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp)
            note = lib / "note.txt"
            note.write_text("hi", encoding="utf-8", newline="\n")
            linked_file = lib / "linked_file.txt"
            linked_file.write_text("hi", encoding="utf-8", newline="\n")
            artist = lib / "Linked"
            artist.mkdir()
            with (
                mock.patch.object(
                    sweep_survey,
                    "is_link_or_junction",
                    side_effect=lambda p: p in (artist, linked_file),
                ),
                mock.patch.object(
                    sweep_survey,
                    "_dir_entries",
                    wraps=sweep_survey._dir_entries,
                ) as m_entries,
            ):
                dropped = sweep_survey._linked_albums(lib)
            self.assertEqual(dropped, ["Linked"])
            # _dir_entries was called only on lib, never on the linked artist dir.
            m_entries.assert_called_once_with(lib)

    def test_linked_albums_handles_permission_error_on_is_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp)
            artist = lib / "Artist"
            album = artist / "Album"
            album.mkdir(parents=True)
            with mock.patch.object(
                Path, "is_dir", side_effect=PermissionError("denied")
            ):
                self.assertEqual(sweep_survey._linked_albums(lib), [])

    def test_report_commands_quote_for_windows_and_posix(self) -> None:
        import ak_summary
        import sweep_report
        from sweep_run import SweepOptions

        lib = Path("C:/My Music")
        album = lib / "Artist" / "My Album"
        options = SweepOptions(
            lang="eng",
            offline=False,
            pause_s=0.0,
            stop_after=3,
            limit=None,
            restart=False,
        )
        with mock.patch.object(ak_summary.os, "name", "nt"):
            undo_cmd = sweep_report.undo_command(["lyricsmith", "album"], album, "r1")
            resume_cmd = sweep_report.resume_command(
                ["lyricsmith", "sweep"], lib, options
            )
            self.assertIn(f'"{album}"', undo_cmd)
            self.assertIn(f'"{lib}"', resume_cmd)
        with mock.patch.object(ak_summary.os, "name", "posix"):
            undo_cmd = sweep_report.undo_command(["lyricsmith", "album"], album, "r1")
            resume_cmd = sweep_report.resume_command(
                ["lyricsmith", "sweep"], lib, options
            )
            self.assertIn(f"'{album}'", undo_cmd)
            self.assertIn(f"'{lib}'", resume_cmd)

    def test_has_it_row_rejects_carriage_return(self) -> None:
        with self.assertRaisesRegex(gl.HasItError, "carriage return"):
            gl._parsed_has_it_row(
                "/a/01.mp3\thttps://example.invalid\tTitle\tArtist\r",
                2,
                Path("has_it.tsv"),
            )


if __name__ == "__main__":  # pragma: no cover - direct runner
    unittest.main()
