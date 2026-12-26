"""Shared --embed helpers: units, album runs, formatting, and changed-list union."""

from __future__ import annotations

import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import lyricsmith_project  # noqa: E402 - follows sys.path bootstrap above

lyricsmith_project.add_shared_libraries()

import album_kit  # noqa: E402 - follows add_shared_libraries above
import lyricsmith_embed as le  # noqa: E402 - follows sys.path bootstrap above

LIB = Path("/lib").resolve()
TRACK_A = LIB / "Artist" / "Album" / "01 A.mp3"
TRACK_B = LIB / "Artist" / "Other" / "01 B.flac"
LOOSE = LIB / "Artist" / "01 C.mp3"
WAV = LIB / "Artist" / "Album" / "01 D.wav"


class EmbedTest(unittest.TestCase):
    """Unit grouping, album argv, child runner, and changed-list absorption."""

    def test_is_track_name_matches_supported_suffixes_only(self) -> None:
        for name in ("a.mp3", "b.FLAC", "c.m4a", "d.ogg", "e.opus"):
            self.assertTrue(le.is_track_name(name))
        for name in ("a.wav", ".mp3", "notes.txt"):
            self.assertFalse(le.is_track_name(name))

    def test_embed_units_handles_library_flat_and_none_root(self) -> None:
        units = le.embed_units((TRACK_A, LOOSE, WAV), (TRACK_A, LOOSE, WAV), LIB)
        self.assertEqual(units.units, (LIB / "Artist" / "Album",))
        self.assertEqual(units.loose, (LOOSE,))
        self.assertEqual(units.sidecars, (WAV,))

        flat = le.embed_units((TRACK_A,), (TRACK_A,), TRACK_A.parent)
        self.assertEqual(flat.units, (TRACK_A.parent,))

        empty = le.embed_units((WAV,), (WAV,), LIB)
        self.assertEqual(empty, le.EmbedUnits((), sidecars=(WAV,)))

        unrooted = le.embed_units((TRACK_B, TRACK_A, WAV), (), None)
        self.assertEqual(unrooted.units, (TRACK_A.parent, TRACK_B.parent))
        self.assertEqual(unrooted.sidecars, (WAV,))

    def test_offline_album_argv_with_and_without_changed_list(self) -> None:
        entry = Path("/tool/album.py")
        folder = Path("/lib/A/B")
        base = le.offline_album_argv(entry, folder, interpreter="/py")
        self.assertEqual(
            base,
            ["/py", str(entry), "--album", str(folder), "--mode", "run", "--offline"],
        )
        changed = Path("/tmp/c.list")
        with_list = le.offline_album_argv(
            entry, folder, changed_list=changed, interpreter="/py"
        )
        self.assertEqual(with_list, [*base, "--changed-list", str(changed)])

    def test_run_album_returns_not_started_on_oserror(self) -> None:
        with mock.patch.object(
            album_kit.ak_sweep_child, "run_child", side_effect=OSError("no")
        ):
            res = le.run_album(["x"], 10.0)
        self.assertIsNone(res.exit_code)
        self.assertIsNone(res.pid)

        ok = album_kit.ak_sweep_child.ChildResult(0)
        with mock.patch.object(album_kit.ak_sweep_child, "run_child", return_value=ok):
            self.assertEqual(le.run_album(["x"], 10.0), ok)

    def test_embed_result_maps_all_stop_states(self) -> None:
        cr = album_kit.ak_sweep_child.ChildResult
        cases = (
            (cr(0), 0, True),
            (cr(1), 1, False),
            (cr(None), le.EmbedStop.NOT_STARTED, False),
            (cr(None, pid=9), le.EmbedStop.NOT_REAPED, False),
            (cr(1, interrupted=True), le.EmbedStop.INTERRUPTED, False),
            (cr(1, timed_out=True), le.EmbedStop.TIMED_OUT, False),
        )
        for child, code, is_ok in cases:
            got = le.embed_result(LIB, child)
            self.assertEqual((got.code, got.ok), (code, is_ok))

    def test_embed_folders_with_changed_union_and_interrupt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            album_one = root / "One"
            album_two = root / "Two"
            album_one.mkdir()
            album_two.mkdir()
            track = album_one / "01.mp3"
            changed = root / "changed.list"
            notices: list[str] = []

            def run(
                argv: Sequence[str], _timeout: float
            ) -> album_kit.ak_sweep_child.ChildResult:
                child_file = Path(argv[argv.index("--changed-list") + 1])
                if argv[argv.index("--album") + 1] == str(album_one):
                    child_file.write_text(f"{track}\n", encoding="utf-8", newline="\n")
                    return album_kit.ak_sweep_child.ChildResult(0, interrupted=True)
                return album_kit.ak_sweep_child.ChildResult(0)

            with album_kit.ak_changed.changed_union(
                changed, notices.append, layout=le.EMBED_LAYOUT
            ) as union:
                results = le.embed_folders(
                    le.EmbedUnits((album_one, album_two), loose=(LOOSE,)),
                    root / "album.py",
                    run,
                    union=union,
                )
            self.assertEqual(
                [r.code for r in results],
                [le.EmbedStop.INTERRUPTED, le.EmbedStop.NOT_RUN, le.EmbedStop.LOOSE],
            )
            self.assertEqual(changed.read_text(encoding="utf-8"), f"{track}\n")

    def test_embed_folders_handles_keyboard_interrupt_and_custom_builder(self) -> None:
        def boom(
            _argv: Sequence[str], _timeout: float
        ) -> album_kit.ak_sweep_child.ChildResult:
            raise KeyboardInterrupt

        results = le.embed_folders(le.EmbedUnits((LIB,)), Path("/a.py"), boom)
        self.assertEqual(results, [le.EmbedResult(LIB, le.EmbedStop.NOT_RUN)])

        seen: list[list[str]] = []

        def ok(
            argv: Sequence[str], _timeout: float
        ) -> album_kit.ak_sweep_child.ChildResult:
            seen.append(list(argv))
            return album_kit.ak_sweep_child.ChildResult(0)

        le.embed_folders(
            le.EmbedUnits((LIB,)),
            Path("/a.py"),
            ok,
            build_argv=lambda e, f, c: ["custom", str(e), str(f), str(c)],
        )
        self.assertEqual(seen, [["custom", str(Path("/a.py")), str(LIB), "None"]])

    def test_embed_lines_and_album_command(self) -> None:
        cmd = le.album_command(("lyricsmith", "album"), LIB / "A", LIB / "A" / "1.mp3")
        self.assertIn("--offline --album", cmd)
        self.assertIn("--track", cmd)
        lines = le.embed_lines(
            [
                le.EmbedResult(LIB / "A", 0),
                le.EmbedResult(LIB / "B", 2),
                le.EmbedResult(LIB / "C", le.EmbedStop.LOOSE, track=LOOSE),
            ],
            ("album.py",),
        )
        self.assertEqual(lines[0], f"embedded: {LIB / 'A'}")
        self.assertIn("album exit 2", lines[1])
        self.assertIn(str(LOOSE), lines[2])


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
