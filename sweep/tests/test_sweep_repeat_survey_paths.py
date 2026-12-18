"""``sweep --mode repeat-survey``: how a record's path is read, and a text's other lines.

sync logs each track by the path it walked, ``--path`` made absolute with its links
kept, so a library reached through a link is logged under the link's spelling: the
survey takes a record under either spelling of ``--library`` and lists it under the
resolved one. A path that is not lexically normal is passed over unread, and one the
list cannot hold is passed over before the list is written, so no path is ever said.
A section header and a blank line, in the text and in the transcript, give no words.
Every name and word here is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402, F401 - import follows the sys.path bootstrap above
import hear_fixtures as hf  # noqa: E402 - import follows the sys.path bootstrap above
import repeat_fixtures as rf  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_fixtures as sf  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_repeat_survey as rs  # noqa: E402 - import follows the sys.path bootstrap

_SUNG_TWICE = 2 * rf.SONG_WORDS


class LinkedLibraryTest(rf.RepeatCase):
    """A library given, and logged, through a link to it."""

    def setUp(self) -> None:
        """A track in the real library, heard through a link the library is given by."""
        super().setUp()
        text = hf.song("ka")
        self.track = rf.machine_track(self.album, "01.mp3", text)
        link = self.tmp / "library-link"
        link.symlink_to(self.library, target_is_directory=True)
        through = link / self.track.relative_to(self.library)
        hf.log(self.log, rf.heard(through, text, rf.words("ka", _SUNG_TWICE)))
        self.library = link

    def test_a_record_under_the_link_is_listed_by_its_resolved_path(self) -> None:
        result = self.survey()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(self.listed(), [str(self.track)])
        lines = result.stdout.splitlines()
        self.assertIn("passed over, outside the library: 0", lines)
        self.assertIn("listed: 1", lines)

    def test_a_link_below_the_linked_library_is_still_refused(self) -> None:
        elsewhere = self.tmp / "elsewhere"
        text = hf.song("lo")
        moved = rf.machine_track(elsewhere / "Album", "02.mp3", text)
        (self.library / "Linked Artist").symlink_to(elsewhere, target_is_directory=True)
        through = self.library / "Linked Artist" / "Album" / moved.name
        hf.log(self.log, rf.heard(through, text, rf.words("lo", _SUNG_TWICE)))
        lines = self.survey().stdout.splitlines()
        self.assertIn("passed over, reached through a link: 1", lines)
        self.assertNotIn(str(moved), self.listed())


class SpellingsTest(sf.IsolatedCase):
    """The library's two spellings, as the survey takes them."""

    def setUp(self) -> None:
        """A real folder two deep, and a link to it."""
        super().setUp()
        self.deep = self.tmp / "outer" / "inner"
        self.deep.mkdir(parents=True)
        self.link = self.tmp / "inner-link"
        self.link.symlink_to(self.deep, target_is_directory=True)

    def test_the_given_spelling_keeps_its_link(self) -> None:
        spellings = rs.library_spellings(str(self.link), self.deep)
        self.assertEqual(spellings, (self.deep, self.link))

    def test_a_dot_dot_after_a_link_takes_only_the_resolved_spelling(self) -> None:
        given = str(self.link) + "/.."
        resolved = Path(given).resolve()
        self.assertEqual(resolved, self.deep.parent)
        spellings = rs.library_spellings(given, resolved)
        self.assertEqual(spellings, (resolved, resolved))


class OddPathTest(rf.RepeatCase):
    """Paths passed over before any file is read: not normal, or not listable."""

    def _heard_twice(self, name: str, prefix: str) -> tuple[Path, str]:
        """A machine-timed track *name* whose text is *prefix*'s song; it and the text."""
        text = hf.song(prefix)
        return rf.machine_track(self.album, name, text), text

    def test_a_path_holding_dot_dot_or_dot_is_passed_over(self) -> None:
        track, text = self._heard_twice("01.mp3", "ka")
        artist, album = str(self.album.parent), self.album.name
        spellings = (
            f"{artist}/Other/../{album}/{track.name}",
            f"{artist}/./{album}/{track.name}",
            f"{artist}//{album}/{track.name}",
        )
        long_heard = rf.words("ka", _SUNG_TWICE)
        hf.log(self.log, *(rf.heard(path, text, long_heard) for path in spellings))
        result = self.survey()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(self.listed(), [])
        self.assertIn(
            "passed over, path not lexically normal: 3", result.stdout.splitlines()
        )

    def test_a_path_the_list_cannot_hold_is_passed_over_unsaid(self) -> None:
        track, text = self._heard_twice("Line\nBreak.mp3", "mi")
        hf.log(self.log, rf.heard(track, text, rf.words("mi", _SUNG_TWICE)))
        result = self.survey()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(self.out.read_bytes(), b"")
        self.assertIn(
            "passed over, path a list cannot hold: 1", result.stdout.splitlines()
        )
        self.assertNotIn("Break", result.stderr)
        self.assertNotIn("left out", result.stderr)


class SectionLineTest(rf.RepeatCase):
    """A header and a blank line in the text and the transcript give no words."""

    def test_header_and_blank_lines_keep_the_fingerprint_and_the_ratio(self) -> None:
        lines = hf.song("na").splitlines()
        text = "".join(f"{line}\n" for line in ["[Chorus]", *lines[:2], "", *lines[2:]])
        track = rf.machine_track(self.album, "01.mp3", text)
        sung = rf.words("na", 48).splitlines()[0].split()
        transcript = "[Chorus]\n" + " ".join(sung[:20]) + "\n\n" + " ".join(sung[20:])
        hf.log(self.log, rf.heard(track, hf.song("na"), transcript + "\n"))
        result = self.survey()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(self.listed(), [str(track)])
        out = result.stdout.splitlines()
        self.assertIn("passed over, text changed since heard: 0", out)
        self.assertIn("ratio 1.6 to 2.0: 1", out)
