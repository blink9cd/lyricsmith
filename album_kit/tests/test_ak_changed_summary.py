"""Tests for `ak_changed` and `ak_summary`.

Exercises the changed-list codec, atomic save/retry, `ChangedUnion` parameterized by
`ToolLayout`, existing-list guards, Hypothesis fuzzing of `parse_changed_list`, and
the generic summary formatting helpers.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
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

import ak_changed as ac  # noqa: E402 - import follows the sys.path bootstrap above
import ak_files  # noqa: E402 - import follows the sys.path bootstrap above
import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above
import ak_summary  # noqa: E402 - import follows the sys.path bootstrap above

_LAYOUT = ak_layout.ToolLayout(
    tool_name="sample_tool",
    run_folder_name=".sample_tool",
    is_track_name=lambda name: name.lower().endswith(".flac"),
)
_NO_FALLBACK = ac.ListKind(
    "--held-list",
    every_mp3=False,
    advice="inspect what it names, then remove it or name another file",
)


class _TempCase(unittest.TestCase):
    """Base test case providing a resolved temporary directory."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.tmp = Path(self._tempdir.name).resolve()


class ChangedCodecTest(_TempCase):
    """Formatting, strict parsing, notices, saving, and joining changed lists."""

    def test_format_normalizes_deduplicates_and_refuses_bad_paths(self) -> None:
        self.assertEqual(ac.format_changed_list([]), (b"", ()))
        root = os.path.abspath(os.sep + "m")
        p_b = os.path.normpath(os.path.join(root, "b.flac"))
        p_a = os.path.normpath(os.path.join(root, "a.flac"))
        p_cr = os.path.normpath(os.path.join(root, "a\rb.flac"))
        p_lf = os.path.join(root, "a\nb.flac")
        p_end_cr = os.path.join(root, "a.flac\r")
        p_nul = os.path.join(root, "a\x00.flac")
        p_bad_utf8 = os.path.join(root, "\udcff.flac")
        paths = [
            os.path.join(root, ".", "b.flac"),
            p_a,
            os.path.join(root, "x", "..", "b.flac"),
            p_cr,
            p_lf,
            p_end_cr,
            p_nul,
            p_bad_utf8,
            "rel.flac",
            "rel.flac",
        ]
        data, left = ac.format_changed_list(paths)
        self.assertEqual(data, f"{p_b}\n{p_a}\n{p_cr}\n".encode("utf-8"))
        self.assertEqual(
            left,
            (
                ac.LeftOut(p_lf, ac.REASON_LINEFEED),
                ac.LeftOut(p_end_cr, ac.REASON_CR),
                ac.LeftOut(p_nul, ac.REASON_NUL),
                ac.LeftOut(p_bad_utf8, ac.REASON_NOT_UTF8),
                ac.LeftOut("rel.flac", ac.REASON_RELATIVE),
            ),
        )

    def test_parse_strict_rules(self) -> None:
        self.assertEqual(ac.parse_changed_list(b""), ())
        root = os.path.abspath(os.sep + "m")
        p_a = os.path.normpath(os.path.join(root, "a.flac"))
        p_b = os.path.normpath(os.path.join(root, "b.flac"))
        p_b_dot = os.path.join(root, ".", "b.flac")
        p_ok = os.path.normpath(os.path.join(root, "ok.flac"))
        self.assertEqual(
            ac.parse_changed_list(f"{p_a}\n\n{p_b_dot}\n".encode("utf-8")),
            (p_a, p_b),
        )
        ok_prefix = f"{p_ok}\n".encode("utf-8")
        for bad in (
            p_a.encode("utf-8"),
            f"{p_a}\r\n".encode("utf-8"),
            f"{os.path.join(root, 'a\x00.flac')}\n".encode("utf-8"),
            root.encode("utf-8") + b"/\xff.flac\n",
            b"rel.flac\n",
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(ac.parse_changed_list(ok_prefix + bad))

    @given(st.binary())
    def test_fuzz_parse_changed_list(self, data: bytes) -> None:
        parsed = ac.parse_changed_list(data)
        if parsed is not None:
            for item in parsed:
                self.assertIsNone(ac.refusal(item))
                self.assertEqual(os.path.normpath(item), item)

    def test_left_out_notice_and_said_once(self) -> None:
        item = ac.LeftOut("/m/a\nb.flac", ac.REASON_LINEFEED)
        self.assertEqual(
            ac.left_out_notice(item),
            f"--changed-list: left out '/m/a\\nb.flac': {ac.REASON_LINEFEED}",
        )
        self.assertEqual(
            ac.left_out_notice(item, flag="--custom"),
            f"--custom: left out '/m/a\\nb.flac': {ac.REASON_LINEFEED}",
        )
        seen: list[str] = []
        once = ac.said_once(seen.append)
        once("first")
        once("first")
        once("second")
        self.assertEqual(seen, ["first", "second"])

    def test_save_write_and_joined(self) -> None:
        root = os.path.abspath(os.sep + "m")
        p_a = os.path.normpath(os.path.join(root, "a.flac"))
        p_b = os.path.normpath(os.path.join(root, "b.flac"))
        p_c = os.path.normpath(os.path.join(root, "c.flac"))
        seen: list[str] = []
        self.assertIsNone(ac.save_changed_list(None, [p_a], seen.append))
        target = self.tmp / "changed.list"
        err = ac.save_changed_list(target, [p_a, "rel.flac"], seen.append)
        self.assertIsNone(err)
        self.assertEqual(target.read_bytes(), f"{p_a}\n".encode("utf-8"))
        self.assertEqual(len(seen), 1)

        with mock.patch.object(
            ak_files, "replace_atomically", side_effect=OSError("disk full")
        ):
            fail = ac.save_changed_list(target, [p_a], seen.append)
        self.assertIsNotNone(fail)
        self.assertIn("disk full", fail or "")

        # write_changed_list: normal and retry-once on KeyboardInterrupt.
        seen.clear()
        self.assertEqual(
            ac.write_changed_list(target, lambda: [p_b], seen.append),
            (None, False),
        )
        self.assertEqual(target.read_bytes(), f"{p_b}\n".encode("utf-8"))

        calls = 0

        def _interrupt_first() -> list[str]:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise KeyboardInterrupt
            return [p_c, "rel.flac"]

        seen.clear()
        self.assertEqual(
            ac.write_changed_list(target, _interrupt_first, seen.append),
            (None, True),
        )
        self.assertEqual(target.read_bytes(), f"{p_c}\n".encode("utf-8"))
        self.assertEqual(len(seen), 1)

        self.assertEqual(ac.joined((None, False), (None, False)), (None, False))
        self.assertEqual(
            ac.joined(("err1", False), (None, True), ("err2", False)),
            ("err1; err2", True),
        )


class ExistingPathsAndUnionTest(_TempCase):
    """`existing_paths`, `ChangedUnion`, `changed_union`, and `list_errors`."""

    def test_existing_paths_handles_missing_valid_and_refused(self) -> None:
        root = os.path.abspath(os.sep + "m")
        p_1 = os.path.normpath(os.path.join(root, "1.flac"))
        p_2 = os.path.normpath(os.path.join(root, "2.flac"))
        missing = self.tmp / "nope.list"
        self.assertEqual(ac.existing_paths(missing), ())

        as_file = self.tmp / "file"
        as_file.write_bytes(b"x")
        self.assertEqual(ac.existing_paths(as_file / "child"), ())

        valid = self.tmp / "valid.list"
        valid.write_bytes(f"{p_1}\n{p_2}\n".encode("utf-8"))
        self.assertEqual(ac.existing_paths(valid), (p_1, p_2))

        bad = self.tmp / "bad.list"
        bad.write_bytes(p_1.encode("utf-8"))
        with self.assertRaisesRegex(ac.ExistingListError, "not a readable list"):
            ac.existing_paths(bad)

        with mock.patch.object(
            ak_files, "read_regular", side_effect=PermissionError("denied")
        ):
            with self.assertRaisesRegex(ac.ExistingListError, "could not read"):
                ac.existing_paths(valid)

        with mock.patch.object(ac, "MAX_CHANGED_LIST_BYTES", 4):
            with self.assertRaisesRegex(ac.ExistingListError, "more than 4 bytes"):
                ac.existing_paths(valid)

    def test_changed_union_none_target_and_scratch_error(self) -> None:
        seen: list[str] = []
        with ac.changed_union(None, seen.append, layout=_LAYOUT) as union:
            self.assertIsNone(union)
        target = self.tmp / "out.list"
        with mock.patch("tempfile.mkdtemp", side_effect=OSError("no tmp")):
            with self.assertRaisesRegex(ac.ScratchFolderError, "scratch folder"):
                with ac.changed_union(target, seen.append, layout=_LAYOUT):
                    pass

    def test_changed_union_prefix_resume_restart_and_absorb(self) -> None:
        root = os.path.abspath(os.sep + "m")
        p_prev = os.path.normpath(os.path.join(root, "prev.flac"))
        p_new = os.path.normpath(os.path.join(root, "new.flac"))
        target = self.tmp / "union.list"
        target.write_bytes(f"{p_prev}\n".encode("utf-8"))
        seen: list[str] = []
        album = self.tmp / "alb"
        album.mkdir()

        with ac.changed_union(target, seen.append, layout=_LAYOUT) as union:
            assert union is not None
            self.assertTrue(union.folder.name.startswith("sample_tool-sweep-changed-"))
            scratch = union.folder
            child = union.child_list(album, "alb")
            child.write_bytes(f"{p_new}\n".encode("utf-8"))
            union.absorb(album)
            # Re-absorbing a non-pending album is a no-op.
            union.absorb(album)
            self.assertEqual(
                target.read_bytes(), f"{p_prev}\n{p_new}\n".encode("utf-8")
            )
            self.assertFalse(child.exists())
        self.assertFalse(scratch.exists())

        # restart=True starts empty.
        with ac.changed_union(
            target, seen.append, layout=_LAYOUT, restart=True
        ) as union:
            assert union is not None
            self.assertEqual(target.read_bytes(), b"")

    def test_union_fallback_discovery_errors_and_no_fallback_kind(self) -> None:
        target = self.tmp / "union.list"
        seen: list[str] = []
        album = self.tmp / "alb"
        album.mkdir()
        track = album / "01.flac"
        track.write_bytes(b"audio")
        empty_album = self.tmp / "empty"
        empty_album.mkdir()

        with ac.changed_union(target, seen.append, layout=_LAYOUT) as union:
            assert union is not None
            # Missing child list with started=True falls back to discover_tracks.
            union.child_list(album, "alb")
            union.absorb(album, started=True)
            self.assertEqual(target.read_bytes(), f"{track}\n".encode())
            self.assertTrue(any("every track of the album" in s for s in seen))

            # Unstarted child on empty album -> discover_tracks raises AlbumUnusableError.
            seen.clear()
            union.child_list(empty_album, "empty")
            union.absorb(empty_album, started=False)
            self.assertTrue(any("could not be listed" in s for s in seen))

            # Refused path in _add emits notice and is skipped.
            seen.clear()
            union._add(["rel.flac"])
            self.assertEqual(len(seen), 1)

            # _remove_child OSError is noticed, not raised.
            seen.clear()
            child = union.child_list(album, "alb")
            child.write_bytes(b"")
            with mock.patch.object(Path, "unlink", side_effect=OSError("locked")):
                union.absorb(album)
            self.assertTrue(any("could not remove" in s for s in seen))

            # Pending album still open at close() is absorbed on exit.
            union.child_list(album, "alb")

        # No-fallback kind: silent when made_nothing() is True, noticed otherwise.
        seen.clear()
        with ac.changed_union(
            target, seen.append, layout=_LAYOUT, restart=True, kind=_NO_FALLBACK
        ) as union:
            assert union is not None
            union.child_list(album, "alb")
            union.absorb(album, started=True, made_nothing=lambda: True)
            self.assertEqual(seen, [])

            union.child_list(album, "alb")
            union.absorb(album, started=True)
            self.assertEqual(len(seen), 1)
            self.assertIn("left no readable --held-list list", seen[0])

            seen.clear()
            union.child_list(album, "alb")
            union.absorb(album, started=False)
            self.assertEqual(len(seen), 1)
            self.assertIn("could not start", seen[0])

    def test_write_error_tracking_and_list_errors(self) -> None:
        target = self.tmp / "err.list"
        seen: list[str] = []
        with ac.changed_union(target, seen.append, layout=_LAYOUT) as union:
            assert union is not None
            self.assertEqual(ac.list_errors(None, union), [])
            with mock.patch.object(
                ak_files, "replace_atomically", side_effect=OSError("rofs")
            ):
                union.write()
            self.assertIsNotNone(union.error)
            self.assertEqual(ac.list_errors(None, union), [union.error])
            union.write()
            self.assertIsNone(union.error)
            self.assertEqual(ac.list_errors(union), [])

    def test_hardening_symlinks_caps_close_delete_and_escaping(self) -> None:
        # M-AK1: existing_paths refuses symlinks.
        real = self.tmp / "real.list"
        real.write_bytes(b"/m/1.flac\n")
        sym = self.tmp / "sym.list"
        os.symlink(real, sym)
        with self.assertRaises(ac.ExistingListError):
            ac.existing_paths(sym)

        # H-AK2: _read_child refuses symlinks and oversized child lists.
        target = self.tmp / "u.list"
        seen: list[str] = []
        album = self.tmp / "alb"
        album.mkdir()
        (album / "01.flac").write_bytes(b"a")
        with ac.changed_union(target, seen.append, layout=_LAYOUT) as union:
            assert union is not None
            child = union.child_list(album, "alb\x1b[31m")
            os.symlink(real, child)
            union.absorb(album)
            # Symlinked child list fell back to album tracks, and name was escaped.
            self.assertTrue(any(r"alb\x1b[31m" in s and "\x1b" not in s for s in seen))

            seen.clear()
            child2 = union.child_list(album, "alb")
            child2.write_bytes(b"/m/1.flac\n")
            with mock.patch.object(ac, "MAX_CHANGED_LIST_BYTES", 4):
                union.absorb(album)
            self.assertTrue(any("every track of the album" in s for s in seen))

            # L-AK7: linked album refused during fallback discovery.
            seen.clear()
            linked_album = self.tmp / "linked_alb"
            os.symlink(album, linked_album)
            union.child_list(linked_album, "linked")
            union.absorb(linked_album)
            self.assertTrue(any("could not be listed" in s for s in seen))

            # L-AK7: linked scratch folder refused in child_list.
            outside = self.tmp / "outside_dir"
            outside.mkdir()
            linked_scratch = self.tmp / "linked_scratch"
            os.symlink(outside, linked_scratch)
            bad_union = ac.ChangedUnion(target, linked_scratch, seen.append, _LAYOUT)
            with self.assertRaises(OSError):
                bad_union.child_list(album, "alb")

        # M-AK2: close uses chosen_delete and reports OSError via notice.
        seen.clear()
        scratch = self.tmp / "scratch_err"
        scratch.mkdir()
        u_err = ac.ChangedUnion(target, scratch, seen.append, _LAYOUT)
        with mock.patch.object(
            ac.ak_delete,
            "chosen_delete",
            return_value=mock.Mock(side_effect=OSError("busy")),
        ):
            u_err.close()
        self.assertTrue(any("busy" in s for s in seen))
        # Already-removed scratch folder is ignored cleanly by close().
        ac.ChangedUnion(target, self.tmp / "already_gone", seen.append, _LAYOUT).close()


class SummaryHelpersTest(unittest.TestCase):
    """Generic summary formatting helpers in `ak_summary`."""

    def test_constants_header_and_report_text(self) -> None:
        self.assertEqual(ak_summary.EMPTY, "-")
        self.assertEqual(ak_summary.NOT_REACHED, "not reached")
        self.assertEqual(
            ak_summary.header_lines(
                "/bin/tool.py", "run 01", "2 tracks", Path("/a/My Album")
            ),
            ["tool run 01: 2 tracks under My Album", ""],
        )
        self.assertEqual(
            ak_summary.report_text(["ok", "bad\x1bline"]),
            "ok\nbad\\x1bline\n",
        )

    def test_table_counts_line_and_command_prefix(self) -> None:
        lines = ak_summary.table(
            ("#", "track", "status"),
            [("01.flac", "ok"), ("02\x1b.flac", "done")],
            ["note1", "note\x1b2"],
        )
        self.assertEqual(
            lines,
            [
                " #  track        status",
                " 1  01.flac      ok  note1",
                " 2  02\\x1b.flac  done  note\\x1b2",
            ],
        )
        # Note the column width matches the escaped length of "02\\x1b.flac" (11 chars).
        self.assertEqual(
            ak_summary.counts_line(("written", 2), ("errors", 0), ("mode:", "fast")),
            "written 2 · errors 0 · mode: fast",
        )
        with mock.patch.object(ak_summary.os, "name", "posix"):
            self.assertEqual(ak_summary.command_prefix("my tool", None), "'my tool'")
            self.assertEqual(
                ak_summary.command_prefix("ignored", "mytool album"),
                "mytool album",
            )
            self.assertEqual(
                ak_summary.quote_command(["tool", "a b"]),
                "tool 'a b'",
            )
        with mock.patch.object(ak_summary.os, "name", "nt"):
            self.assertEqual(ak_summary.command_prefix("my tool", None), '"my tool"')
            self.assertEqual(
                ak_summary.quote_command(["tool", "a b"]),
                'tool "a b"',
            )


if __name__ == "__main__":  # pragma: no cover - direct test runner entry point
    unittest.main()
