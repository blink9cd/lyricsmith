"""A small text whose stamps repeat its lines past the lyrics cap, through the entry point.

Each source ends as it ends for any text over the cap: a sidecar is its track's error
naming the file, a provider's answer is passed over for the next provider's, a paste is
refused, and a tag is handled as an oversized frame. The other tracks go on, and the
files stay as they were. A strip and its undo are never stopped by it. Each test drives
the entry point with its real wiring; every lyric is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent), str(_HERE.parent / "src")]

import album  # noqa: E402 - import follows the sys.path bootstrap above
import alt_fixtures as af  # noqa: E402 - import follows the sys.path bootstrap above
import cli_fakes  # noqa: E402 - import follows the sys.path bootstrap above
import fixtures  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_backup  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_manifest  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_model as lm  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_paste_mode as pm  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_records as lr  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_tags_alt as lta  # noqa: E402 - import follows the sys.path bootstrap above
import tag_builders  # noqa: E402 - import follows the sys.path bootstrap above
from fixtures import TrackSpec  # noqa: E402 - import follows the sys.path bootstrap above
from test_lyrics_expand_cli import ExpandCase  # noqa: E402 - import follows the sys.path bootstrap above
from test_lyrics_paste_cli import PasteCase  # noqa: E402 - import follows the sys.path bootstrap above
from test_lyrics_run_refetch import (  # noqa: E402 - import follows the sys.path bootstrap above
    PLAIN_KEY,
    REFETCH,
    SYNCED_KEY,
    WRONG_TXT,
    RefetchCase,
)

IMPLAUSIBLE = "--refetch-implausible"
#: 240,000 characters of lines in a file of under 10,000.
REPEATED = fixtures.repeated_lrc()
TOO_LARGE = (
    f"too large: over {lr.MAX_LYRICS_CHARS} characters with each line and its line "
    "break counted once for each of its stamps"
)
#: One long word a few stamps repeat past the cap, so no rule but the cap refuses it.
FEW_WORDS = fixtures.repeated_lrc("a" * 9000, stamps=8)
#: The lyrics key each format's timed text is under, as the raw reader names it.
_LRC_KEYS = {".flac": "lyrics", ".ogg": "lyrics", ".opus": "lyrics", ".m4a": "\xa9lyr"}


class SidecarTest(RefetchCase):
    """A ``.lrc`` is its track's sidecar error in every run, and is left alone."""

    def assert_refused(self, *options: str) -> None:
        """A run with *options* ends the keeper alone as its error, its files the same."""
        paths = self.keeper(lrc=REPEATED, txt=WRONG_TXT)
        before = self.keeper_files(paths)
        result = self.run_album(*options)
        self.assertEqual(result.code, album.EXIT_TRACK_ERRORS, result.stderr)
        row = " ".join(cli_fakes.row_cells(result.stdout, "01 Keeper"))
        self.assertIn(f"ERROR sidecar: 01 Keeper.lrc is {TOO_LARGE}", row)
        self.assertNotIn(
            "ERROR", " ".join(cli_fakes.row_cells(result.stdout, "02 Mill"))
        )
        self.assertEqual(self.keeper_files(paths), before)

    def test_a_run_refuses_it(self) -> None:
        self.assert_refused()

    def test_a_dry_run_says_so(self) -> None:
        self.assert_refused("--dry-run")

    def test_a_refetch_never_takes_it_for_an_unreadable_txt(self) -> None:
        # Taken for the .txt's fault it would be junk, and both files removed.
        for option in (REFETCH, IMPLAUSIBLE):
            with self.subTest(option=option):
                self.assert_refused(option)

    def test_a_fresh_answer_replaces_it_and_undo_restores_it(self) -> None:
        self.answer_both(synced={"The Keeper": fixtures.LIGHTHOUSE_LRC}, plain={})
        paths = self.keeper(lrc=REPEATED)
        before = self.keeper_files(paths)
        self.assertEqual(self.run_album("--fresh").code, album.EXIT_OK)
        self.assertNotEqual(self.keeper_files(paths), before)
        undone = self.run_album("--mode", "undo")
        self.assertEqual(undone.code, album.EXIT_OK, undone.stdout)
        lrc = self.keeper_files(paths)["01 Keeper.lrc"]
        self.assertEqual(lrc, before["01 Keeper.lrc"])

    def test_the_check_skips_a_backup_holding_it(self) -> None:
        self.answer_both(synced={"The Keeper": fixtures.LIGHTHOUSE_LRC}, plain={})
        self.keeper(lrc=REPEATED)
        self.run_album("--fresh")
        keeper, _mill = self.afters()
        assert keeper is not None and keeper.check is not None
        (skip,) = keeper.check.skips
        self.assertIs(skip.rule, lr.CheckRule.UNLIKE_BACKUP)
        self.assertEqual(skip.detail, f"backed-up 01 Keeper.lrc is {TOO_LARGE}")

    def test_a_strip_removes_it_and_undo_restores_it(self) -> None:
        paths = self.keeper(lrc=REPEATED)
        before = self.keeper_files(paths)
        stripped = self.run_album("--mode", "strip")
        self.assertEqual(stripped.code, album.EXIT_OK, stripped.stdout)
        self.assertEqual(list(self.keeper_files(paths)), ["01 Keeper.mp3"])
        undone = self.run_album("--mode", "undo")
        self.assertEqual(undone.code, album.EXIT_OK, undone.stdout)
        self.assertEqual(self.keeper_files(paths), before)


