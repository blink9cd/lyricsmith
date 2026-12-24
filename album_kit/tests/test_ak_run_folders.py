"""Tests for `ak_run_folders`: run-ID parsing, link guards, and run selection.

Every test operates inside a temporary directory and uses a custom `ToolLayout` so
nothing depends on hardcoded folder or lock names.
"""

from __future__ import annotations

import os
import re
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

settings.register_profile(
    "album_kit_deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("album_kit_deterministic")

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_errors  # noqa: E402 - import follows the sys.path bootstrap above
import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above
import ak_run_folders as rf  # noqa: E402 - import follows the sys.path bootstrap above

_LAYOUT = ak_layout.ToolLayout(
    tool_name="sample_tool",
    run_folder_name=".sample_tool",
    is_track_name=lambda name: name.lower().endswith(".flac"),
    lock_name="album.lock",
)


class _TempCase(unittest.TestCase):
    """Base test case providing a resolved temporary directory."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tmp = Path(self._tempdir.name).resolve()


def _make_run(album: Path, run_id: str, layout: ak_layout.ToolLayout = _LAYOUT) -> Path:
    """Create a valid run folder with a manifest under *album*."""
    folder = rf.run_folder(album, run_id, layout)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / rf.MANIFEST_NAME).write_bytes(b"{}")
    return folder


class RunIdPatternTest(unittest.TestCase):
    """`run_id_pattern`, `run_id_regex`, and `run_order` derive from `RUN_ID_FORMAT`."""

    def test_pattern_supports_fixed_width_directives_and_percent_literal(self) -> None:
        pattern = rf.run_id_pattern("%Y%m%dT%H%M%SZ%%")
        self.assertEqual(
            pattern,
            r"[0-9]{4}[0-9]{2}[0-9]{2}T[0-9]{2}[0-9]{2}[0-9]{2}Z%",
        )
        regex = rf.run_id_regex("%Y-%m")
        match = regex.fullmatch("2026-12-3")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.groups(), ("2026-12", "3"))

    def test_unknown_or_trailing_directive_raises_run_id_format_error(self) -> None:
        for bad in ("%j", "%Y%", "%a"):
            with self.subTest(bad=bad), self.assertRaises(rf.RunIdFormatError):
                rf.run_id_pattern(bad)

    def test_run_order_valid_and_invalid_names(self) -> None:
        self.assertEqual(rf.run_order("20261001T000000Z"), ("20261001T000000Z", 1))
        self.assertEqual(rf.run_order("20261001T000000Z-2"), ("20261001T000000Z", 2))
        self.assertEqual(rf.run_order("20261001T000000Z-10"), ("20261001T000000Z", 10))
        for invalid in (
            "",
            "sync",
            "20261001T000000Z-0",
            "20261001T000000Z-1",
            "20261001T000000Z-02",
            "20261001T000000Z-1\N{ARABIC-INDIC DIGIT TWO}",
        ):
            with self.subTest(invalid=invalid):
                self.assertIsNone(rf.run_order(invalid))

    @given(st.text(max_size=64))
    def test_fuzz_run_order(self, name: str) -> None:
        order = rf.run_order(name)
        if order is not None:
            base, suffix = order
            self.assertTrue(re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", base))
            self.assertGreaterEqual(suffix, rf.NO_SUFFIX)


class LinkGuardsAndManifestTest(_TempCase):
    """Link/junction guards and `manifest_present` fail closed without following."""

    def test_is_link_or_junction_missing_file_symlink_and_junction(self) -> None:
        self.assertFalse(rf.is_link_or_junction(self.tmp / "missing"))
        regular = self.tmp / "plain.txt"
        regular.write_bytes(b"ok")
        self.assertFalse(rf.is_link_or_junction(regular))
        # Path beneath a regular file raises NotADirectoryError -> False.
        self.assertFalse(rf.is_link_or_junction(regular / "child"))
        link = self.tmp / "sym"
        os.symlink(regular, link)
        self.assertTrue(rf.is_link_or_junction(link))
        junction = SimpleNamespace(st_mode=stat.S_IFDIR, st_reparse_tag=0xA0000003)
        with mock.patch.object(rf, "lstat", return_value=junction):
            self.assertTrue(rf.is_link_or_junction(self.tmp / "junc"))

    def test_refuse_linked_run_folder_checks_a_shared_lock_folder_and_lock(
        self,
    ) -> None:
        sharing = ak_layout.ToolLayout(
            tool_name="art",
            run_folder_name=".art",
            is_track_name=lambda _n: True,
            lock_folder_name=".tool",
        )
        album = self.tmp / "album"
        (album / ".tool").mkdir(parents=True)
        rf.refuse_linked_run_folder(album, sharing)
        target = self.tmp / "elsewhere"
        target.write_text("x", encoding="utf-8", newline="\n")
        os.symlink(target, album / ".tool" / "lock")
        with self.assertRaises(rf.RunFolderLinkError):
            rf.refuse_linked_run_folder(album, sharing)

    def test_refuse_linked_run_folder_and_lock(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        rf.refuse_linked_run_folder(album, _LAYOUT)

        outside = self.tmp / "outside"
        outside.mkdir()
        linked_folder = album / _LAYOUT.run_folder_name
        os.symlink(outside, linked_folder)
        with self.assertRaises(rf.RunFolderLinkError):
            rf.refuse_linked_run_folder(album, _LAYOUT)
        self.assertTrue(issubclass(rf.RunFolderLinkError, ak_errors.AlbumUnusableError))
        linked_folder.unlink()

        linked_folder.mkdir()
        lock = linked_folder / _LAYOUT.lock_name
        os.symlink(outside / "lock", lock)
        with self.assertRaises(rf.RunFolderLinkError):
            rf.refuse_linked_run_folder(album, _LAYOUT)

    def test_run_parent_returns_dir_or_none_when_missing_or_linked(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        self.assertIsNone(rf.run_parent(album, _LAYOUT))
        outside = self.tmp / "outside"
        outside.mkdir()
        folder = album / _LAYOUT.run_folder_name
        os.symlink(outside, folder)
        self.assertIsNone(rf.run_parent(album, _LAYOUT))
        folder.unlink()
        folder.mkdir()
        self.assertEqual(rf.run_parent(album, _LAYOUT), folder)

    def test_manifest_present_checks_without_following(self) -> None:
        run_dir = self.tmp / "run"
        run_dir.mkdir()
        self.assertFalse(rf.manifest_present(run_dir))
        # Dangling symlink still counts as a manifest entry.
        os.symlink(self.tmp / "nowhere", run_dir / rf.MANIFEST_NAME)
        self.assertTrue(rf.manifest_present(run_dir))


class ExclusiveDirAndRunQueriesTest(_TempCase):
    """`make_exclusive_dir`, `run_ids`, `select_run`, `newer_runs`, `runs_newest_first`."""

    def test_make_exclusive_dir_assigns_numeric_suffixes_in_order(self) -> None:
        base = "20261001T000000Z"
        made = [rf.make_exclusive_dir(self.tmp, base) for _ in range(11)]
        orders = [rf.run_order(path.name) for path in made]
        self.assertEqual(orders, [(base, n) for n in range(1, 12)])

    def test_run_ids_skips_incomplete_links_and_non_run_names_keeps_unreadable(
        self,
    ) -> None:
        album = self.tmp / "album"
        album.mkdir()
        self.assertEqual(rf.run_ids(album, _LAYOUT), frozenset())
        _make_run(album, "20261001T000000Z")
        parent = album / _LAYOUT.run_folder_name
        # Incomplete run (no manifest).
        (parent / "20261001T000001Z").mkdir()
        # Non-run folder name with a manifest.
        other = parent / "sync"
        other.mkdir()
        (other / rf.MANIFEST_NAME).write_bytes(b"{}")
        # Linked run folder.
        outside = self.tmp / "outside_run"
        outside.mkdir()
        (outside / rf.MANIFEST_NAME).write_bytes(b"{}")
        os.symlink(outside, parent / "20261001T000002Z")
        # Regular file named like a run id.
        (parent / "20261001T000003Z").write_bytes(b"x")
        self.assertEqual(rf.run_ids(album, _LAYOUT), frozenset({"20261001T000000Z"}))

        # When manifest_present raises OSError, _is_run still counts the folder as a run.
        unreadable = parent / "20261001T000004Z"
        unreadable.mkdir()
        real_present = rf.manifest_present

        def fail_unreadable(path: Path) -> bool:
            if path == unreadable:
                raise PermissionError("denied")
            return real_present(path)

        with mock.patch.object(rf, "manifest_present", side_effect=fail_unreadable):
            self.assertEqual(
                rf.run_ids(album, _LAYOUT),
                frozenset({"20261001T000000Z", "20261001T000004Z"}),
            )

    def test_select_run_newest_explicit_and_errors(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        with self.assertRaises(ak_errors.NoRunError):
            rf.select_run(album, None, _LAYOUT)
        r1 = _make_run(album, "20261001T000000Z")
        r2 = _make_run(album, "20261001T000000Z-2")
        r10 = _make_run(album, "20261001T000000Z-10")
        self.assertEqual(rf.select_run(album, None, _LAYOUT), r10)
        self.assertEqual(rf.select_run(album, "20261001T000000Z", _LAYOUT), r1)
        self.assertEqual(rf.select_run(album, "20261001T000000Z-2", _LAYOUT), r2)
        with self.assertRaises(ak_errors.NoRunError):
            rf.select_run(album, "20261001T999999Z", _LAYOUT)

    def test_newer_runs_and_runs_newest_first(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        r1 = _make_run(album, "20261001T000000Z")
        r2 = _make_run(album, "20261001T000000Z-2")
        r10 = _make_run(album, "20261001T000000Z-10")
        self.assertEqual(
            rf.newer_runs(album, "20261001T000000Z", _LAYOUT),
            ("20261001T000000Z-2", "20261001T000000Z-10"),
        )
        self.assertEqual(rf.newer_runs(album, "20261001T000000Z-10", _LAYOUT), ())
        self.assertEqual(rf.newer_runs(album, "missing", _LAYOUT), ())
        self.assertEqual(rf.runs_newest_first(album, _LAYOUT), (r10, r2, r1))

    def test_run_folder_and_make_exclusive_dir_validate_segments(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        with self.assertRaises(ValueError):
            rf.run_folder(album, "../escape", _LAYOUT)
        with self.assertRaises(ValueError):
            rf.run_folder(album, "not-a-run-id", _LAYOUT)
        self.assertEqual(
            rf.run_folder(album, "20261001T000000Z", _LAYOUT),
            album / _LAYOUT.run_folder_name / "20261001T000000Z",
        )
        for bad_base in ("", ".", "..", "a/b", r"a\b", "C:foo", "a\x00b"):
            with self.subTest(bad_base=bad_base):
                with self.assertRaises(ValueError):
                    rf.make_exclusive_dir(album, bad_base)

    def test_run_order_caps_huge_suffix_without_raising(self) -> None:
        huge = "20261001T000000Z-" + ("9" * 5000)
        self.assertIsNone(rf.run_order(huge))

    def test_run_parent_uses_single_lstat_without_following_link(self) -> None:
        album = self.tmp / "album"
        album.mkdir()
        outside = self.tmp / "outside"
        outside.mkdir()
        os.symlink(outside, album / _LAYOUT.run_folder_name)
        with mock.patch.object(Path, "is_dir", side_effect=AssertionError("followed")):
            self.assertIsNone(rf.run_parent(album, _LAYOUT))
        self.assertFalse(rf._is_run(self.tmp / "vanished_run"))


if __name__ == "__main__":  # pragma: no cover - standard unittest entry point
    unittest.main()
