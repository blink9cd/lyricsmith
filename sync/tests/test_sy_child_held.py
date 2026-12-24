"""The child's reply to a request with known line starts, PyTorch's steps stood in."""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
import sy_child  # noqa: E402 - import follows the sys.path bootstrap above
from lyrics_heard import Heard  # noqa: E402 - import follows the sys.path bootstrap above
import sy_request as rq  # noqa: E402 - import follows the sys.path bootstrap above
from sy_breaks import Levels  # noqa: E402 - import follows the sys.path bootstrap above
from sy_lines import Span  # noqa: E402 - import follows the sys.path bootstrap above
from sy_text import NO_LINE  # noqa: E402 - import follows the sys.path bootstrap above

#: Three lines of one letter, sung at frames 0, 6 and 9 of `HELD_FRAMES`, and a free
#: alignment stuck on line 1, which it places early and unclearly.
THREE_LINES = rq.Request(
    Path("/music/a.mp3"),
    (2, 1, 3, 1, 2),
    Path("/m"),
    (0, NO_LINE, 1, NO_LINE, 2),
    Path("/w"),
    Path("/wm"),
)
HELD_FRAMES = 12
FREE = [
    Span(at, at + 1, score)
    for at, score in ((0, 0.9), (1, 0.9), (2, 0.1), (8, 0.9), (9, 0.9))
]
#: Every frame's level, of the vocal and of the band: no silence and no break.
LOUD = (1.0,) * HELD_FRAMES


class ChildHeldTest(sy_cases.IsolatedCase):
    def test_known_line_starts_place_the_letters_near_them(self) -> None:
        # The free alignment has line 1 at frame 2; its known start puts it at frame 6.
        reply = self.held_reply((0, 6000, 9000))
        self.assertEqual((reply.status, len(reply.spans)), (rq.STATUS_OK, 5))
        self.assertEqual(reply.spans[2].start, 6)
        assert reply.lost is not None
        self.assertLess(reply.lost, 0.0)

    def test_line_starts_no_path_fits_reply_no_fit(self) -> None:
        reply = self.held_reply((0, 6000, 60_000))
        self.assertEqual(
            (reply.status, reply.spans, reply.lost), (rq.STATUS_NO_FIT, (), None)
        )

    def test_with_no_line_starts_the_free_alignment_is_the_reply(self) -> None:
        reply = self.held_reply(None)
        self.assertEqual((reply.status, list(reply.spans)), (rq.STATUS_OK, FREE))
        self.assertIsNone(reply.lost)

    def held_reply(self, starts_ms: tuple[int, ...] | None) -> rq.Reply:
        """The reply for `THREE_LINES` with *starts_ms*, read as the parent reads it.

        The track has a frame a second.
        """
        request = dataclasses.replace(THREE_LINES, starts_ms=starts_ms)
        sung = {0: 2, 1: 1, 6: 3, 8: 1, 9: 2}
        scores = [[-9.0] * 4 for _ in range(HELD_FRAMES)]
        for frame, row in enumerate(scores):
            row[sung.get(frame, 0)] = -0.1
        emissions = SimpleNamespace(shape=(HELD_FRAMES,), tolist=lambda: scores)
        found = (emissions, float(HELD_FRAMES), Levels(LOUD, LOUD))
        with (
            mock.patch.object(sy_child, "_emissions", return_value=found),
            mock.patch.object(sy_child, "_align", return_value=FREE),
        ):
            reply = sy_child._scored(None, (), request, Heard(30, 0.9))
        loaded = rq.load_reply(
            rq.dump_reply(reply), len(request.ids), held=starts_ms is not None
        )
        assert isinstance(loaded, rq.Reply), loaded
        return loaded
