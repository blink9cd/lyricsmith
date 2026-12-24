"""The ``.ttml`` document: its exact bytes, and what each reader needs of it."""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
from hypothesis import HealthCheck, given, settings  # noqa: E402 - follows the bootstrap above
from hypothesis import strategies as hs  # noqa: E402 - follows the bootstrap above
import sy_ttml  # noqa: E402 - import follows the sys.path bootstrap above
from sy_words import Word  # noqa: E402 - import follows the sys.path bootstrap above

settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

SUNG = (
    (Word("Gulls", 1000, 1400), Word("& <boats>", 61_000, 61_500)),
    (Word("home", 3_661_001, 3_661_900),),
)
EXPECTED = (
    '<tt xmlns="http://www.w3.org/ns/ttml"'
    ' xmlns:ttm="http://www.w3.org/ns/ttml#metadata"'
    ' xmlns:itunes="http://music.apple.com/lyric-ttml-internal"'
    ' itunes:timing="Word" xml:lang="und">'
    "<head><metadata><ttm:title>01 Tide &amp; Time</ttm:title>"
    '<ttm:agent type="person" xml:id="v1"/></metadata></head>'
    '<body dur="01:01:01.900"><div begin="00:00:01.000" end="01:01:01.900">'
    '<p begin="00:00:01.000" end="00:01:01.500" itunes:key="L1" ttm:agent="v1">'
    '<span begin="00:00:01.000" end="00:00:01.400">Gulls</span> '
    '<span begin="00:01:01.000" end="00:01:01.500">&amp; &lt;boats&gt;</span></p>'
    '<p begin="01:01:01.001" end="01:01:01.900" itunes:key="L2" ttm:agent="v1">'
    '<span begin="01:01:01.001" end="01:01:01.900">home</span></p>'
    "</div></body></tt>\n"
)
TT = "{http://www.w3.org/ns/ttml}"
KEY = "{http://music.apple.com/lyric-ttml-internal}key"
CLOCK = re.compile(r"\d\d:\d\d:\d\d\.\d{3}")


class DocumentTest(sy_cases.IsolatedCase):
    def test_the_document_byte_for_byte(self) -> None:
        self.assertEqual(sy_ttml.document("01 Tide & Time", SUNG), EXPECTED.encode())

    def test_an_illegal_character_is_dropped(self) -> None:
        data = sy_ttml.document("a\x00\udcff\nb", ((Word("l\x07a\ufffe", 0, 20),),))
        root = ElementTree.fromstring(data)
        self.assertEqual([s.text for s in root.iter(f"{TT}span")], ["la"])
        self.assertIn(b"<ttm:title>a b</ttm:title>", data)

    def test_an_illegal_character_that_is_white_space_stays_a_space(self) -> None:
        data = sy_ttml.document("a\x0bb \x00 c\x1fd", ((Word("la", 0, 20),),))
        self.assertIn(b"<ttm:title>a b c d</ttm:title>", data)

    @given(hs.text(max_size=20), hs.lists(hs.text(max_size=8), min_size=1, max_size=6))
    def test_any_text_keeps_what_the_readers_need(
        self, title: str, words: list[str]
    ) -> None:
        line = tuple(Word(w, i * 20, i * 20 + 20) for i, w in enumerate(words))
        data = sy_ttml.document(title, (line, line))
        root = ElementTree.fromstring(data)
        self.assertEqual(data.count(b"\n"), 1)
        keys = [p.get(KEY) for p in root.iter(f"{TT}p")]
        self.assertEqual(keys, ["L1", "L2"])
        spans = list(root.iter(f"{TT}span"))
        self.assertEqual(len(spans), 2 * len(words))
        for timed in (*root.iter(f"{TT}p"), *spans):
            for name in ("begin", "end"):
                self.assertRegex(timed.get(name) or "", CLOCK)
        self.assertEqual({s.tail for s in spans[: len(words) - 1]} - {" "}, set())
