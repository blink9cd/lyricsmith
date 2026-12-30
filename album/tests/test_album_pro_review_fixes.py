"""Regression tests for Round 1 Pro Review fixes in `album/`."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ALBUM_TESTS = Path(__file__).resolve().parent
_ALBUM_SRC = _ALBUM_TESTS.parent / "src"
for _entry in (str(_ALBUM_TESTS), str(_ALBUM_SRC)):
    if _entry not in sys.path:  # pragma: no cover - import bootstrap
        sys.path.insert(0, _entry)

import lyrics_located  # noqa: E402, F401 - puts shared libraries on sys.path
import ak_summary  # noqa: E402
import fixtures  # noqa: E402
import lyrics_check  # noqa: E402
import lyrics_checked  # noqa: E402
import lyrics_genius  # noqa: E402
import lyrics_providers  # noqa: E402
import lyrics_summary  # noqa: E402
import requests  # noqa: E402
from lyrics_model import PlainLyrics, Source  # noqa: E402
from lyrics_records import (  # noqa: E402
    LyricsKind,
    ManifestTrack,
    OutcomeStatus,
    ProviderRefusal,
    TrackOutcome,
)
from lyrics_refusal import Refusal  # noqa: E402
from lyrics_run import RunReport  # noqa: E402


class AlbumProReviewFixesTest(fixtures.IsolatedCase):
    """Targeted regression tests for album Round 1 Pro Review findings."""

    def test_refetch_untimed_with_refusals_does_not_reset_cooldown(self) -> None:
        track = ManifestTrack(
            path="01.mp3",
            id3_version=None,
            before=None,
            after=TrackOutcome(
                status=OutcomeStatus.KEPT_EXISTING,
                kind=LyricsKind.UNSYNCED,
                refetch_untimed=True,
                refusals=(
                    ProviderRefusal(
                        Source.LRCLIB,
                        LyricsKind.UNSYNCED,
                        "HTTP 503",
                        Refusal.OVERLOADED,
                        503,
                    ),
                ),
            ),
        )
        self.assertIsNone(lyrics_checked._record_status(track))

        clean = ManifestTrack(
            path="01.mp3",
            id3_version=None,
            before=None,
            after=TrackOutcome(
                status=OutcomeStatus.KEPT_EXISTING,
                kind=LyricsKind.UNSYNCED,
                refetch_untimed=True,
                refusals=(),
            ),
        )
        self.assertEqual(lyrics_checked._record_status(clean), "untimed")

    def test_load_checked_rejects_unknown_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checked.json"
            payload = {
                "schema": 1,
                "tracks": {
                    "/a/01.mp3": {
                        "checked": "2026-01-01T00:00:00Z",
                        "status": "invented",
                    }
                },
            }
            path.write_text(json.dumps(payload), encoding="utf-8", newline="\n")
            with self.assertRaises(lyrics_checked.CheckedError):
                lyrics_checked.load_checked(path)

    def test_subnormal_duration_and_non_finite_shown_are_safe(self) -> None:
        lyrics = PlainLyrics("one two three four five")
        self.assertIsNone(lyrics_check.too_many_words(lyrics, 1e-320))
        self.assertIsNone(lyrics_check._usable_duration(0.0005))
        self.assertEqual(lyrics_check.shown(float("inf")), "inf")

    def test_redirect_statuses_exclude_304_not_modified(self) -> None:
        self.assertNotIn(304, lyrics_providers.REDIRECT_STATUSES)
        self.assertIn(301, lyrics_providers.REDIRECT_STATUSES)
        resp = requests.Response()
        resp.status_code = 304
        resp.url = "https://genius.com/song"
        # 304 without Location header must not raise redirect refused.
        lyrics_genius.refuse_foreign_redirect(resp)

    def test_backup_footer_quotes_for_windows_and_posix(self) -> None:
        report = RunReport(run_id="20260101T000000Z", tracks=())
        album = Path("My Album")
        with mock.patch.object(ak_summary.os, "name", "nt"):
            line = lyrics_summary._backup_footer(report, album, "lyricsmith album")
            self.assertIn('--album "My Album" --mode undo', line)
        with mock.patch.object(ak_summary.os, "name", "posix"):
            line = lyrics_summary._backup_footer(report, album, "lyricsmith album")
            self.assertIn("--album 'My Album' --mode undo", line)


if __name__ == "__main__":  # pragma: no cover - direct runner
    unittest.main()
