"""Tests for ``lyrics_checked``: per-track last-checked history and due checks."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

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
from lyrics_records import (  # noqa: E402 - sibling src/ inserted above
    LyricsKind,
    ManifestTrack,
    OutcomeStatus,
    TrackOutcome,
)


def _track(
    name: str,
    status: OutcomeStatus | None,
    *,
    kind: LyricsKind | None = None,
    refetch_untimed: bool = False,
) -> ManifestTrack:
    outcome = (
        None
        if status is None
        else TrackOutcome(status=status, kind=kind, refetch_untimed=refetch_untimed)
    )
    return ManifestTrack(path=name, id3_version=None, before=None, after=outcome)


class CheckedHistoryTest(fixtures.IsolatedCase):
    """Reading, writing, updating, and querying ``checked.json``."""

    def setUp(self) -> None:
        super().setUp()
        self.root = self.tmp
        self.env = {"XDG_STATE_HOME": str(self.root / "state")}
        self.album = self.root / "Album"
        self.album.mkdir()
        self.now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)

    def test_absent_file_loads_empty_and_round_trips_records(self) -> None:
        path = lyrics_checked.checked_path(self.env)
        self.assertEqual(lyrics_checked.load_checked(path), {})
        t1 = self.album / "01 A.mp3"
        t1.write_bytes(b"mp3")
        key = lyrics_checked.track_key(t1)
        records = {key: lyrics_checked.CheckedRecord(self.now, "not found")}
        lyrics_checked.save_checked(path, records)
        loaded = lyrics_checked.load_checked(path)
        self.assertEqual(loaded, records)

    def test_load_checked_rejects_corrupt_oversized_or_bad_schema(self) -> None:
        path = lyrics_checked.checked_path(self.env)
        path.parent.mkdir(parents=True)
        path.mkdir()
        with self.assertRaises(lyrics_checked.CheckedError):
            lyrics_checked.load_checked(path)
        path.rmdir()
        path.write_text("{not json", encoding="utf-8", newline="\n")
        with self.assertRaises(lyrics_checked.CheckedError):
            lyrics_checked.load_checked(path)
        path.write_text(
            json.dumps({"schema": 99, "tracks": {}}), encoding="utf-8", newline="\n"
        )
        with self.assertRaises(lyrics_checked.CheckedError):
            lyrics_checked.load_checked(path)
        path.write_text(
            json.dumps({"schema": 1, "tracks": []}), encoding="utf-8", newline="\n"
        )
        with self.assertRaises(lyrics_checked.CheckedError):
            lyrics_checked.load_checked(path)
        path.write_text(
            json.dumps({"schema": 1, "tracks": {"/a": {"checked": 123}}}),
            encoding="utf-8",
            newline="\n",
        )
        with self.assertRaises(lyrics_checked.CheckedError):
            lyrics_checked.load_checked(path)
        path.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "tracks": {"/a": {"checked": "bad-ts", "status": "not found"}},
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        with self.assertRaises(lyrics_checked.CheckedError):
            lyrics_checked.load_checked(path)
        # Naive timestamp is normalized to UTC.
        path.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "tracks": {
                        "/a": {"checked": "2026-01-01T00:00:00", "status": "not found"}
                    },
                }
            ),
            encoding="utf-8",
            newline="\n",
        )
        loaded = lyrics_checked.load_checked(path)
        self.assertEqual(loaded["/a"].checked.tzinfo, timezone.utc)
        # Oversized file is rejected.
        with mock.patch.object(lyrics_checked, "MAX_CHECKED_BYTES", 8):
            with self.assertRaises(lyrics_checked.CheckedError):
                lyrics_checked.load_checked(path)

    def test_record_album_run_updates_and_removes_synced_tracks(self) -> None:
        notices: list[str] = []
        tracks = (
            _track("01 Missing.mp3", OutcomeStatus.NOT_FOUND),
            _track("02 Untimed.mp3", OutcomeStatus.WRITTEN, kind=LyricsKind.UNSYNCED),
            _track("03 Silent.mp3", OutcomeStatus.SILENT),
            _track("04 Inst.mp3", OutcomeStatus.NO_LYRICS_EXPECTED),
            _track("05 Synced.mp3", OutcomeStatus.WRITTEN, kind=LyricsKind.SYNCED),
            _track("06 Unreached.mp3", None),
            _track("07 Error.mp3", OutcomeStatus.ERROR),
            _track("08 UnknownKind.mp3", OutcomeStatus.WRITTEN, kind=None),
        )
        lyrics_checked.record_album_run(
            self.album, tracks, now=self.now, environ=self.env, notice=notices.append
        )
        self.assertEqual(notices, [])
        loaded = lyrics_checked.load_checked(lyrics_checked.checked_path(self.env))
        self.assertEqual(
            loaded[lyrics_checked.track_key(self.album / "01 Missing.mp3")].status,
            "not found",
        )
        self.assertEqual(
            loaded[lyrics_checked.track_key(self.album / "02 Untimed.mp3")].status,
            "untimed",
        )
        self.assertEqual(
            loaded[lyrics_checked.track_key(self.album / "03 Silent.mp3")].status,
            "silent",
        )
        self.assertEqual(
            loaded[lyrics_checked.track_key(self.album / "04 Inst.mp3")].status,
            "no lyrics expected",
        )
        self.assertNotIn(lyrics_checked.track_key(self.album / "05 Synced.mp3"), loaded)
        # When a previously missing track gains synced lyrics, it is removed.
        lyrics_checked.record_album_run(
            self.album,
            (_track("01 Missing.mp3", OutcomeStatus.WRITTEN, kind=LyricsKind.SYNCED),),
            now=self.now,
            environ=self.env,
            notice=notices.append,
        )
        loaded2 = lyrics_checked.load_checked(lyrics_checked.checked_path(self.env))
        self.assertNotIn(
            lyrics_checked.track_key(self.album / "01 Missing.mp3"), loaded2
        )

    def test_record_album_run_warns_on_load_or_save_error_and_skips_noops(self) -> None:
        notices: list[str] = []
        # No-op run writes nothing (error-only, and synced track absent from records).
        lyrics_checked.record_album_run(
            self.album,
            (_track("01 Err.mp3", OutcomeStatus.ERROR),),
            now=self.now,
            environ=self.env,
            notice=notices.append,
        )
        self.assertFalse(lyrics_checked.checked_path(self.env).exists())
        lyrics_checked.record_album_run(
            self.album,
            (
                _track(
                    "02 FreshSynced.mp3", OutcomeStatus.WRITTEN, kind=LyricsKind.SYNCED
                ),
            ),
            now=self.now,
            environ=self.env,
            notice=notices.append,
        )
        self.assertFalse(lyrics_checked.checked_path(self.env).exists())
        # Corrupt file warns and does not raise.
        path = lyrics_checked.checked_path(self.env)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("bad", encoding="utf-8", newline="\n")
        lyrics_checked.record_album_run(
            self.album,
            (_track("01 A.mp3", OutcomeStatus.NOT_FOUND),),
            now=self.now,
            environ=self.env,
            notice=notices.append,
        )
        self.assertTrue(any("not updated" in line for line in notices))
        path.unlink()
        notices.clear()
        with mock.patch.object(
            lyrics_checked, "save_checked", side_effect=OSError("disk full")
        ):
            lyrics_checked.record_album_run(
                self.album,
                (_track("01 A.mp3", OutcomeStatus.NOT_FOUND),),
                now=self.now,
                environ=self.env,
                notice=notices.append,
            )
        self.assertTrue(any("not saved" in line for line in notices))

    def test_is_due_honors_cooldown_skipped_statuses_and_ignore_history(self) -> None:
        self.assertTrue(lyrics_checked.is_due(None, now=self.now, since_days=90))
        recent = lyrics_checked.CheckedRecord(
            self.now - timedelta(days=10), "not found"
        )
        old = lyrics_checked.CheckedRecord(self.now - timedelta(days=91), "not found")
        silent = lyrics_checked.CheckedRecord(self.now - timedelta(days=200), "silent")
        self.assertFalse(lyrics_checked.is_due(recent, now=self.now, since_days=90))
        self.assertTrue(lyrics_checked.is_due(old, now=self.now, since_days=90))
        self.assertFalse(lyrics_checked.is_due(silent, now=self.now, since_days=90))
        self.assertTrue(
            lyrics_checked.is_due(
                recent, now=self.now, since_days=90, ignore_history=True
            )
        )
        self.assertTrue(
            lyrics_checked.is_due(
                silent, now=self.now, since_days=90, ignore_history=True
            )
        )

    def test_refetch_untimed_kept_existing_records_untimed_leaving_errors_untouched(
        self,
    ) -> None:
        notices: list[str] = []
        tracks = (
            _track(
                "01 Refetched.mp3", OutcomeStatus.KEPT_EXISTING, refetch_untimed=True
            ),
            _track(
                "02 PlainKept.mp3", OutcomeStatus.KEPT_EXISTING, refetch_untimed=False
            ),
            _track("03 Failed.mp3", OutcomeStatus.ERROR, refetch_untimed=True),
        )
        lyrics_checked.record_album_run(
            self.album, tracks, now=self.now, environ=self.env, notice=notices.append
        )
        self.assertEqual(notices, [])
        loaded = lyrics_checked.load_checked(lyrics_checked.checked_path(self.env))
        self.assertEqual(
            loaded[lyrics_checked.track_key(self.album / "01 Refetched.mp3")].status,
            "untimed",
        )
        self.assertNotIn(
            lyrics_checked.track_key(self.album / "02 PlainKept.mp3"), loaded
        )
        self.assertNotIn(lyrics_checked.track_key(self.album / "03 Failed.mp3"), loaded)

    def test_record_not_found_false_omits_not_found_but_keeps_other_updates(
        self,
    ) -> None:
        notices: list[str] = []
        lyrics_checked.record_album_run(
            self.album,
            (_track("01 WasMissing.mp3", OutcomeStatus.NOT_FOUND),),
            now=self.now,
            environ=self.env,
            notice=notices.append,
        )
        lyrics_checked.record_album_run(
            self.album,
            (
                _track(
                    "01 WasMissing.mp3", OutcomeStatus.WRITTEN, kind=LyricsKind.SYNCED
                ),
                _track("02 PartialMiss.mp3", OutcomeStatus.NOT_FOUND),
                _track(
                    "03 Untimed.mp3", OutcomeStatus.WRITTEN, kind=LyricsKind.UNSYNCED
                ),
            ),
            now=self.now,
            environ=self.env,
            notice=notices.append,
            record_not_found=False,
        )
        loaded = lyrics_checked.load_checked(lyrics_checked.checked_path(self.env))
        self.assertNotIn(
            lyrics_checked.track_key(self.album / "01 WasMissing.mp3"), loaded
        )
        self.assertNotIn(
            lyrics_checked.track_key(self.album / "02 PartialMiss.mp3"), loaded
        )
        self.assertEqual(
            loaded[lyrics_checked.track_key(self.album / "03 Untimed.mp3")].status,
            "untimed",
        )

    def test_record_album_run_locks_checked_json_and_handles_contention(self) -> None:
        import run_lock

        path = lyrics_checked.checked_path(self.env)
        lock_file = lyrics_checked.checked_lock_path(path)
        notices: list[str] = []
        # Contended lock held by another holder times out with a warning.
        held = run_lock.acquire(lock_file, private=True)
        self.assertIsNotNone(held)
        assert held is not None
        try:
            with (
                mock.patch.object(lyrics_checked, "_LOCK_ATTEMPTS", 2),
                mock.patch.object(lyrics_checked, "_LOCK_RETRY_S", 0.0),
            ):
                lyrics_checked.record_album_run(
                    self.album,
                    (_track("01 A.mp3", OutcomeStatus.NOT_FOUND),),
                    now=self.now,
                    environ=self.env,
                    notice=notices.append,
                )
        finally:
            held.release()
        self.assertTrue(any("not updated" in line for line in notices))
        self.assertFalse(path.exists())
        # OSError acquiring lock warns cleanly without raising.
        notices.clear()
        with mock.patch.object(
            lyrics_checked.run_lock, "acquire", side_effect=OSError("locked out")
        ):
            lyrics_checked.record_album_run(
                self.album,
                (_track("01 A.mp3", OutcomeStatus.NOT_FOUND),),
                now=self.now,
                environ=self.env,
                notice=notices.append,
            )
        self.assertTrue(any("not updated" in line for line in notices))

    def test_record_album_run_catches_read_back_error_and_warns(self) -> None:
        from ak_errors import ReadBackError

        notices: list[str] = []
        with mock.patch.object(
            lyrics_checked, "save_checked", side_effect=ReadBackError("mismatch")
        ):
            lyrics_checked.record_album_run(
                self.album,
                (_track("01 A.mp3", OutcomeStatus.NOT_FOUND),),
                now=self.now,
                environ=self.env,
                notice=notices.append,
            )
        self.assertTrue(any("not saved" in line for line in notices))

    def test_provider_modes_skips_only_providers_and_suppresses_not_found_on_no_flags(
        self,
    ) -> None:
        import argparse
        import lyrics_provider_modes

        self.assertTrue(
            lyrics_provider_modes._has_omitted_providers(
                argparse.Namespace(no_genius=True)
            )
        )
        self.assertFalse(
            lyrics_provider_modes._has_omitted_providers(
                argparse.Namespace(
                    no_genius=False,
                    no_netease=False,
                    no_bandcamp=False,
                    no_youtube_music=False,
                    no_tekstowo=False,
                )
            )
        )
        with mock.patch.object(lyrics_checked, "record_album_run") as mock_record:
            # --only-providers skips checked.json completely.
            lyrics_provider_modes._maybe_record_checked(
                argparse.Namespace(offline=False, only_providers=("lrclib",)),
                self.album,
                (),
                now=self.now,
                environ=self.env,
                notice=lambda _: None,
            )
            mock_record.assert_not_called()
            # --no-genius records with record_not_found=False.
            lyrics_provider_modes._maybe_record_checked(
                argparse.Namespace(offline=False, only_providers=None, no_genius=True),
                self.album,
                (),
                now=self.now,
                environ=self.env,
                notice=lambda _: None,
            )
            mock_record.assert_called_once()
            self.assertFalse(mock_record.call_args.kwargs["record_not_found"])
            # Full provider run records with record_not_found=True.
            mock_record.reset_mock()
            lyrics_provider_modes._maybe_record_checked(
                argparse.Namespace(offline=False, only_providers=None),
                self.album,
                (),
                now=self.now,
                environ=self.env,
                notice=lambda _: None,
            )
            mock_record.assert_called_once()
            self.assertTrue(mock_record.call_args.kwargs["record_not_found"])
            # Explicit --lang is forwarded to record_album_run.
            mock_record.reset_mock()
            lyrics_provider_modes._maybe_record_checked(
                argparse.Namespace(offline=False, only_providers=None, lang="fra"),
                self.album,
                (),
                now=self.now,
                environ=self.env,
                notice=lambda _: None,
            )
            mock_record.assert_called_once()
            self.assertEqual(mock_record.call_args.kwargs["lang"], "fra")

    def test_lang_keying_isolates_cooldowns_and_reads_legacy_entries(self) -> None:
        notices: list[str] = []
        track = self.album / "01 Shared.mp3"
        track.write_bytes(b"mp3")
        lyrics_checked.record_album_run(
            self.album,
            (_track("01 Shared.mp3", OutcomeStatus.NOT_FOUND),),
            now=self.now - timedelta(days=10),
            environ=self.env,
            notice=notices.append,
            lang="eng",
        )
        lyrics_checked.record_album_run(
            self.album,
            (_track("01 Shared.mp3", OutcomeStatus.WRITTEN, kind=LyricsKind.UNSYNCED),),
            now=self.now,
            environ=self.env,
            notice=notices.append,
            lang="fra",
        )
        loaded = lyrics_checked.load_checked(lyrics_checked.checked_path(self.env))
        eng_rec = lyrics_checked.lookup_record(loaded, track, lang="eng")
        fra_rec = lyrics_checked.lookup_record(loaded, track, lang="fra")
        self.assertIsNotNone(eng_rec)
        self.assertIsNotNone(fra_rec)
        assert eng_rec is not None and fra_rec is not None
        self.assertEqual(eng_rec.status, "not found")
        self.assertEqual(fra_rec.status, "untimed")
        self.assertIsNone(lyrics_checked.lookup_record(loaded, track, lang="deu"))
        # Legacy unkeyed realpath entry is still read conservatively when lang-keyed is absent.
        legacy_track = self.album / "02 Legacy.mp3"
        legacy_track.write_bytes(b"mp3")
        legacy_key = str(legacy_track.resolve())
        loaded[legacy_key] = lyrics_checked.CheckedRecord(self.now, "not found")
        legacy_rec = lyrics_checked.lookup_record(loaded, legacy_track, lang="eng")
        self.assertIsNotNone(legacy_rec)
        assert legacy_rec is not None
        self.assertEqual(legacy_rec.status, "not found")
        self.assertIsNone(
            lyrics_checked.lookup_record(loaded, legacy_track, lang="fra")
        )
        # Syncing under default lang clears a legacy unkeyed entry; non-default leaves it.
        lyrics_checked.save_checked(lyrics_checked.checked_path(self.env), loaded)
        lyrics_checked.record_album_run(
            self.album,
            (_track("02 Legacy.mp3", OutcomeStatus.WRITTEN, kind=LyricsKind.SYNCED),),
            now=self.now,
            environ=self.env,
            notice=notices.append,
            lang="fra",
        )
        after_fra = lyrics_checked.load_checked(lyrics_checked.checked_path(self.env))
        self.assertIn(legacy_key, after_fra)
        lyrics_checked.record_album_run(
            self.album,
            (_track("02 Legacy.mp3", OutcomeStatus.WRITTEN, kind=LyricsKind.SYNCED),),
            now=self.now,
            environ=self.env,
            notice=notices.append,
            lang="eng",
        )
        after_eng = lyrics_checked.load_checked(lyrics_checked.checked_path(self.env))
        self.assertNotIn(legacy_key, after_eng)
        # Default lock retry window is 10 seconds.
        self.assertAlmostEqual(
            lyrics_checked._LOCK_ATTEMPTS * lyrics_checked._LOCK_RETRY_S, 10.0
        )
