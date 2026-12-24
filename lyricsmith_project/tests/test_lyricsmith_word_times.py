"""Whose a ``.ttml`` is, when it is stale, and that only a stale one of ours goes."""

from __future__ import annotations

import os
import errno
import string
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable
from pathlib import Path
from unittest import mock

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as hs

_SRC = str(Path(__file__).resolve().parents[1] / "src")
sys.path[:0] = [] if _SRC in sys.path else [_SRC]

import lyricsmith_word_times as wt  # noqa: E402 - follows sys.path bootstrap above

settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

LRC = b"[by:machine timed]\n[00:01.000]la la\n"
BODY = b"<tt>la la</tt>\n"
VERSION = b"0.7.0"
OURS = wt.sealed(VERSION.decode("ascii"), wt.digest(LRC), BODY)
_VERSION_AT = OURS.index(b"lyricsmith sync ") + len(b"lyricsmith sync ")
#: Where the version's bytes sit in `OURS`, and the characters a version may hold.
VERSION_RANGE = range(_VERSION_AT, _VERSION_AT + len(VERSION))
VERSION_BYTES = (string.ascii_letters + string.digits + ".+_").encode("ascii")


class MarkerTest(unittest.TestCase):
    """The marker is read back only from a file nobody has touched."""

    def test_a_sealed_file_gives_back_its_fingerprint(self) -> None:
        self.assertEqual(wt.read_marker(OURS), wt.digest(LRC))
        self.assertTrue(
            OURS.startswith(wt.DECLARATION + b"<!-- lyricsmith sync 0.7.0;")
        )
        self.assertTrue(OURS.endswith(b" -->\n" + BODY))

    def test_a_version_cannot_break_the_comment(self) -> None:
        for version in ("1.0--rc>1", "", "é\n"):
            with self.subTest(version=version):
                data = wt.sealed(version, wt.digest(LRC), BODY)
                self.assertEqual(wt.read_marker(data), wt.digest(LRC))
                self.assertEqual(ElementTree.fromstring(data).tag, "tt")

    def test_a_changed_byte_never_reads_as_the_same_file(self) -> None:
        for index in range(len(OURS)):
            if index in VERSION_RANGE:
                continue
            changed = bytearray(OURS)
            changed[index] ^= 1
            with self.subTest(index=index):
                # A person's, or one naming another .lrc, which makes it stale.
                self.assertNotEqual(wt.read_marker(bytes(changed)), wt.digest(LRC))

    def test_a_changed_version_is_ours_while_it_could_be_one(self) -> None:
        self.assertEqual(OURS[VERSION_RANGE.start : VERSION_RANGE.stop], VERSION)
        for index in VERSION_RANGE:
            for byte in range(256):
                changed = bytearray(OURS)
                changed[index] = byte
                named = wt.digest(LRC) if byte in VERSION_BYTES else None
                with self.subTest(index=index, byte=byte):
                    self.assertEqual(wt.read_marker(bytes(changed)), named)

    def test_a_byte_added_after_the_end_makes_it_a_persons(self) -> None:
        self.assertIsNone(wt.read_marker(OURS + b"\n"))

    @given(hs.binary(max_size=300), hs.booleans())
    def test_fuzz_read_marker(self, data: bytes, declared: bool) -> None:
        given_file = wt.DECLARATION + data if declared else data
        named = wt.read_marker(given_file)
        self.assertTrue(named is None or len(named) == 64)

    @given(hs.text(max_size=20), hs.binary(max_size=300))
    def test_what_is_sealed_is_read(self, version: str, body: bytes) -> None:
        self.assertEqual(
            wt.read_marker(wt.sealed(version, wt.digest(LRC), body)), wt.digest(LRC)
        )


