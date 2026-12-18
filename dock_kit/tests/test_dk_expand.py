"""dk_expand: a dropped folder expanded into the files a tool takes, or passed through.

Every folder and file is made under a temporary folder; nothing outside it is read.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dk_fixtures import sample_document  # noqa: E402 - puts the kit's src/ on sys.path
import dk_expand  # noqa: E402 - on sys.path once _dk_fixtures is imported
import dk_manifest  # noqa: E402 - on sys.path once _dk_fixtures is imported

_TAPES = dk_manifest.Accepts(folders=True, extensions=(".mov", ".mp4"), expand=True)
_PLAIN = dk_manifest.Accepts(folders=True, extensions=(".mov",))


class ExpandCase(unittest.TestCase):
    """A temporary folder to drop items from."""

    def setUp(self) -> None:
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def folder(self, name: str, *files: str) -> Path:
        """Make folder *name* holding empty *files*; its path."""
        path = self.root / name
        path.mkdir()
        for file in files:
            (path / file).write_bytes(b"")
        return path


class PassThroughTest(ExpandCase):
    """Without expand, or for a dropped file, the items pass through unchanged."""

    def test_without_expand_a_folder_is_its_own_item(self) -> None:
        folder = self.folder("Tapes", "a.mov")
        self.assertEqual(
            dk_expand.expand_items(_PLAIN, [folder]),
            dk_expand.Expanded(items=[folder], empty=[]),
        )

    def test_without_expand_nothing_is_listed(self) -> None:
        missing = self.root / "gone"
        self.assertEqual(dk_expand.expand_items(_PLAIN, [missing]).items, [missing])

    def test_a_dropped_file_passes_through(self) -> None:
        tape = self.root / "loose.mov"
        tape.write_bytes(b"")
        self.assertEqual(dk_expand.expand_items(_TAPES, [tape]).items, [tape])


class FolderTest(ExpandCase):
    """With expand, a dropped folder yields its matching files, sorted by name."""

    def test_matching_files_are_sorted_by_name(self) -> None:
        folder = self.folder("Tapes", "c.mov", "A.MP4", "b.mov")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [folder]).items,
            [folder / "A.MP4", folder / "b.mov", folder / "c.mov"],
        )

    def test_other_extensions_are_skipped(self) -> None:
        folder = self.folder("Tapes", "a.mov", "notes.txt", "mov")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [folder]).items, [folder / "a.mov"]
        )

    def test_hidden_names_are_skipped(self) -> None:
        folder = self.folder("Tapes", ".hidden.mov", "a.mov")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [folder]).items, [folder / "a.mov"]
        )

    def test_subfolders_are_skipped_and_not_entered(self) -> None:
        folder = self.folder("Tapes", "a.mov")
        (folder / "inner.mov").mkdir()
        (folder / "inner.mov" / "deep.mov").write_bytes(b"")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [folder]).items, [folder / "a.mov"]
        )

    def test_a_symlink_is_followed_only_to_a_regular_file(self) -> None:
        target = self.root / "target.mov"
        target.write_bytes(b"")
        elsewhere = self.folder("Elsewhere")
        folder = self.folder("Tapes")
        os.symlink(target, folder / "linked.mov")
        os.symlink(elsewhere, folder / "folder.mov")
        os.symlink(self.root / "missing.mov", folder / "broken.mov")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [folder]).items, [folder / "linked.mov"]
        )

    def test_drop_order_is_kept_across_items(self) -> None:
        second = self.folder("B", "z.mov")
        first = self.folder("A", "y.mov")
        loose = self.root / "loose.mp4"
        loose.write_bytes(b"")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [second, loose, first]).items,
            [second / "z.mov", loose, first / "y.mov"],
        )

    def test_a_folder_without_a_match_is_empty(self) -> None:
        bare = self.folder("Bare", "notes.txt")
        full = self.folder("Full", "a.mov")
        self.assertEqual(
            dk_expand.expand_items(_TAPES, [bare, full]),
            dk_expand.Expanded(items=[full / "a.mov"], empty=[bare]),
        )

    def test_a_folder_that_cannot_be_listed_raises(self) -> None:
        folder = self.folder("Locked", "a.mov")
        denied = PermissionError(13, "Permission denied")
        with (
            mock.patch.object(Path, "iterdir", side_effect=denied),
            self.assertRaises(PermissionError),
        ):
            dk_expand.expand_items(_TAPES, [folder])

    def test_a_missing_item_passes_through(self) -> None:
        missing = self.root / "gone"
        self.assertEqual(dk_expand.expand_items(_TAPES, [missing]).items, [missing])

    def test_a_folder_past_the_item_cap_raises(self) -> None:
        folder = self.folder("Many", "a.mov", "b.mov", "c.mov")
        with mock.patch.object(dk_expand, "MAX_EXPAND_ITEMS", 3):
            self.assertEqual(len(dk_expand.expand_items(_TAPES, [folder]).items), 3)
        with (
            mock.patch.object(dk_expand, "MAX_EXPAND_ITEMS", 2),
            self.assertRaises(dk_expand.ExpandLimitError) as caught,
        ):
            dk_expand.expand_items(_TAPES, [folder])
        self.assertIn("2", str(caught.exception))


class EmptyLineTest(unittest.TestCase):
    """empty_line: what stderr says about a folder that queued nothing."""

    def test_the_line_names_the_folder_and_the_extensions(self) -> None:
        self.assertEqual(
            dk_expand.empty_line(_TAPES, Path("Tapes")),
            "nothing to queue in Tapes: no .mov or .mp4 file directly inside",
        )

    def test_the_notice_text(self) -> None:
        self.assertEqual(
            dk_expand.EMPTY_NOTICE, "nothing to queue: no matching file inside"
        )


class ManifestExpandTest(unittest.TestCase):
    """accepts.expand: loaded when declared, refused when it cannot work."""

    def setUp(self) -> None:
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.tool_dir = Path(work.name)

    def accepts(self, value: dict[str, object]) -> dk_manifest.Accepts:
        """The Accepts parsed from a sample manifest with *value* as its accepts."""
        document = sample_document(accepts=value)
        return dk_manifest.parse_manifest(document, self.tool_dir).accepts

    def refused(self, value: dict[str, object]) -> str:
        """The refusal message for a sample manifest with *value* as its accepts."""
        with self.assertRaises(dk_manifest.ManifestError) as caught:
            self.accepts(value)
        return str(caught.exception)

    def test_expand_is_false_when_left_out(self) -> None:
        self.assertFalse(self.accepts({"folders": True, "extensions": []}).expand)

    def test_expand_true_loads(self) -> None:
        loaded = self.accepts({"folders": True, "extensions": [".mov"], "expand": True})
        self.assertEqual(loaded, dk_manifest.Accepts(True, (".mov",), True))

    def test_a_null_expand_reads_as_left_out(self) -> None:
        loaded = self.accepts({"folders": True, "extensions": [], "expand": None})
        self.assertFalse(loaded.expand)

    def test_expand_false_loads(self) -> None:
        loaded = self.accepts({"folders": True, "extensions": [], "expand": False})
        self.assertFalse(loaded.expand)

    def test_expand_must_be_a_bool(self) -> None:
        for value in (1, "true"):
            with self.subTest(value=value):
                self.assertIn(
                    "accepts.expand must be true or false",
                    self.refused(
                        {"folders": True, "extensions": [".mov"], "expand": value}
                    ),
                )

    def test_expand_needs_folders(self) -> None:
        self.assertIn(
            "accepts.expand needs folders: true",
            self.refused({"folders": False, "extensions": [".mov"], "expand": True}),
        )

    def test_expand_needs_extensions(self) -> None:
        self.assertIn(
            "accepts.expand needs extensions",
            self.refused({"folders": True, "extensions": [], "expand": True}),
        )


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
