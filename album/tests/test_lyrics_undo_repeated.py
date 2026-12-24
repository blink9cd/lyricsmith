"""Undo of a run an older version made on a tag whose stamps repeat its lines past the cap.

That version read such a FLAC, M4A, OGG, or OPUS tag as its lines, so its backup holds
them written out, a stamp a line. The tag is now read as the text it is, and undo must
still know it as the one backed up: a track the old run never touched keeps its file,
byte for byte, and one it changed is restored as that version restored it. Each test
drives the entry point with its real wiring; every lyric is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent), str(_HERE.parent / "src")]

import album  # noqa: E402 - import follows the sys.path bootstrap above
import alt_fixtures as af  # noqa: E402 - import follows the sys.path bootstrap above
import cli_fakes  # noqa: E402 - import follows the sys.path bootstrap above
import fixtures  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_backup  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_categories  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_manifest  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_model as lm  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_records as lr  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_tags_alt as lta  # noqa: E402 - import follows the sys.path bootstrap above
from test_lyrics_run_refetch import SYNCED_KEY  # noqa: E402 - import follows the sys.path bootstrap above

#: A header line and a repeated one: 240,000 characters of lines in about 8,000.
TAG = fixtures.repeated_lrc(header="[ar:Nobody]\n")
SUFFIXES = (".flac", ".ogg", ".opus", ".m4a")
REPLACE = "--refetch-implausible"


def read_as_lines(text: str) -> lm.Lyrics:
    """A tag as the older version read it: its lines, however many."""
    return lm.parse_lrc(text, limit=10**7)


class OldRunCase(cli_fakes.RealWiringCliCase):
    """An album of one repeated tag in each format, and a run by the older version."""

    def setUp(self) -> None:
        """Build the four tracks."""
        super().setUp()
        self.paths = [
            af.build_alt_track(self.album / f"0{at}{suffix}", lyrics=TAG)
            for at, suffix in enumerate(SUFFIXES, start=1)
        ]

    def old_run(self, *options: str) -> None:
        """A run with *options* whose backup records each tag as its lines."""
        with mock.patch.object(lta, "_parse_tag", read_as_lines):
            self.run_album(*options)
        for track in self.tracks():
            assert track.before is not None
            self.assertIs(track.before.frames[0].kind, lm.FrameKind.SYLT)

    def tracks(self) -> tuple[lr.ManifestTrack, ...]:
        """The newest run's tracks, as its manifest records them."""
        run_dir = lyrics_backup.select_run(self.album, None)
        return lyrics_manifest.read_manifest(run_dir).tracks

    def undo(self) -> cli_fakes.Result:
        """Undo the newest run, which must succeed."""
        result = self.run_album("--mode", "undo")
        self.assertEqual(result.code, album.EXIT_OK, result.stdout + result.stderr)
        return result

    def tags(self) -> list[str]:
        """Each track's LRC tag as stored."""
        found = []
        for path in self.paths:
            raw = lta._read_raw(lta._load_read(path), is_mp4=path.suffix == ".m4a")
            found.append(raw["\xa9lyr" if path.suffix == ".m4a" else "lyrics"][0])
        return found

    def written_out(self) -> str:
        """The tag as the older version restores it: a stamp a line."""
        lyrics = read_as_lines(TAG)
        assert isinstance(lyrics, lm.SyncedLyrics)
        return lm.format_lrc(lyrics.lines)


class UntouchedTest(OldRunCase):
    """A track the old run ended as its error is left as it is."""

    def test_the_files_stay_byte_for_byte(self) -> None:
        before = [path.read_bytes() for path in self.paths]
        self.old_run()
        self.assertEqual([path.read_bytes() for path in self.paths], before)
        result = self.undo()
        self.assertEqual([path.read_bytes() for path in self.paths], before)
        for path in self.paths:
            row = " ".join(cli_fakes.row_cells(result.stdout, path.name))
            self.assertIn("unchanged", row)


class ChangedTest(OldRunCase):
    """A track the old run changed is restored as that version restored it."""

    def test_a_replaced_tag_comes_back_written_out(self) -> None:
        self.providers = {SYNCED_KEY: fixtures.answering("[00:01.00]la la\n")}
        self.old_run(REPLACE)
        self.assertEqual(self.tags(), ["[00:01.000]la la\n"] * 4)
        self.undo()
        self.assertEqual(self.tags(), [self.written_out()] * 4)
        self.assertIn("unchanged", self.undo().stdout)

    def test_a_tag_replaced_since_by_untimed_text_is_restored(self) -> None:
        self.old_run()
        for path in self.paths:
            af.build_alt_track(path, lyrics="la la\nlo lo\n")
        self.undo()
        self.assertEqual(self.tags(), [self.written_out()] * 4)

    def test_a_tag_edited_since_to_repeat_without_end_is_replaced(self) -> None:
        self.old_run()
        for path in self.paths:
            af.build_alt_track(path, lyrics=fixtures.repeated_lrc(stamps=2000))
        with mock.patch.object(lyrics_manifest, "MAX_MANIFEST_BYTES", 400_000):
            self.undo()
        self.assertEqual(self.tags(), [self.written_out()] * 4)


class CategoryTest(OldRunCase):
    """A replaced tag counts as the timed lyrics it was, whichever version ran."""

    def test_it_is_synced_replaced(self) -> None:
        self.providers = {SYNCED_KEY: fixtures.answering("[00:01.00]la la\n")}
        self.run_album(REPLACE)
        self.assertEqual(
            [lyrics_categories.written_category(track) for track in self.tracks()],
            [lyrics_categories.WrittenCategory.SYNCED_REPLACED] * 4,
        )

    def test_a_plain_tag_still_counts_as_untimed(self) -> None:
        path = af.build_alt_track(self.album / "09.m4a", lyrics="la la\nlo lo\n")
        self.run_album("--mode", "strip", "--track", str(path))
        (track,) = [t for t in self.tracks() if t.path == path.name]
        self.assertIs(
            lyrics_categories.held_before(track.before), lr.HeldBefore.UNTIMED
        )