class BoundaryTest(cli_fakes.RealWiringCliCase):
    """A text exactly at the cap embeds, checks clean, and reads back; one past is refused."""

    #: Sixty-four stamps on a line of 1,023 characters, each with its line break.
    AT_CAP = fixtures.repeated_lrc("a" * 1023, stamps=64)

    def build(self, lrc: str) -> list[Path]:
        """An MP3, a FLAC, and an M4A, each beside *lrc*."""
        paths = [
            fixtures.build_silent_mp3(self.album / "01 A.mp3", 70.0),
            af.build_alt_track(self.album / "02 B.flac", seconds=70.0),
            af.build_alt_track(self.album / "03 C.m4a", seconds=70.0),
        ]
        for path in paths:
            path.with_suffix(".lrc").write_text(lrc, encoding="utf-8", newline="")
        return paths

    def test_at_the_cap_two_runs_agree(self) -> None:
        paths = self.build(self.AT_CAP)
        for wanted in (lr.OutcomeStatus.WRITTEN, lr.OutcomeStatus.UNCHANGED):
            result = self.run_album()
            self.assertEqual(result.code, album.EXIT_OK, result.stdout)
            run_dir = lyrics_backup.select_run(self.album, None)
            for track in lyrics_manifest.read_manifest(run_dir).tracks:
                assert track.after is not None and track.after.check is not None
                self.assertIs(track.after.status, wanted, track.path)
                self.assertEqual(track.after.check.flags, ())
        for path in paths:
            self.assertEqual(
                path.with_suffix(".lrc").read_text(encoding="utf-8"), self.AT_CAP
            )

    def test_past_it_nothing_is_embedded(self) -> None:
        short = "[0:0]" * 13000 + "la la\n"
        for lrc in (self.AT_CAP + "[59:00.00]\n", short):
            with self.subTest(chars=len(lrc)):
                paths = self.build(lrc)
                before = [path.read_bytes() for path in paths]
                result = self.run_album()
                self.assertEqual(result.code, album.EXIT_TRACK_ERRORS)
                self.assertEqual(result.stdout.count(f"is {TOO_LARGE}"), 3)
                self.assertEqual([path.read_bytes() for path in paths], before)


class ProviderTest(RefetchCase):
    """An answer is passed over as an oversized one is, and the next is asked."""

    def test_a_timed_answer_gives_way_to_the_next_provider(self) -> None:
        netease = lm.ProviderKey(lm.Source.NETEASE, lm.LyricsKind.SYNCED)
        self.providers = {
            SYNCED_KEY: fixtures.answering(FEW_WORDS),
            netease: fixtures.answering(fixtures.LIGHTHOUSE_LRC),
        }
        self.keeper()
        result = self.run_album()
        self.assertEqual(result.code, album.EXIT_OK, result.stdout + result.stderr)
        keeper, _mill = self.afters()
        assert keeper is not None
        self.assertIs(keeper.source, lm.Source.NETEASE)

    def test_no_other_answer_leaves_the_track_not_found(self) -> None:
        repeated = fixtures.answering(FEW_WORDS)
        self.providers = {SYNCED_KEY: repeated, PLAIN_KEY: repeated}
        paths = self.keeper()
        before = self.keeper_files(paths)
        result = self.run_album()
        self.assertEqual(result.code, album.EXIT_OK, result.stdout + result.stderr)
        keeper, _mill = self.afters()
        assert keeper is not None
        self.assertIs(keeper.status, lr.OutcomeStatus.NOT_FOUND)
        self.assertEqual(self.keeper_files(paths), before)


class PastedTest(PasteCase):
    """A pasted text is refused as an oversized paste is."""

    def test_it_is_not_lyrics_to_write(self) -> None:
        result = self.paste(REPEATED)
        self.assert_nothing_written(result, pm.EXIT_NOT_SUNG)
        self.assertIn("not lyrics to write", result.stderr)
        self.assertIn(TOO_LARGE, result.stderr)


