"""`--mode fix-text`: a removal withheld when a provider's answer agrees with the stored text.

A loud or screamed track's transcript can sing neither the stored text nor any answer,
yet a provider returning (nearly) the stored text is better evidence it is right than a
hearing that caught little. So when no candidate is sung and a provider's answer has a
word similarity to the stored text at or above `lyrics_fix_text.AGREEMENT_MIN_SIMILARITY`,
the fix keeps the text, ``kept existing`` with the removal withheld and the source and
score named. Only a provider's answer counts, never another track's stored text; a
failed provider still makes the track an error; agreement is asked before the hold for
Genius and the spoken-album guard, so an agreed track is never on the hold list. Each
end-to-end test drives the entry point with its real wiring; every word is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent), str(_HERE.parent / "src")]

import album  # noqa: E402 - import follows the sys.path bootstrap above
import cli_fakes  # noqa: E402 - import follows the sys.path bootstrap above
import fixtures  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_categories as lcat  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_check  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_changed  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_fix_text as lft  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_model as lm  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_outcomes  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_records as lr  # noqa: E402 - import follows the sys.path bootstrap above
from fix_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    FOUNDRY,
    HARBOR,
    TITLES,
    FixCase,
    song_track,
    sung_neighbor,
    words,
)
from test_lyrics_run_fresh_unlike import raw  # noqa: E402 - import follows the sys.path bootstrap above

#: Invented syllables; two of them make one invented word, no song's.
_SYLLABLES = tuple(c + v for c in "BDFGKLMNPR" for v in "AEIOU")
#: The stored text's length in words: a hundred, so k words changed score (100 - k) / 100.
_LENGTH = 100
_PER_LINE = 10
#: The stored text: a hundred distinct invented words, ten to a line.
STORED_WORDS = tuple(
    (_SYLLABLES[n // 10] + _SYLLABLES[10 + n % 10]).lower() for n in range(_LENGTH)
)
NETEASE_KEY = lm.ProviderKey(lm.Source.NETEASE, lm.LyricsKind.UNSYNCED)
HOLD = "--hold-for-genius"
#: How an agreed track's row opens, and how the summary counts it.
AGREED_ROW = (
    "kept existing: removal withheld, another source agrees (LRCLIB, similarity"
)
AGREED_LINE = "removal withheld: another source agrees"


def _lines(text_words: tuple[str, ...]) -> str:
    """*text_words* as a lyric, ten to a line."""
    rows = (
        " ".join(text_words[at : at + _PER_LINE])
        for at in range(0, len(text_words), _PER_LINE)
    )
    return "\n".join(rows) + "\n"


def changed(count: int) -> str:
    """The stored text with *count* of its words, spread through it, made others."""
    swapped = list(STORED_WORDS)
    for n in range(count):
        swapped[n * 9] = f"zu{STORED_WORDS[n * 9]}"
    return _lines(tuple(swapped))


STORED = _lines(STORED_WORDS)


def candidate(text: str, origin: str | None = None) -> lft.Candidate:
    """*text* as a candidate: a provider's when *origin* is None, else a sibling's."""
    return lft.Candidate(lm.PlainLyrics(text), lm.Source.LRCLIB, origin)


class RatioTest(FixCase):
    """The invented texts score exactly what the tests below rely on."""

    def test_each_change_count_scores_its_ratio(self) -> None:
        stored = words(STORED)
        for count, ratio in ((0, 1.0), (5, 0.95), (10, 0.90), (11, 0.89)):
            with self.subTest(count=count):
                score = lyrics_check.word_similarity(stored, words(changed(count)))
                self.assertAlmostEqual(score, ratio)


class AgreeingTest(FixCase):
    """`agreeing`: the first provider answer at or above the minimum, in draw order."""

    def test_the_first_answer_at_or_above_the_minimum_wins(self) -> None:
        stored = words(STORED)
        low, edge, high = (
            candidate(changed(11)),
            candidate(changed(10)),
            candidate(STORED),
        )
        found = lft.agreeing([low, edge, high], stored)
        assert found is not None
        self.assertIs(found[0], edge)
        self.assertAlmostEqual(found[1], lft.AGREEMENT_MIN_SIMILARITY)

    def test_no_answer_close_enough_agrees(self) -> None:
        stored = words(STORED)
        self.assertIsNone(lft.agreeing([candidate(changed(11))], stored))
        self.assertIsNone(lft.agreeing([], stored))

    def test_another_tracks_text_never_agrees(self) -> None:
        sibling = candidate(STORED, origin="02 Other.mp3")
        self.assertIsNone(lft.agreeing([sibling], words(STORED)))

    def test_the_minimum_is_nine_tenths(self) -> None:
        self.assertEqual(lft.AGREEMENT_MIN_SIMILARITY, 0.90)


class _AgreeCase(FixCase):
    """A track holding `STORED`, heard singing another song, beside a sung track."""

    def setUp(self) -> None:
        """No hold list written yet."""
        super().setUp()
        self.held = self.tmp / "held.txt"

    def stored_track(self, answer: str | None) -> list[Path]:
        """The track and its neighbor, LRCLIB answering the track with *answer*."""
        paths = self.build(song_track(1, HARBOR, txt=STORED), sung_neighbor())
        self.hear(paths[0], HARBOR)
        self.answer({} if answer is None else {TITLES[HARBOR]: answer})
        return paths

    def assert_agreed(self, result: cli_fakes.Result, path: Path, score: str) -> None:
        """*path* kept its text, its removal withheld as agreed at *score*."""
        self.assertEqual(result.code, album.EXIT_OK, result.stdout + result.stderr)
        row = cli_fakes.row_cells(result.stdout, path.name)[-1]
        self.assertEqual(row, f"{AGREED_ROW} {score})")
        self.assertEqual(self.text_of(path), words(STORED))
        outcome = self.outcome(path.name)
        self.assertIs(outcome.status, lr.OutcomeStatus.KEPT_EXISTING)
        self.assertEqual(
            outcome.withheld,
            f"{lyrics_outcomes.ANOTHER_SOURCE_AGREES} (LRCLIB, similarity {score})",
        )
        self.assertIsNone(outcome.error)
        self.assertIsNotNone(self.record_of(path))


class AgreedTest(_AgreeCase):
    """A provider's answer close enough to the stored text keeps it."""

    def test_an_identical_answer_withholds_the_removal(self) -> None:
        paths = self.stored_track(STORED)
        before = raw(paths)
        result = self.fix()
        self.assert_agreed(result, paths[0], "1.000")
        self.assertIn(f"{AGREED_LINE} 1", result.stdout)
        self.assertNotIn("spoken word", result.stdout)
        self.assertNotIn("removed:", result.stdout)
        self.assertEqual(raw(paths), before)

    def test_a_close_answer_withholds_the_removal(self) -> None:
        paths = self.stored_track(changed(5))
        self.assert_agreed(self.fix(), paths[0], "0.950")

    def test_an_answer_just_under_the_minimum_still_removes(self) -> None:
        paths = self.stored_track(changed(11))
        result = self.fix()
        self.assertEqual(result.code, album.EXIT_OK, result.stdout + result.stderr)
        self.assertIs(self.outcome(paths[0].name).status, lr.OutcomeStatus.REMOVED)
        self.assertFalse(paths[0].with_suffix(".txt").exists())
        self.assertNotIn(AGREED_LINE, result.stdout)

    def test_another_tracks_identical_text_does_not_withhold(self) -> None:
        paths = self.build(
            song_track(1, HARBOR, txt=STORED),
            song_track(2, FOUNDRY, txt=STORED),
            sung_neighbor(),
        )
        self.hear(paths[0], HARBOR)
        result = self.fix()
        self.assertEqual(result.code, album.EXIT_OK, result.stdout + result.stderr)
        outcome = self.outcome(paths[0].name)
        self.assertIs(outcome.status, lr.OutcomeStatus.REMOVED)
        self.assertIsNone(outcome.withheld)


