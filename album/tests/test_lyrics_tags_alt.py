"""Multi-format tagging (FLAC, OGG, OPUS, M4A), discovery, manifest, backup, and undo."""

from __future__ import annotations

import os
import sys
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from mutagen import MutagenError

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent / "src")]

import alt_fixtures as af  # noqa: E402 - follows sys.path bootstrap above
import fixtures  # noqa: E402 - follows sys.path bootstrap above
import lyrics_album as la  # noqa: E402 - follows sys.path bootstrap above
import lyrics_backup as lb  # noqa: E402 - follows sys.path bootstrap above
import lyrics_manifest as lmf  # noqa: E402 - follows sys.path bootstrap above
import lyrics_model as lm  # noqa: E402 - follows sys.path bootstrap above
import lyrics_records as lr  # noqa: E402 - follows sys.path bootstrap above
import lyrics_silence as ls  # noqa: E402 - follows sys.path bootstrap above
import lyrics_tags as lt  # noqa: E402 - follows sys.path bootstrap above
import lyrics_undo as lu  # noqa: E402 - follows sys.path bootstrap above
from lyrics_files import NotRegularFileError  # noqa: E402 - follows bootstrap above
from lyrics_frames import UnencodableLyricsError  # noqa: E402 - follows bootstrap above
import manifest_builders as mb  # noqa: E402 - follows sys.path bootstrap above

_ALT_SUFFIXES = (".flac", ".ogg", ".opus", ".m4a")
_SYNCED = lm.SyncedLyrics(
    (lm.SyncedLine(1000, "First line"), lm.SyncedLine(2500, "Second"))
)
_PLAIN = lm.PlainLyrics("First line\nSecond")
_STARTED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


class AltFormatDiscoveryTest(fixtures.IsolatedCase):
    """Discovery and name predicates accept MP3, FLAC, M4A, OGG, and OPUS."""

    def test_track_name_predicate_accepts_supported_suffixes_only(self) -> None:
        for name in ("a.mp3", "a.FLAC", "a.m4a", "a.Ogg", "a.opus"):
            with self.subTest(name=name):
                self.assertTrue(lr.is_track_name(name))
        for name in ("a.wav", "a.lrc", "a.txt", ".mp3", "CD1/.flac", "noext"):
            with self.subTest(name=name):
                self.assertFalse(lr.is_track_name(name))
        self.assertTrue(lr.is_mp3_name("a.MP3"))
        self.assertFalse(lr.is_mp3_name("a.flac"))

    def test_discover_tracks_finds_all_supported_formats(self) -> None:
        album = self.tmp / "Album"
        fixtures.build_silent_mp3(album / "01.mp3", 1.0)
        for idx, suffix in enumerate(_ALT_SUFFIXES, start=2):
            af.build_alt_track(album / f"0{idx}{suffix}")
        (album / "06.wav").write_bytes(b"RIFF")
        (album / ".flac").write_bytes(b"fLaC")
        found = la.discover_tracks(album)
        names = [p.name for p in found.tracks]
        self.assertEqual(names, ["01.mp3", "02.flac", "03.ogg", "04.opus", "05.m4a"])

    def test_silence_whitelist_includes_all_supported_demuxers(self) -> None:
        allowed = set(ls.SILENCE_FORMAT_WHITELIST.split(","))
        self.assertTrue({"mp3", "wav", "flac", "mov", "ogg"}.issubset(allowed))


