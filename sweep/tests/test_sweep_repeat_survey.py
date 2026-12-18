"""``sweep --mode repeat-survey`` end to end: a hearing log and a library in, a list out.

`main` runs over an invented library of machine-timed tracks and a hearing log holding,
for each, what sync's hearing would have kept: transcripts of each length against the
text, a record of each passed-over kind (a changed text, a missing track, one outside
the library or reached through a link, an unreadable text, a text no longer
machine-timed, a text of no words) and one of each kind never considered (another
kind, another model, not judged sung, no transcript kept). The list, the summary's
exact counts and its ratio histogram are checked, and that nothing but ``--out`` is
written. Every name and word here is invented.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402, F401 - import follows the sys.path bootstrap above
import hear_fixtures as hf  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_files  # noqa: E402 - import follows the sys.path bootstrap above
import repeat_fixtures as rf  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_fixtures as sf  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_repeat_survey as rs  # noqa: E402 - import follows the sys.path bootstrap
from lyrics_hearing_log import (  # noqa: E402 - bootstrap
    HeardKind,
    HeardVerdict,
    HearingRecord,
)

_SUNG_TWICE = 2 * rf.SONG_WORDS
#: 48 of 30 words: exactly the default multiple, 1.6.
_AT_MULTIPLE = 48
_JUST_UNDER = 47
_LONGER = 50


class SurveyCase(rf.RepeatCase):
    """A library and a hearing log holding every case the survey tells apart."""

    def setUp(self) -> None:
        """Write the tracks and their hearings."""
        super().setUp()
        album = self.album
        self.tracks: dict[str, Path] = {}
        measured = (
            ("01.mp3", "ka", _SUNG_TWICE),
            ("02.mp3", "lo", _AT_MULTIPLE),
            ("03.mp3", "mi", _JUST_UNDER),
            ("04.mp3", "na", rf.SONG_WORDS),
            ("05.mp3", "pe", _LONGER),
        )
        records = []
        for name, prefix, count in measured:
            text = hf.song(prefix)
            track = rf.machine_track(album, name, text)
            self.tracks[name] = track
            records.append(rf.heard(track, text, rf.words(prefix, count)))
        records += self._passed_over(album)
        records += self._not_considered(album)
        hf.log(self.log, *records)

    def _passed_over(self, album: Path) -> list[HearingRecord]:
        """One record of each reason a considered record is passed over."""
        long_heard = rf.words("zo", _SUNG_TWICE)
        changed = rf.machine_track(album, "06.mp3", hf.song("ti"))
        missing = album / "08.mp3"
        elsewhere = self.tmp / "elsewhere"
        outside = rf.machine_track(elsewhere / "Away", "09.mp3", hf.song("zo"))
        linked_target = self.tmp / "linked-target"
        linked = rf.machine_track(linked_target / "Album", "10.mp3", hf.song("zo"))
        (self.library / "Linked Artist").symlink_to(
            linked_target, target_is_directory=True
        )
        through_link = self.library / "Linked Artist" / "Album" / linked.name
        unreadable = sf.add_track(album, "11.mp3")
        unreadable.with_suffix(".lrc").write_bytes(
            rf.MACHINE_LABEL.encode() + b"[00:01.00]" + sf.NOT_UTF8
        )
        provider = sf.add_track(album, "12.mp3", lrc=hf.lrc_of(hf.song("zo")))
        no_words = rf.machine_track(album, "13.mp3", "123 456\n789\n")
        return [
            rf.heard(changed, hf.song("old"), long_heard),
            rf.heard(missing, hf.song("zo"), long_heard),
            rf.heard(outside, hf.song("zo"), long_heard),
            rf.heard(through_link, hf.song("zo"), long_heard),
            rf.heard(unreadable, hf.song("zo"), long_heard),
            rf.heard(provider, hf.song("zo"), long_heard),
            rf.heard(no_words, "123 456\n789\n", long_heard),
        ]

    def _not_considered(self, album: Path) -> list[HearingRecord]:
        """One record of each kind the survey never considers."""
        long_heard = rf.words("na", 3 * rf.SONG_WORDS)
        text = hf.song("na")
        names = ("14.mp3", "15.mp3", "16.mp3", "17.mp3")
        tracks = [rf.machine_track(album, name, text) for name in names]
        return [
            rf.heard(tracks[0], text, long_heard, kind=HeardKind.PROVIDER_TIMED),
            # 04's own text, heard three times over by another model.
            rf.heard(self.tracks["04.mp3"], text, long_heard, model=hf.LARGE),
            rf.heard(tracks[1], text, long_heard, verdict=HeardVerdict.NOT_SUNG),
            rf.heard(tracks[2], text, long_heard, verdict=HeardVerdict.LITTLE_HEARD),
            rf.heard(tracks[3], text, ""),
        ]


class ListTest(SurveyCase):
    """What is listed, by the multiple, and the list's form."""

    def test_tracks_at_or_over_the_multiple_are_listed_in_path_order(self) -> None:
        result = self.survey()
        self.assertEqual(result.code, 0, result.stderr)
        expected = [str(self.tracks[name]) for name in ("01.mp3", "02.mp3", "05.mp3")]
        self.assertEqual(self.listed(), expected)

    def test_the_list_is_the_changed_list_format(self) -> None:
        self.survey()
        data = self.out.read_bytes()
        self.assertTrue(data.endswith(b"\n"))
        self.assertNotIn(b"\r", data)
        for line in self.listed():
            self.assertTrue(Path(line).is_absolute())

    def test_a_higher_multiple_lists_fewer(self) -> None:
        self.assertEqual(self.survey("--multiple", "2").code, 0)
        self.assertEqual(self.listed(), [str(self.tracks["01.mp3"])])

    def test_a_multiple_of_one_lists_every_track_heard_no_shorter(self) -> None:
        self.assertEqual(self.survey("--multiple", "1").code, 0)
        self.assertEqual(len(self.listed()), len(self.tracks))

    def test_the_default_multiple_is_the_named_constant(self) -> None:
        self.assertEqual(rs.REPEAT_MULTIPLE, 1.6)
        self.assertIn("multiple: 1.6", self.survey().stdout.splitlines())

    def test_no_track_listed_writes_an_empty_list(self) -> None:
        self.assertEqual(self.survey("--multiple", "9").code, 0)
        self.assertEqual(self.out.read_bytes(), b"")

    def test_the_list_replaces_an_earlier_one_whole(self) -> None:
        self.out.write_bytes(b"/an/earlier/list.mp3\n")
        self.survey()
        self.assertNotIn("/an/earlier/list.mp3", self.listed())