class OrderTest(_AgreeCase):
    """Agreement is asked after the error guards and before the hold and spoken word."""

    def test_agreement_beats_the_hold_and_lists_nothing(self) -> None:
        paths = self.stored_track(STORED)
        result = self.fix(HOLD, str(self.held))
        self.assert_agreed(result, paths[0], "1.000")
        self.assertNotIn("held for Genius", result.stdout)
        self.assertEqual(self.held.read_bytes(), b"")

    def test_agreement_beats_spoken_word(self) -> None:
        # Both tracks heard not sung: the album looks spoken. LRCLIB answers the
        # first with its own text, so it is agreed; the second is spoken word.
        paths = self.build(
            song_track(1, HARBOR, txt=STORED), song_track(2, FOUNDRY, txt=STORED)
        )
        self.hear(paths[0], HARBOR)
        self.hear(paths[1], FOUNDRY)
        self.answer({TITLES[HARBOR]: STORED})
        result = self.fix()
        self.assert_agreed(result, paths[0], "1.000")
        spoken = self.outcome(paths[1].name).withheld
        assert spoken is not None
        self.assertTrue(spoken.startswith("spoken word"), spoken)
        self.assertIn(
            "removal withheld: spoken word 1, another source agrees 1", result.stdout
        )

    def test_a_failed_provider_still_makes_the_track_an_error(self) -> None:
        paths = self.stored_track(STORED)
        self.providers = {
            **self.titles,
            NETEASE_KEY: fixtures.raising(OSError("refused")),
        }
        before = raw(paths)
        result = self.fix()
        self.assertEqual(result.code, album.EXIT_TRACK_ERRORS, result.stdout)
        row = cli_fakes.row_cells(result.stdout, paths[0].name)[-1]
        self.assertIn("NetEase failed", row)
        outcome = self.outcome(paths[0].name)
        self.assertIs(outcome.status, lr.OutcomeStatus.ERROR)
        self.assertIsNone(outcome.withheld)
        self.assertEqual(raw(paths), before)