class WordFileTest(unittest.TestCase):
    """Absent, current, stale, or a person's; and what each leaves on disk."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.audio = Path(scratch.name).resolve() / "01 A.mp3"
        self.lrc = self.audio.with_suffix(".lrc")
        self.ttml = self.audio.with_suffix(".ttml")
        self.lrc.write_bytes(LRC)
        self.ttml.write_bytes(OURS)

    def test_no_file_is_absent(self) -> None:
        self.ttml.unlink()
        self.assertIs(wt.word_file(self.audio), wt.WordFile.ABSENT)
        self.assertEqual(wt.drop_noted(self.audio), ())

    def test_a_current_file_stays(self) -> None:
        self.assertIs(wt.word_file(self.audio), wt.WordFile.CURRENT)
        self.assertEqual(wt.drop_noted(self.audio), ())
        self.assertEqual(self.ttml.read_bytes(), OURS)

    def test_a_changed_lrc_drops_it(self) -> None:
        self.lrc.write_bytes(LRC + b"[00:02.000]lo\n")
        self.assertIs(wt.word_file(self.audio), wt.WordFile.STALE)
        # The .lrc's own path names the same .ttml.
        self.assertEqual(
            wt.drop_noted(self.lrc),
            ("removed 01 A.ttml: its word times were of an earlier .lrc",),
        )
        self.assertFalse(self.ttml.exists())

    def test_a_changed_digit_of_the_lrc_hash_is_stale(self) -> None:
        at = OURS.index(b"lrc sha256 ") + len(b"lrc sha256 ")
        changed = bytearray(OURS)
        changed[at] = ord("1") if changed[at] == ord("0") else ord("0")
        self.ttml.write_bytes(changed)
        self.assertIs(wt.word_file(self.audio), wt.WordFile.STALE)

    def test_a_lrc_over_the_bound_never_matches(self) -> None:
        at_bound = b"x" * wt.MAX_LRC_BYTES
        self.lrc.write_bytes(at_bound)
        self.assertEqual(wt.lrc_digest(self.lrc), wt.digest(at_bound))
        self.lrc.write_bytes(at_bound + b"x")
        self.assertIsNone(wt.lrc_digest(self.lrc))

    def _drop_while(self, act: Callable[[], object]) -> tuple[str, ...]:
        """`drop_noted` of a stale file, with *act* run as its ``.lrc`` is read."""
        self.lrc.write_bytes(LRC + b"[00:02.000]lo\n")
        self.ttml.write_bytes(OURS)
        real = wt.read_regular

        def act_then_read(path: Path, limit: int, *, follow: bool) -> bytes:
            if path == self.lrc:
                act()
            return real(path, limit, follow=follow)

        with mock.patch.object(wt, "read_regular", side_effect=act_then_read):
            return wt.drop_noted(self.audio)

    def test_a_file_saved_over_it_while_checked_stays(self) -> None:
        short = b"<tt>a person's</tt>\n"
        # As long as the file it overwrites, so only the time of the write tells.
        same_size = short.ljust(len(OURS), b"\n")

        def replaced() -> None:
            saved = self.ttml.with_name("saved.ttml")
            saved.write_bytes(short)
            saved.replace(self.ttml)

        def rewritten() -> None:
            self.ttml.write_bytes(short)

        def rewritten_at_its_size() -> None:
            before = self.ttml.stat()
            self.ttml.write_bytes(same_size)
            # Stamped apart, for a file system whose clock is too coarse to tell.
            os.utime(self.ttml, ns=(before.st_atime_ns, before.st_mtime_ns + 10**9))
            after = self.ttml.stat()
            self.assertEqual(
                (after.st_ino, after.st_size), (before.st_ino, before.st_size)
            )

        for act, theirs in (
            (replaced, short),
            (rewritten, short),
            (rewritten_at_its_size, same_size),
        ):
            with self.subTest(act=act.__name__):
                self.assertEqual(self._drop_while(act), ())
                self.assertEqual(self.ttml.read_bytes(), theirs)

    def test_a_file_gone_while_checked_is_no_warning(self) -> None:
        self.assertEqual(self._drop_while(self.ttml.unlink), ())

    def test_a_name_with_no_room_for_the_suffix_has_none(self) -> None:
        # 255 bytes with .mp3, one over the file system's limit with .ttml.
        longest = self.audio.with_name("a" * 251 + ".mp3")
        self.assertEqual(wt.drop_noted(longest), ())

    def test_a_lrc_that_is_no_regular_file_drops_it(self) -> None:
        def missing() -> None:
            """Leave nothing under the .lrc's name."""

        def folder() -> None:
            self.lrc.mkdir()

        def link() -> None:
            kept = self.lrc.with_name("kept.lrc")
            kept.write_bytes(LRC)
            self.lrc.symlink_to(kept.name)

        for put in (missing, folder, link):
            with self.subTest(put=put.__name__):
                if self.lrc.is_dir():
                    self.lrc.rmdir()
                else:
                    self.lrc.unlink(missing_ok=True)
                put()
                self.ttml.write_bytes(OURS)
                self.assertTrue(wt.drop_stale(self.audio))

    def test_a_persons_file_is_never_removed(self) -> None:
        self.lrc.unlink()
        for data in (b"", b"<tt/>", OURS.replace(b"la la", b"lo lo")):
            with self.subTest(data=data[:8]):
                self.ttml.write_bytes(data)
                self.assertIs(wt.word_file(self.audio), wt.WordFile.THEIRS)
                self.assertFalse(wt.drop_stale(self.audio))
                self.assertEqual(self.ttml.read_bytes(), data)

    def test_a_link_and_a_folder_are_a_persons(self) -> None:
        self.lrc.unlink()
        kept = self.ttml.with_name("kept.ttml")
        self.ttml.replace(kept)
        self.ttml.symlink_to(kept.name)
        self.assertIs(wt.word_file(self.audio), wt.WordFile.THEIRS)
        self.ttml.unlink()
        self.ttml.mkdir()
        self.assertIs(wt.word_file(self.audio), wt.WordFile.THEIRS)

    def test_one_over_the_bound_is_a_persons(self) -> None:
        self.lrc.unlink()
        room = wt.MAX_TTML_BYTES - len(OURS) + len(BODY)
        at_bound = wt.sealed("0.7.0", wt.digest(LRC), b"x" * room)
        self.assertEqual(len(at_bound), wt.MAX_TTML_BYTES)
        self.ttml.write_bytes(at_bound)
        self.assertIs(wt.word_file(self.audio), wt.WordFile.STALE)
        over = wt.sealed("0.7.0", wt.digest(LRC), b"x" * (room + 1))
        self.ttml.write_bytes(over)
        self.assertIs(wt.word_file(self.audio), wt.WordFile.THEIRS)

    def test_a_failed_removal_is_a_warning(self) -> None:
        self.lrc.unlink()
        refused = OSError(errno.EACCES, "Permission denied")
        with mock.patch.object(Path, "unlink", side_effect=refused):
            lines = wt.drop_noted(self.audio)
        self.assertEqual(
            lines,
            ("warning: could not remove the stale 01 A.ttml: Permission denied",),
        )
        self.assertTrue(self.ttml.exists())

    def test_an_unreadable_lrc_leaves_it_and_warns(self) -> None:
        real = wt.read_regular

        def refuse_lrc(path: Path, limit: int, *, follow: bool) -> bytes:
            if path == self.lrc:
                raise OSError("could not read it")
            return real(path, limit, follow=follow)

        with mock.patch.object(wt, "read_regular", side_effect=refuse_lrc):
            lines = wt.drop_noted(self.audio)
        self.assertEqual(
            lines,
            ("warning: could not check whether 01 A.ttml is stale: could not read it",),
        )
        self.assertTrue(self.ttml.exists())


if __name__ == "__main__":
    unittest.main()