class AltTagsRoundTripTest(fixtures.IsolatedCase):
    """Read, write, strip, restore, and preflight on FLAC, OGG, OPUS, and M4A."""

    def test_read_tags_and_track_number_for_vorbis_formats(self) -> None:
        for suffix in (".flac", ".ogg", ".opus"):
            with self.subTest(suffix=suffix):
                path = af.build_alt_track(
                    self.tmp / f"t{suffix}",
                    seconds=12.0,
                    artist="  Artist ",
                    title="Title",
                    album="Album",
                    genres=("Rock", "  ", "Indie"),
                    tracknumber="3/12",
                    lyrics="[00:01.000]First line\n",
                    unsynced="Plain words",
                )
                tags = lt.read_tags(path)
                self.assertEqual(tags.artist, "  Artist ")
                self.assertEqual(tags.title, "Title")
                self.assertEqual(tags.album, "Album")
                self.assertEqual(tags.genres, ("Rock", "Indie"))
                self.assertIsNotNone(tags.duration_s)
                assert tags.duration_s is not None
                self.assertAlmostEqual(tags.duration_s, 12.0, delta=0.1)
                self.assertIsNone(tags.id3_version)
                self.assertEqual(len(tags.frames), 2)
                self.assertEqual(lt.read_track_number(path), "3/12")

    def test_read_tags_for_vorbis_plain_lyrics_tag_and_blank_fields(self) -> None:
        path = af.build_alt_track(
            self.tmp / "plain.flac",
            artist="   ",
            title=None,
            lyrics="Not timed at all",
            tracknumber="   ",
        )
        tags = lt.read_tags(path)
        self.assertIsNone(tags.artist)
        self.assertIsNone(tags.title)
        self.assertIsNone(lt.read_track_number(path))
        (frame,) = tags.frames
        self.assertIs(frame.kind, lm.FrameKind.USLT)
        self.assertEqual(frame.desc, "LYRICS")
        self.assertEqual(frame.payload, "Not timed at all")

    def test_read_tags_and_track_number_for_m4a(self) -> None:
        path = af.build_alt_track(
            self.tmp / "t.m4a",
            seconds=8.0,
            artist="Artist",
            title="Title",
            album="Album",
            genres=("Jazz",),
            trkn=(4, 10),
            lyrics="[00:01.000]First line\n",
        )
        tags = lt.read_tags(path)
        self.assertEqual(
            (tags.artist, tags.title, tags.album), ("Artist", "Title", "Album")
        )
        self.assertEqual(tags.genres, ("Jazz",))
        self.assertIsNone(tags.id3_version)
        self.assertEqual(lt.read_track_number(path), "4/10")
        (frame,) = tags.frames
        self.assertIs(frame.kind, lm.FrameKind.SYLT)
        self.assertEqual(frame.desc, "\xa9lyr")

        no_total = af.build_alt_track(
            self.tmp / "single.m4a", trkn=(5, 0), unsynced="Hi"
        )
        self.assertEqual(lt.read_track_number(no_total), "5")
        zero = af.build_alt_track(self.tmp / "zero.m4a", trkn=(0, 0))
        self.assertIsNone(lt.read_track_number(zero))
        no_trkn = af.build_alt_track(self.tmp / "notrkn.m4a", artist="Only Artist")
        self.assertIsNone(lt.read_track_number(no_trkn))

    def test_untagged_files_read_cleanly(self) -> None:
        for suffix in _ALT_SUFFIXES:
            with self.subTest(suffix=suffix):
                path = af.build_alt_track(
                    self.tmp / f"bare{suffix}", artist=None, title=None
                )
                tags = lt.read_tags(path)
                self.assertEqual(tags.frames, ())
                self.assertIsNone(tags.artist)
                self.assertIsNone(lt.read_track_number(path))
                self.assertFalse(lt.strip_lyrics(path))

    def test_write_skip_overwrite_and_strip(self) -> None:
        for suffix in _ALT_SUFFIXES:
            with self.subTest(suffix=suffix):
                path = af.build_alt_track(
                    self.tmp / f"rw{suffix}", artist="A", title="T"
                )
                lt.check_writable(path)
                self.assertTrue(lt.write_lyrics(path, _SYNCED, "eng"))
                self.assertFalse(lt.write_lyrics(path, _SYNCED, "eng"))
                tags = lt.read_tags(path)
                self.assertEqual(tags.artist, "A")
                self.assertEqual(lm.lyrics_from_frames(tags.frames, "eng"), _SYNCED)
                self.assertTrue(lt.write_lyrics(path, _PLAIN, "eng"))
                self.assertFalse(lt.write_lyrics(path, _PLAIN, "eng"))
                tags = lt.read_tags(path)
                self.assertEqual(lm.lyrics_from_frames(tags.frames, "eng"), _PLAIN)
                self.assertTrue(lt.strip_lyrics(path))
                self.assertFalse(lt.strip_lyrics(path))
                self.assertEqual(lt.read_tags(path).frames, ())
                self.assertEqual(lt.read_tags(path).artist, "A")

    def test_write_refuses_nul_and_surrogate_untouched(self) -> None:
        path = af.build_alt_track(self.tmp / "bad.flac")
        before = path.read_bytes()
        with self.assertRaises(UnencodableLyricsError):
            lt.write_lyrics(path, lm.PlainLyrics("a\x00b"), "eng")
        with self.assertRaises(UnencodableLyricsError):
            lt.write_lyrics(path, lm.PlainLyrics("a\ud800b"), "eng")
        self.assertEqual(path.read_bytes(), before)

    def test_restore_frames_and_mp3_none_version(self) -> None:
        mp3 = fixtures.build_silent_mp3(self.tmp / "a.mp3", 1.0)
        with self.assertRaises(lm.TagVersionError):
            lt.restore_frames(mp3, (), None)

        flac = af.build_alt_track(self.tmp / "a.flac")
        lt.restore_frames(
            flac,
            (
                lm.FrameRecord(
                    lm.FrameKind.SYLT,
                    "",
                    "",
                    3,
                    lm.SYLT_MILLISECONDS,
                    1,
                    (lm.SyltEntry("Line", 500),),
                ),
                lm.FrameRecord(lm.FrameKind.USLT, "", "", 3, None, None, "Line"),
            ),
            None,
        )
        self.assertEqual(
            lm.lyrics_from_frames(lt.read_tags(flac).frames, "eng"),
            lm.SyncedLyrics((lm.SyncedLine(500, "Line"),)),
        )
        lt.restore_frames(flac, (), None)
        self.assertEqual(lt.read_tags(flac).frames, ())

        m4a = af.build_alt_track(self.tmp / "a.m4a")
        lt.restore_frames(
            m4a,
            (lm.FrameRecord(lm.FrameKind.USLT, "", "\xa9lyr", 3, None, None, "Hi"),),
            None,
        )
        self.assertEqual(
            lm.lyrics_from_frames(lt.read_tags(m4a).frames, "eng"),
            lm.PlainLyrics("Hi"),
        )

    def test_errors_on_corrupt_oserror_fifo_and_readback_mismatch(self) -> None:
        import lyrics_tags_alt as lta

        corrupt = self.tmp / "corrupt.flac"
        corrupt.write_bytes(b"not flac")
        with self.assertRaises(MutagenError):
            lt.read_tags(corrupt)

        path = af.build_alt_track(self.tmp / "err.flac")
        with mock.patch.object(
            lta, "open_regular", side_effect=PermissionError("nope")
        ):
            with self.assertRaises(MutagenError):
                lta._save_raw(path, {"unsyncedlyrics": ["x"]})
        with mock.patch.object(
            lta, "open_regular", side_effect=NotRegularFileError("fifo")
        ):
            with self.assertRaises(NotRegularFileError):
                lta._save_raw(path, {"unsyncedlyrics": ["x"]})

        with mock.patch.object(lta, "_save_raw", return_value=None):
            with self.assertRaises(lm.ReadBackError):
                lt.write_lyrics(path, _PLAIN, "eng")

        if hasattr(os, "mkfifo"):
            fifo = self.tmp / "pipe.flac"
            os.mkfifo(fifo)
            with self.assertRaises(NotRegularFileError):
                lt.check_writable(fifo)