class CountTest(FixCase):
    """The summary and the categories count the agreed apart from the other withheld."""

    @staticmethod
    def kept(withheld: str) -> lr.ManifestTrack:
        """A track a fix kept, its removal withheld for *withheld*."""
        after = lr.TrackOutcome(lr.OutcomeStatus.KEPT_EXISTING, withheld=withheld)
        return lr.ManifestTrack("a.mp3", (1, 2), lr.TrackBefore((), ()), after)

    def test_each_reason_is_counted(self) -> None:
        agreed = f"{lyrics_outcomes.ANOTHER_SOURCE_AGREES} (LRCLIB, similarity 0.973)"
        tracks = [
            self.kept(agreed),
            self.kept(agreed),
            self.kept(lyrics_outcomes.HELD_FOR_GENIUS),
            self.kept("spoken word (genre Comedy)"),
        ]
        counts = lcat.count_categories(tracks)
        self.assertEqual((counts.withheld, counts.held, counts.agreed), (4, 1, 2))
        self.assertEqual(
            lcat.format_withheld(counts),
            "removal withheld: spoken word 1, held for Genius 1, another source agrees 2",
        )

    def test_the_line_names_each_reason_it_counts(self) -> None:
        cases = (
            (lcat.OutcomeCategories(withheld=2, agreed=2), "another source agrees 2"),
            (
                lcat.OutcomeCategories(withheld=3, held=1, agreed=2),
                "held for Genius 1, another source agrees 2",
            ),
            (
                lcat.OutcomeCategories(withheld=3, held=1),
                "spoken word 2, held for Genius 1",
            ),
        )
        for counts, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(
                    lcat.format_withheld(counts), f"removal withheld: {expected}"
                )

    def test_an_agreed_track_is_never_on_the_hold_list(self) -> None:
        agreed = f"{lyrics_outcomes.ANOTHER_SOURCE_AGREES} (LRCLIB, similarity 1.000)"
        listed = lyrics_changed.held_changed(self.album, [self.kept(agreed)])
        self.assertEqual(listed, ())
