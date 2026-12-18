"""A fix's removal withheld because another source agrees, as a sweep counts it.

The album tool records such a track ``kept existing``, its removal withheld with a
reason opening ``another source agrees``. The sweep's tally counts it among the
withheld and on its own (``agreed``), the ledger writes and reads that count back (a
line from before it reads 0), and the final report's ``removal withheld:`` line names
it apart, as the album summary does. An album whose open tracks were all agreed is
done. Nothing here runs a process; every value is invented.
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402, F401 - its bootstrap puts src/ and the album tool on the path
import album  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_outcomes  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_records as lr  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_child  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_fixtures as sf  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_ledger as sl  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_outcome  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_tally  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_totals  # noqa: E402 - import follows the sys.path bootstrap above
from sweep_tally import Counts  # noqa: E402 - import follows the sys.path bootstrap above

#: A track a fix kept because a provider's answer agreed with its text.
_AGREED = lr.TrackOutcome(
    lr.OutcomeStatus.KEPT_EXISTING,
    withheld=f"{lyrics_outcomes.ANOTHER_SOURCE_AGREES} (Genius, similarity 0.973)",
)
_HELD = lr.TrackOutcome(
    lr.OutcomeStatus.KEPT_EXISTING, withheld=lyrics_outcomes.HELD_FOR_GENIUS
)
_ENTRY = sl.LedgerEntry(
    "Artist/Album",
    "20261019T120000Z",
    0,
    sl.Outcome.DONE,
    "2026-10-19T09:30:00+00:00",
    counts=Counts(kept=3, withheld=3, held=1, agreed=2),
)


def _parsed(document: dict[str, object]) -> sl.LedgerEntry:
    """*document* parsed as an album's entry."""
    record = sl.parse_record(json.dumps(document))
    assert isinstance(record, sl.LedgerEntry)
    return record


class TallyTest(sf.IsolatedCase):
    """The tally counts an agreed track among the withheld and on its own."""

    def test_an_agreed_album_is_counted_and_done(self) -> None:
        tally = sweep_tally.tally_manifest(sf.manifest_of(_AGREED, _HELD))
        counts = tally.counts
        self.assertEqual((counts.withheld, counts.held, counts.agreed), (2, 1, 1))
        self.assertFalse(tally.refused)
        ended = sweep_outcome.outcome_of(
            sweep_child.ChildResult(album.EXIT_OK),
            tally,
            offline=False,
            fix_text=True,
            no_run=False,
        )
        self.assertEqual(ended, sl.Outcome.DONE)


class LedgerTest(sf.IsolatedCase):
    """The agreed count round-trips, and a line from before it reads 0."""

    def test_the_agreed_count_round_trips(self) -> None:
        line = sl.encode_record(_ENTRY)
        counts = json.loads(line)["counts"]
        self.assertEqual(counts["agreed"], 2)
        self.assertEqual(sl.parse_record(line), _ENTRY)

    def test_an_older_line_reads_agreed_as_zero(self) -> None:
        document = json.loads(sl.encode_record(_ENTRY))
        del document["counts"]["agreed"]
        entry = _parsed(document)
        assert entry.counts is not None
        self.assertEqual(entry.counts.agreed, 0)
        self.assertEqual((entry.counts.withheld, entry.counts.held), (3, 1))

    def test_a_negative_agreed_count_is_refused(self) -> None:
        document = json.loads(sl.encode_record(_ENTRY))
        document["counts"]["agreed"] = -1
        with self.assertRaises(sl.LedgerLineError):
            _parsed(document)


class TotalsTest(sf.IsolatedCase):
    """The report's line sums the agreed over every visit and names it apart."""

    def test_the_agreed_total_is_named_on_the_withheld_line(self) -> None:
        other = replace(_ENTRY, album="Artist/Other", counts=Counts(kept=1, withheld=1))
        categories = sweep_totals.sum_categories([_ENTRY, other])
        self.assertEqual(categories.agreed, 2)
        self.assertIn(
            "removal withheld: spoken word 1, held for Genius 1, another source agrees 2",
            sweep_totals.total_lines([_ENTRY, other]),
        )
