"""A track listed ``not sung`` whose text then changes: changing it is enough to be tried.

A hearing finds a timed text not sung, a person or album replaces it, and the next run
judges the new text against what was heard. Its dry run says the same.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_hear_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
import lyrics_heard_store as hs  # noqa: E402 - import follows the sys.path bootstrap
import lyricsmith_word_times as wt  # noqa: E402 - follows the bootstrap above
import sy_by_hand as bh  # noqa: E402 - import follows the sys.path bootstrap above
from sy_cases import OTHER_SONG, reply_for  # noqa: E402 - follows the bootstrap
from sy_hear_cases import (  # noqa: E402 - follows the bootstrap
    LINES,
    SUNG,
    UNSUNG,
    RequestingChild,
    provider_lrc,
)

fixtures = sy_hear_cases.fixtures
OURS = "[by:machine timed]\n"
#: A new text that is what the kept transcript heard, and one that still is not.
RIGHT = (OTHER_SONG,)
WRONG = ("an invented replacement verse", "sung where the other one was not")


class StoppedChild(RequestingChild):
    """A child a Ctrl-C stops."""

    def __call__(
        self, argv: Sequence[str], *, timeout: float, memory_limit: int
    ) -> subprocess.CompletedProcess[str]:
        """Stop the run."""
        raise KeyboardInterrupt


class ListedCase(sy_hear_cases.HearCliCase):
    """One track a hearing listed as not sung, and the runs after its text changed."""

    def heard_not_sung(self, *, label: str = "", kind: str = "provider-timed") -> None:
        """A track timed with LINES under *label*, heard and listed as not sung."""
        track = fixtures.TrackSpec(
            "01 A.mp3", seconds=1.0, lrc=label + provider_lrc(LINES)
        )
        (self.audio,) = self.album(track)
        self.lrc = self.audio.with_suffix(".lrc")
        self.label = label
        self.hear("--kinds", kind, *self.options(), child=RequestingChild(UNSUNG))
        self.assertEqual(self.reasons(), [bh.REASON_NOT_SUNG])
        self.assertIsNotNone(self.record())

    def options(self) -> tuple[str, ...]:
        """The list and the store."""
        return ("--by-hand-list", str(self.listed), "--heard-dir", str(self.heard))

    def retext(self, lines: Sequence[str]) -> None:
        """The .lrc holds other words now, its label kept."""
        text = self.label + provider_lrc(lines)
        self.lrc.write_text(text, encoding="utf-8", newline="\n")

    def reasons(self) -> list[str]:
        """Each listed row's reason."""
        return [row.reason for row in bh.read_by_hand_list(self.listed)]

    def record(self) -> hs.HeardRecord | None:
        """What the store holds of the track."""
        return hs.read_record(self.heard, self.audio)

    def run_words(
        self, *argv: str, child: RequestingChild | None = None
    ) -> tuple[int, str]:
        """A --word-times run with the list and the store; its code and output."""
        path = ("--path", str(self.library))
        code, out, _err = self.main(
            *path,
            "--word-times",
            *self.options(),
            *argv,
            child=child or RequestingChild(),
        )
        return code, out