class SummaryTest(SurveyCase):
    """The summary's exact counts and histogram, and what it never prints."""

    def test_the_summary_counts_every_record_by_what_became_of_it(self) -> None:
        result = self.survey()
        self.assertEqual(
            result.stdout.splitlines(),
            [
                f"model: {hf.TURBO}",
                "multiple: 1.6",
                "records read: 17",
                "not considered, another kind: 1",
                "not considered, another model: 1",
                "not considered, not judged sung: 2",
                "not considered, no transcript kept: 1",
                "considered: 12",
                "passed over, path not lexically normal: 0",
                "passed over, outside the library: 1",
                "passed over, reached through a link: 1",
                "passed over, path a list cannot hold: 0",
                "passed over, track missing: 1",
                "passed over, text unreadable: 1",
                "passed over, no machine-timed text now: 1",
                "passed over, text changed since heard: 1",
                "passed over, text of no words: 1",
                "measured: 5",
                "ratio under 1.2: 1",
                "ratio 1.2 to 1.4: 0",
                "ratio 1.4 to 1.6: 1",
                "ratio 1.6 to 2.0: 2",
                "ratio 2.0 and over: 1",
                "listed: 3",
                "hearing files not read: 0",
            ],
        )

    def test_the_summary_prints_no_transcript_and_no_text(self) -> None:
        result = self.survey()
        for word in (*hf.song("ka").split(), *hf.song("zo").split()):
            self.assertNotIn(word.lower(), result.stdout.lower())
            self.assertNotIn(word.lower(), result.stderr.lower())
        self.assertNotIn(str(self.album), result.stdout)

    def test_a_log_file_that_cannot_be_read_is_said_and_counted(self) -> None:
        (self.log / ("0" * 64 + ".json")).write_bytes(b"{")
        result = self.survey()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertIn("hearing files not read: 1", result.stdout.splitlines())
        self.assertIn("--hearing-log: ", result.stderr)

    def test_nothing_but_the_list_is_written(self) -> None:
        before = _tree(self.tmp)
        self.assertEqual(self.survey().code, 0)
        self.assertEqual(_tree(self.tmp) - before, {self.out})
        self.assertEqual(before - _tree(self.tmp), set())


class FailureTest(SurveyCase):
    """What stops the survey with exit 2, and the list kept whole when it does."""

    def test_a_failed_replace_keeps_the_earlier_list_whole(self) -> None:
        self.out.write_bytes(b"/an/earlier/list.mp3\n")
        with mock.patch.object(
            lyrics_files.os, "replace", side_effect=OSError("refused")
        ):
            result = self.survey()
        self.assertEqual(result.code, 2)
        self.assertIn("could not write --out", result.stderr)
        self.assertEqual(self.listed(), ["/an/earlier/list.mp3"])
        self.assertEqual(sorted(self.out.parent.glob(f"*{self.out.name}*")), [self.out])

    def test_an_out_inside_the_library_is_refused(self) -> None:
        self.out = self.library / "repeats.txt"
        result = self.survey()
        self.assertEqual(result.code, 2)
        self.assertIn("--out is inside the library", result.stderr)
        self.assertFalse(self.out.exists())

    def test_a_hearing_log_that_is_not_a_folder_is_exit_2(self) -> None:
        self.log = self.tmp / "a-file"
        self.log.write_bytes(b"")
        result = self.survey()
        self.assertEqual(result.code, 2)
        self.assertIn("--hearing-log is not a folder", result.stderr)
        self.assertFalse(self.out.exists())

    def test_a_missing_hearing_log_is_exit_2(self) -> None:
        self.log = self.tmp / "no-such-log"
        self.assertEqual(self.survey().code, 2)

    def test_a_hearing_log_that_cannot_be_listed_is_exit_2(self) -> None:
        with mock.patch.object(rs, "list_hearings", side_effect=OSError("refused")):
            result = self.survey()
        self.assertEqual(result.code, 2)
        self.assertIn("cannot be read", result.stderr)
        self.assertFalse(self.out.exists())

    def test_a_library_that_is_not_a_folder_is_exit_2(self) -> None:
        self.library = self.tmp / "no-library"
        self.assertEqual(self.survey().code, 2)
        self.assertFalse(self.out.exists())


def _tree(root: Path) -> set[Path]:
    """Every path under *root*, links not followed."""
    found: set[Path] = set()
    for folder, dirs, files in os.walk(root):
        found.update(Path(folder) / name for name in (*dirs, *files))
    return found