class StagedTest(ExpandCase):
    """A staged ``.lrc`` is refused as one that cannot be read is."""

    def test_it_is_refused_naming_the_file(self) -> None:
        before = self.lrc.read_bytes()
        result = self.expand(fixtures.repeated_lrc(header="[by:machine timed]\n"))
        oversized = self.expand("a" * (lr.MAX_LYRICS_CHARS + 1))
        self.assertEqual(result.code, oversized.code)
        self.assertNotEqual(result.code, album.EXIT_OK)
        self.assertIn(f"{self.lrc.name} is {TOO_LARGE}", result.stderr)
        self.assertEqual(self.lrc.read_bytes(), before)
        self.assertEqual(self.runs(), 1)


class Mp3FrameTest(RefetchCase):
    """A SYLT line whose own text opens with stamps is never written as a ``.lrc``."""

    def test_no_sidecar_is_written_from_it(self) -> None:
        text = "[00:01.00]" * 700 + "la " * 100
        paths = self.keeper((tag_builders.sylt((1000, "la la"), (2000, text)),))
        before = self.keeper_files(paths)
        result = self.run_album()
        self.assertEqual(result.code, album.EXIT_OK, result.stdout + result.stderr)
        self.assertEqual(self.keeper_files(paths), before)
        self.assertEqual(self.run_album("--mode", "strip").code, album.EXIT_OK)
        self.assertEqual(self.run_album("--mode", "undo").code, album.EXIT_OK)
        self.assertEqual(self.embedded_texts(paths[0]), ["la la", text])

    def embedded_texts(self, path: Path) -> list[str]:
        """Each line's text in *path*'s one SYLT frame."""
        (frame,) = album.real_wiring().stages.read_tags(path).frames
        assert not isinstance(frame.payload, str)
        return [entry.text for entry in frame.payload]


class TagTest(cli_fakes.RealWiringCliCase):
    """A FLAC, OGG, OPUS, or M4A tag is an oversized frame, kept word for word."""

    def raw(self, path: Path) -> dict[str, list[str]]:
        """*path*'s lyrics tags as stored."""
        return lta._read_raw(lta._load_read(path), is_mp4=path.suffix == ".m4a")

    def build(self) -> list[Path]:
        """One track of each format holding the text, then an ordinary MP3."""
        paths = [
            af.build_alt_track(self.album / f"0{at}{suffix}", lyrics=REPEATED)
            for at, suffix in enumerate(_LRC_KEYS, start=1)
        ]
        fixtures.build_album(self.album, (TrackSpec("09 Mill.mp3"),))
        for path in paths:
            self.assertEqual(self.raw(path), {_LRC_KEYS[path.suffix]: [REPEATED]})
        return paths

    def test_a_run_ends_each_as_its_error_and_leaves_it(self) -> None:
        paths = self.build()
        before = [path.read_bytes() for path in paths]
        for options in ((), ("--dry-run",)):
            with self.subTest(options=options):
                result = self.run_album(*options)
                self.assertEqual(result.code, album.EXIT_TRACK_ERRORS)
                said = f"ERROR sidecar: a USLT frame is {TOO_LARGE}"
                self.assertEqual(result.stdout.count(said), len(paths), result.stdout)
                self.assertNotIn(
                    "ERROR", " ".join(cli_fakes.row_cells(result.stdout, "09 Mill"))
                )
                self.assertEqual([path.read_bytes() for path in paths], before)

    def assert_removed_then_restored(self, *options: str) -> str:
        """Run *options*, which takes every tag out, then undo; return what it printed."""
        paths = self.build()
        result = self.run_album(*options)
        self.assertEqual(result.code, album.EXIT_OK, result.stdout + result.stderr)
        self.assertEqual([self.raw(path) for path in paths], [{}] * len(paths))
        undone = self.run_album("--mode", "undo")
        self.assertEqual(undone.code, album.EXIT_OK, undone.stdout + undone.stderr)
        for path in paths:
            self.assertEqual(self.raw(path), {_LRC_KEYS[path.suffix]: [REPEATED]})
        return result.stdout

    def test_a_strip_removes_it_and_undo_restores_it_word_for_word(self) -> None:
        self.assert_removed_then_restored("--mode", "strip")

    def test_a_refetch_with_no_answer_removes_it_and_undo_restores_it(self) -> None:
        for option in (REFETCH, IMPLAUSIBLE):
            with self.subTest(option=option):
                printed = self.assert_removed_then_restored(option)
                self.assertIn(f"(a USLT frame is {TOO_LARGE})", printed)

    def test_an_answer_replaces_it_and_undo_restores_it(self) -> None:
        self.providers = {SYNCED_KEY: fixtures.answering("[00:01.00]la la\n")}
        paths = self.build()
        result = self.run_album(IMPLAUSIBLE)
        self.assertEqual(result.code, album.EXIT_OK, result.stdout + result.stderr)
        self.assertNotIn(REPEATED, str([self.raw(path) for path in paths]))
        self.assertEqual(self.run_album("--mode", "undo").code, album.EXIT_OK)
        for path in paths:
            self.assertEqual(self.raw(path), {_LRC_KEYS[path.suffix]: [REPEATED]})
