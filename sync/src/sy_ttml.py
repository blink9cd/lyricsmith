"""The ``.ttml``'s document: one timed ``span`` a word, as word-timing players read it.

What each reader needs, measured on AMLL's parser and on Navidrome 0.65:

- Times are clock values (``00:01:01.000``). Navidrome reads ``61.000s`` as an offset and
  adds the parents' times to it.
- Every ``p`` has an ``itunes:key``, or AMLL drops the line; every word has both times, or
  it drops the word.
- One space between two spans, and no line break anywhere in the ``body``, or AMLL loses
  the spaces between words.

The language is ``und``: nothing here knows it. A character XML 1.0 does not allow is
dropped, or kept as a space when it is white space. Pure; the marker that heads the file
is `lyricsmith_word_times.sealed`'s.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final
from xml.sax.saxutils import escape

from sy_words import SungLine

_NAMESPACES: Final = (
    'xmlns="http://www.w3.org/ns/ttml" '
    'xmlns:ttm="http://www.w3.org/ns/ttml#metadata" '
    'xmlns:itunes="http://music.apple.com/lyric-ttml-internal"'
)
#: The one agent every line names.
_AGENT: Final = "v1"
#: Each character outside XML 1.0's own range.
_ILLEGAL: Final = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def clock(ms: int) -> str:
    """*ms* as ``hh:mm:ss.mmm``."""
    seconds, rest = divmod(ms, 1000)
    minutes, second = divmod(seconds, 60)
    hour, minute = divmod(minutes, 60)
    return f"{hour:02}:{minute:02}:{second:02}.{rest:03}"


def _text(raw: str) -> str:
    """*raw* as element text: white space single, illegal characters dropped, escaped.

    Split first: a vertical tab is white space and illegal, and must part two words.
    """
    words = (_ILLEGAL.sub("", word) for word in raw.split())
    return escape(" ".join(word for word in words if word))


def _times(start_ms: int, end_ms: int) -> str:
    """The two time attributes."""
    return f'begin="{clock(start_ms)}" end="{clock(end_ms)}"'


def _line(number: int, words: SungLine) -> str:
    """One ``p``: its key, its times, and a span a word."""
    spans = " ".join(
        f"<span {_times(word.start_ms, word.end_ms)}>{_text(word.text)}</span>"
        for word in words
    )
    times = _times(words[0].start_ms, words[-1].end_ms)
    return f'<p {times} itunes:key="L{number}" ttm:agent="{_AGENT}">{spans}</p>'


def document(title: str, sung: Sequence[SungLine]) -> bytes:
    """The ``tt`` element for *sung*, at least one line, ending in one linefeed."""
    times = _times(sung[0][0].start_ms, sung[-1][-1].end_ms)
    lines = "".join(_line(number, words) for number, words in enumerate(sung, start=1))
    text = (
        f'<tt {_NAMESPACES} itunes:timing="Word" xml:lang="und">'
        f"<head><metadata><ttm:title>{_text(title)}</ttm:title>"
        f'<ttm:agent type="person" xml:id="{_AGENT}"/></metadata></head>'
        f'<body dur="{clock(sung[-1][-1].end_ms)}"><div {times}>{lines}</div></body>'
        "</tt>\n"
    )
    return text.encode("utf-8")
