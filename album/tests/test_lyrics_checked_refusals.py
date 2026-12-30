"""Tests for ``lyrics_checked`` refusing to record ``not found`` on provider refusals."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

_ALBUM_DIR = Path(__file__).resolve().parents[1]
if str(_ALBUM_DIR) not in sys.path:
    sys.path.insert(0, str(_ALBUM_DIR))
if str(_ALBUM_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_ALBUM_DIR / "src"))
if str(_ALBUM_DIR / "tests") not in sys.path:
    sys.path.insert(0, str(_ALBUM_DIR / "tests"))

import album as _album  # noqa: E402, F401 - puts shared libraries on sys.path
import fixtures  # noqa: E402 - sibling tests/ inserted above
import lyrics_checked  # noqa: E402 - sibling src/ inserted above
from lyrics_model import Source  # noqa: E402 - sibling src/ inserted above
from lyrics_records import (  # noqa: E402 - sibling src/ inserted above
    LyricsKind,
    ManifestTrack,
    OutcomeStatus,
    TrackOutcome,
)
from lyrics_refusal import ProviderRefusal, Refusal  # noqa: E402 - sibling src/


class CheckedRefusalCooldownTest(fixtures.IsolatedCase):
    """Partial provider outages must not stamp a 90-day ``not found`` cooldown."""

    def test_not_found_with_provider_refusals_is_not_recorded(self) -> None:
        env = {"XDG_STATE_HOME": str(self.tmp / "state")}
        album = self.tmp / "Album"
        album.mkdir()
        now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        refusal = ProviderRefusal(
            provider=Source.LRCLIB,
            step=LyricsKind.SYNCED,
            detail="HTTP 503",
            reason=Refusal.OVERLOADED,
            status=503,
        )
        tracks = (
            ManifestTrack(
                path="01 Outage.mp3",
                id3_version=None,
                before=None,
                after=TrackOutcome(
                    status=OutcomeStatus.NOT_FOUND,
                    refusals=(refusal,),
                ),
            ),
            ManifestTrack(
                path="02 CleanMiss.mp3",
                id3_version=None,
                before=None,
                after=TrackOutcome(status=OutcomeStatus.NOT_FOUND),
            ),
        )
        notices: list[str] = []
        lyrics_checked.record_album_run(
            album,
            tracks,
            now=now,
            environ=env,
            notice=notices.append,
        )
        self.assertEqual(notices, [])
        loaded = lyrics_checked.load_checked(lyrics_checked.checked_path(env))
        self.assertNotIn(lyrics_checked.track_key(album / "01 Outage.mp3"), loaded)
        self.assertEqual(
            loaded[lyrics_checked.track_key(album / "02 CleanMiss.mp3")].status,
            "not found",
        )