class ProviderTest(ListedCase):
    """A .lrc someone else timed."""

    def setUp(self) -> None:
        super().setUp()
        self.heard_not_sung()

    def fill(self) -> None:
        """A dry run, then a run, both add the words of the text as it is now."""
        self.assertIn("add word times", self.run_words("--dry-run")[1])
        before = self.lrc.read_bytes()
        child = RequestingChild(reply_for(RIGHT, lost=0.0))
        code, out = self.run_words(child=child)
        self.assertEqual((code, self.lrc.read_bytes()), (0, before))
        self.assertIn("word times added", out)
        self.assertEqual([r.transcript for r in child.requests], [OTHER_SONG])
        self.assertIs(wt.word_file(self.audio), wt.WordFile.CURRENT)

    def test_a_corrected_text_gets_its_words_and_leaves_the_list(self) -> None:
        self.retext(RIGHT)
        self.fill()
        self.assertEqual((self.reasons(), self.record()), ([], None))

    def test_a_run_and_a_hearing_between_lose_nothing(self) -> None:
        self.retext(RIGHT)
        self.main("--path", str(self.library), *self.options())
        self.hear(*self.options(), child=RequestingChild(SUNG))
        self.fill()

    def test_a_stopped_run_loses_nothing(self) -> None:
        self.retext(RIGHT)
        self.assertEqual(self.run_words(child=StoppedChild())[0], 130)
        self.fill()

    def test_a_text_still_not_sung_is_judged_with_no_child(self) -> None:
        self.retext(WRONG)
        record = self.record()
        self.assertIn("add word times", self.run_words("--dry-run")[1])
        code, out = self.run_words()
        self.assertEqual((code, self.child.requests), (0, []))
        self.assertIn("    no word times: not sung, ", out)
        self.assertEqual(self.record(), record)
        self.assertCountEqual(self.reasons(), [bh.REASON_NOT_SUNG, bh.REASON_NO_WORDS])
        self.assertIn("skip: listed as no word times", self.run_words()[1])

    def test_an_unchanged_text_is_skipped_by_both(self) -> None:
        for argv in (("--dry-run",), ()):
            with self.subTest(argv=argv):
                self.assertIn("skip: listed as not sung", self.run_words(*argv)[1])

    def test_with_its_row_gone_the_record_of_a_changed_text_goes(self) -> None:
        self.retext(RIGHT)
        self.listed.unlink()
        _code, out = self.run_words("--dry-run")
        self.assertIn("add word times", out)
        child = RequestingChild(reply_for(RIGHT, lost=0.0))
        _code, out = self.run_words(child=child)
        self.assertIn("--heard-dir: removed 1 record(s)", out)
        self.assertEqual([r.transcript for r in child.requests], [None])


class OursTest(ListedCase):
    """A .lrc this tool timed, its words edited and its by-line kept."""

    def check(self, planned: str, ended: str, *argv: str) -> None:
        """A dry run plans *planned* for the edited text, and a run ends it *ended*."""
        self.heard_not_sung(label=OURS, kind="machine-timed")
        self.retext(RIGHT)
        self.assertIn(planned, self.run_words("--dry-run", *argv)[1])
        child = RequestingChild(reply_for(RIGHT))
        self.assertIn(ended, self.run_words(*argv, child=child)[1])
        self.assertEqual([r.transcript for r in child.requests], [OTHER_SONG])
        self.assertEqual((self.reasons(), self.record()), ([], None))

    def test_a_re_time_sees_it(self) -> None:
        self.check("re-time", "re-timed", "--overwrite")

    def test_a_fill_sees_it(self) -> None:
        self.check("add word times", "word times added")


class StolenChild(RequestingChild):
    """A child a Ctrl-C stops once another program has written the track's .lrc."""

    def __init__(self, lrc: Path) -> None:
        """Write *lrc* as another program would."""
        super().__init__()
        self.lrc = lrc

    def __call__(
        self, argv: Sequence[str], *, timeout: float, memory_limit: int
    ) -> subprocess.CompletedProcess[str]:
        """Write the .lrc, then stop the run."""
        self.lrc.write_text(provider_lrc(LINES), encoding="utf-8", newline="\n")
        raise KeyboardInterrupt


class UntimedTest(ListedCase):
    """A .txt, which was never released."""

    def setUp(self) -> None:
        super().setUp()
        track = fixtures.TrackSpec("01 A.mp3", seconds=1.0, txt="\n".join(LINES))
        (self.audio,) = self.album(track)
        self.hear("--kinds", "untimed", *self.options(), child=RequestingChild(UNSUNG))
        self.audio.with_suffix(".txt").write_text(
            OTHER_SONG, encoding="utf-8", newline="\n"
        )

    def test_one_another_program_timed_as_the_run_stopped_loses_nothing(self) -> None:
        child = StolenChild(self.audio.with_suffix(".lrc"))
        code, out = self.run_words(child=child)
        self.assertEqual((code, self.reasons()), (130, [bh.REASON_NOT_SUNG]))
        self.assertIsNotNone(self.record())
        self.assertNotRegex(out, r"(?m)^timed 1$")

    def test_a_changed_text_is_timed(self) -> None:
        self.assertRegex(self.run_words("--dry-run")[1], r"(?m)^time ")
        child = RequestingChild(reply_for(RIGHT))
        self.assertRegex(self.run_words(child=child)[1], r"(?m)^timed ")
        self.assertEqual((self.reasons(), self.record()), ([], None))