class AltManifestBackupUndoTest(fixtures.IsolatedCase):
    """Manifest validation, backup stem collisions, and undo for non-MP3 tracks."""

    def test_manifest_accepts_alt_frames_without_id3_and_rejects_id3_on_alt(
        self,
    ) -> None:
        doc = mb.document()
        track = mb.first_track(doc)
        track["path"] = "01 Song.flac"
        track["id3_version"] = None
        parsed = lmf.parse_manifest(mb.encode(doc))
        self.assertEqual(parsed.tracks[0].path, "01 Song.flac")
        self.assertIsNone(parsed.tracks[0].id3_version)

        track["id3_version"] = [2, 4]
        with self.assertRaisesRegex(lm.ManifestSchemaError, "not an MP3"):
            lmf.parse_manifest(mb.encode(doc))

    def test_backup_refuses_stem_collision_between_mp3_and_flac(self) -> None:
        album = self.tmp / "Album"
        mp3 = fixtures.build_silent_mp3(album / "01 Song.mp3", 1.0)
        flac = af.build_alt_track(album / "01 Song.flac")
        manifest = lb.back_up_album(
            album,
            (mp3, flac),
            lang="eng",
            genius=lr.GeniusState.ABSENT,
            started=_STARTED,
        )
        self.assertIsNotNone(manifest.tracks[0].before)
        self.assertIsNone(manifest.tracks[1].before)
        assert manifest.tracks[1].after is not None
        assert manifest.tracks[1].after.error is not None
        self.assertEqual(manifest.tracks[1].after.error.exc_type, "FileExistsError")

    def test_backup_refuses_case_folded_stem_collision_across_formats(self) -> None:
        album = self.tmp / "AlbumCase"
        flac = af.build_alt_track(album / "Song.flac", unsynced="First lyrics")
        mp3 = fixtures.build_silent_mp3(album / "song.mp3", 1.0)
        manifest = lb.back_up_album(
            album,
            (flac, mp3),
            lang="eng",
            genius=lr.GeniusState.ABSENT,
            started=_STARTED,
        )
        first, second = manifest.tracks
        self.assertIsNotNone(first.before)
        self.assertIsNone(second.before)
        assert second.after is not None
        assert second.after.error is not None
        self.assertEqual(second.after.error.exc_type, "FileExistsError")

    def test_restore_frames_rejects_unknown_vorbis_key_before_opening(self) -> None:
        import lyrics_tags_alt as lta

        flac = af.build_alt_track(self.tmp / "guarded.flac", artist="Original")
        bad = (lm.FrameRecord(lm.FrameKind.USLT, "", "artist", 3, None, None, "Evil"),)
        with mock.patch.object(lta, "open_regular") as opener:
            with self.assertRaisesRegex(ValueError, "unsupported Vorbis lyrics key"):
                lt.restore_frames(flac, bad, None)
        opener.assert_not_called()
        self.assertEqual(lt.read_tags(flac).artist, "Original")

    def test_undo_restores_or_strips_alt_tracks(self) -> None:
        album = self.tmp / "Album"
        with_lyrics = af.build_alt_track(
            album / "01 One.flac", lyrics="[00:01.000]Old\n", unsynced="Old"
        )
        bare = af.build_alt_track(album / "02 Two.m4a", artist=None, title=None)
        manifest = lb.back_up_album(
            album,
            (with_lyrics, bare),
            lang="eng",
            genius=lr.GeniusState.ABSENT,
            started=_STARTED,
        )
        run_dir = lb.run_folder(album, manifest.run_id)
        lt.write_lyrics(with_lyrics, _PLAIN, "eng")
        lt.write_lyrics(bare, _PLAIN, "eng")
        report = lu.undo_run(album, run_dir, manifest, newest=True, track=None)
        self.assertFalse(report.has_errors)
        self.assertEqual(
            lm.lyrics_from_frames(lt.read_tags(with_lyrics).frames, "eng"),
            lm.SyncedLyrics((lm.SyncedLine(1000, "Old"),)),
        )
        self.assertEqual(lt.read_tags(bare).frames, ())
        # Second undo when already matching backup returns UNCHANGED without saving.
        second = lu.undo_run(album, run_dir, manifest, newest=True, track=None)
        self.assertEqual(
            [t.status for t in second.tracks],
            [lr.UndoStatus.UNCHANGED, lr.UndoStatus.UNCHANGED],
        )


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    unittest.main()
