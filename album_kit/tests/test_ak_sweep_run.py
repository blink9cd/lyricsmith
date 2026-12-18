"""Tests for ak_sweep_run: tallying made runs, link rechecks, and generic sweep loop.

Covers `StopReason`, `InterruptedBeforeStartError`, `VisitPlan`, `MadeRun`,
`tally_made_run`, `linked_now`, and `visit_all`.
"""

from __future__ import annotations

import functools
import sys
import tempfile
import unittest
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Never
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_sweep_run  # noqa: E402 - import follows the sys.path bootstrap above
from ak_changed import ListKind, changed_union  # noqa: E402
from ak_errors import ReadBackError  # noqa: E402
from ak_exit import EXIT_CANNOT_RUN  # noqa: E402
from ak_layout import ToolLayout  # noqa: E402
from ak_run_folders import MANIFEST_NAME  # noqa: E402
from ak_sweep_child import ChildEnv, ChildResult  # noqa: E402
from ak_sweep_run import (  # noqa: E402
    InterruptedBeforeStartError,
    MadeRun,
    StopReason,
    SweepLoopResult,
    VisitPlan,
    linked_now,
    tally_made_run,
    visit_all,
)

_LAYOUT = ToolLayout(
    tool_name="sampletool",
    run_folder_name=".sampletool",
    is_track_name=lambda name: name.lower().endswith(".mp3"),
)


def _make_run(album: Path, run_id: str) -> None:
    run_dir = album / _LAYOUT.run_folder_name / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / MANIFEST_NAME).write_text("{}", encoding="utf-8", newline="\n")


@dataclass(frozen=True)
class _Visit:
    name: str
    run_id: str | None = None
    tally: str | None = None
    exit_code: int | None = 0
    error: str | None = None
    refused: bool = False
    neutral: bool = False
    interrupted: bool = False


def _ok_child(_a: Sequence[str], _t: float, *, env: ChildEnv = None) -> ChildResult:
    return ChildResult(0)


def _build_visit(_a: Path, name: str, made: MadeRun[str]) -> _Visit:
    res = made.result
    return _Visit(
        name, made.run_id, made.tally, res.exit_code, interrupted=res.interrupted
    )


def _raise(exc: BaseException) -> Callable[..., Never]:
    def _boom(*_args: object, **_kwargs: object) -> Never:
        raise exc

    return _boom


_run_loop = functools.partial(
    visit_all,
    layout=_LAYOUT,
    run_child=_ok_child,
    sleep=lambda _s: None,
    progress=lambda _m: None,
    plan_visit=lambda a, _n, _c: VisitPlan(["tool", str(a)], 10.0),
    read_tally=lambda _a, _r: None,
    build_visit=_build_visit,
    build_error_visit=lambda _a, n, e: _Visit(name=n, exit_code=None, error=str(e)),
)


def _tally(
    album: Path,
    result: ChildResult,
    before: frozenset[str] = frozenset(),
    read_tally: Callable[[Path, str], str | None] = lambda _a, _r: None,
    progress: Callable[[str], None] = lambda _m: None,
) -> MadeRun[str]:
    return tally_made_run(
        album,
        "Artist/A0",
        before,
        result,
        layout=_LAYOUT,
        read_tally=read_tally,
        progress=progress,
    )


class TestAkSweepRun(unittest.TestCase):
    """Tests for `tally_made_run`, `linked_now`, and `visit_all`."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.root = Path(self._td.name)
        self.lib = self.root / "lib"
        self.lib.mkdir()

    def _albums(self, count: int) -> list[Path]:
        albums = [self.lib / "Artist" / f"A{i}" for i in range(count)]
        for album in albums:
            album.mkdir(parents=True)
        return albums

    def test_types_and_defaults(self) -> None:
        self.assertEqual(
            [r.value for r in StopReason],
            ["finished", "limit", "refusals", "interrupted", "ledger"],
        )
        self.assertTrue(issubclass(InterruptedBeforeStartError, Exception))
        self.assertIsNone(VisitPlan(argv=["tool"], timeout_s=5.0).env)
        self.assertFalse(MadeRun[int](None, None, ChildResult(0)).no_run)

    def test_unreaped_cannot_run_and_zero_runs(self) -> None:
        album = self._albums(1)[0]
        _make_run(album, "20260101T000000Z")
        calls: list[str] = []

        def _read(_a: Path, rid: str) -> str:
            calls.append(rid)
            return "ok"

        for code in (None, EXIT_CANNOT_RUN):
            res = ChildResult(code, pid=99 if code is None else None)
            self.assertEqual(
                _tally(album, res, read_tally=_read), MadeRun(None, None, res)
            )
        self.assertEqual(calls, [])

        ok = ChildResult(0)
        before = frozenset({"20260101T000000Z"})
        self.assertEqual(
            _tally(album, ok, before=before, read_tally=_read),
            MadeRun(None, None, ok, no_run=True),
        )

    def test_one_run_unreadable_and_multiple_runs(self) -> None:
        album = self._albums(1)[0]
        _make_run(album, "20260101T000001Z")
        ok = ChildResult(0)
        good = _tally(album, ok, read_tally=lambda _a, r: f"t:{r}")
        self.assertEqual(good, MadeRun("20260101T000001Z", "t:20260101T000001Z", ok))
        self.assertEqual(_tally(album, ok), MadeRun(None, None, ok))

        _make_run(album, "20260101T000002Z")
        notices: list[str] = []
        multi = _tally(
            album, ok, read_tally=lambda _a, _r: "x", progress=notices.append
        )
        self.assertEqual(multi, MadeRun(None, None, ok))
        self.assertIn("2 new runs appeared", notices[0])

    def test_oserror_and_keyboard_interrupt_in_tally(self) -> None:
        notices: list[str] = []
        res = ChildResult(1)
        with mock.patch.object(
            ak_sweep_run, "new_run_ids", side_effect=PermissionError("denied")
        ):
            made = _tally(Path("/missing"), res, progress=notices.append)
        self.assertEqual(made, MadeRun(None, None, res))
        self.assertIn("cannot be listed", notices[0])

        with mock.patch.object(
            ak_sweep_run, "new_run_ids", side_effect=KeyboardInterrupt
        ):
            cut1 = _tally(Path("/missing"), res)
        self.assertIsNone(cut1.run_id)
        self.assertTrue(cut1.result.interrupted)

        album = self._albums(1)[0]
        _make_run(album, "20260101T000005Z")
        cut2 = _tally(album, res, read_tally=_raise(KeyboardInterrupt()))
        self.assertEqual((cut2.run_id, cut2.tally), ("20260101T000005Z", None))
        self.assertTrue(cut2.result.interrupted)

    def test_real_symlink_junction_and_escaped_paths(self) -> None:
        deep = self.lib / "Genre" / "Artist" / "Album"
        deep.mkdir(parents=True)
        self.assertFalse(linked_now(deep, self.lib))
        self.assertFalse(linked_now(self.lib, self.lib))

        outside = self.root / "outside"
        (outside / "Album").mkdir(parents=True)
        linked_album = self.lib / "Genre" / "Artist" / "Link"
        linked_album.symlink_to(outside, target_is_directory=True)
        (self.lib / "LinkArtist").symlink_to(outside, target_is_directory=True)
        alias = self.root / "alias"
        alias.symlink_to(deep, target_is_directory=True)
        with mock.patch.object(
            ak_sweep_run,
            "is_link_or_junction",
            side_effect=lambda p: p == self.lib / "Genre",
        ):
            self.assertTrue(linked_now(deep, self.lib))
        for p in (
            linked_album,
            self.lib / "LinkArtist" / "Album",
            self.lib / "Genre" / ".." / ".." / "outside",
            outside,
            alias,
        ):
            self.assertTrue(linked_now(p, self.lib))

    def test_empty_and_normal_sweep(self) -> None:
        albums = self._albums(2)
        self.assertEqual(
            _run_loop(self.lib, []), SweepLoopResult((), (), 0, StopReason.FINISHED)
        )

        sleeps: list[float] = []
        notices: list[str] = []
        recorded: list[_Visit] = []
        cb_counts: list[int] = []
        envs: list[ChildEnv] = []
        counter = 0

        def _child(
            argv: Sequence[str], _t: float, *, env: ChildEnv = None
        ) -> ChildResult:
            nonlocal counter
            counter += 1
            envs.append(env)
            _make_run(Path(argv[1]), f"20260101T00000{counter}Z")
            return ChildResult(0)

        res = _run_loop(
            self.lib,
            albums,
            run_child=_child,
            sleep=sleeps.append,
            progress=notices.append,
            plan_visit=lambda a, n, _c: VisitPlan(["t", str(a)], 15.0, env={"A": n}),
            read_tally=lambda _a, r: f"ok:{r}",
            pause_s=1.5,
            record_visit=recorded.append,
            on_visit_recorded=lambda vs: cb_counts.append(len(vs)),
            clock=lambda: 0.0,
        )
        self.assertEqual((res.stop, res.remaining), (StopReason.FINISHED, 0))
        self.assertEqual(
            [v.tally for v in res.visited],
            ["ok:20260101T000001Z", "ok:20260101T000002Z"],
        )
        self.assertEqual(
            (sleeps, cb_counts, notices, recorded, envs),
            (
                [1.5],
                [1, 2],
                ["[1/2] Artist/A0 · 0s elapsed", "[2/2] Artist/A1 · 0s elapsed"],
                list(res.visited),
                [{"A": "Artist/A0"}, {"A": "Artist/A1"}],
            ),
        )

    def test_limit_linked_drop_and_pass_over(self) -> None:
        albums = self._albums(3)
        res_lim = _run_loop(self.lib, albums, limit=1)
        self.assertEqual((res_lim.stop, res_lim.remaining), (StopReason.LIMIT, 2))

        outside = self.root / "outside"
        outside.mkdir()
        linked = self.lib / "Artist" / "Linked"
        linked.symlink_to(outside, target_is_directory=True)
        sleeps: list[float] = []
        notices: list[str] = []
        res_drop = _run_loop(
            self.lib,
            [linked, albums[0]],
            sleep=sleeps.append,
            progress=notices.append,
            limit=1,
            pause_s=2.0,
        )
        self.assertEqual((res_drop.dropped, sleeps), (("Artist/Linked",), []))
        self.assertTrue(any("skipped album Artist/Linked" in m for m in notices))

        res_pass = _run_loop(
            self.lib,
            albums,
            sleep=sleeps.append,
            pause_s=3.0,
            should_pass_over=lambda _a, n, _l: n == "Artist/A1",
        )
        self.assertEqual([v.name for v in res_pass.visited], ["Artist/A0", "Artist/A2"])
        self.assertEqual((res_pass.remaining, sleeps), (0, [3.0]))

    def test_interrupt_before_visit_and_during_setup(self) -> None:
        albums = self._albums(2)
        (albums[0] / "01.mp3").write_bytes(b"mp3")
        res_p = _run_loop(
            self.lib, albums, sleep=_raise(KeyboardInterrupt()), pause_s=1.0
        )
        self.assertEqual((res_p.stop, res_p.remaining), (StopReason.INTERRUPTED, 1))

        target = self.root / "changed.list"
        for exc in (KeyboardInterrupt(), InterruptedBeforeStartError()):
            with changed_union(target, lambda _m: None, layout=_LAYOUT) as union:
                assert union is not None
                res = _run_loop(
                    self.lib, [albums[0]], plan_visit=_raise(exc), unions=(union,)
                )
                self.assertEqual((res.stop, res.visited), (StopReason.INTERRUPTED, ()))
                self.assertEqual(len(union.paths), 1)

    def test_prestart_oserror_and_unreaped_child(self) -> None:
        albums = self._albums(2)
        (albums[0] / "01.mp3").write_bytes(b"mp3")
        notices: list[str] = []

        def _child(
            argv: Sequence[str], _t: float, *, env: ChildEnv = None
        ) -> ChildResult:
            if argv[1] == str(albums[0]):
                raise FileNotFoundError("no binary")
            return ChildResult(None, timed_out=True, pid=7777)

        with changed_union(self.root / "c.list", notices.append, layout=_LAYOUT) as u:
            assert u is not None
            res = _run_loop(
                self.lib,
                albums,
                run_child=_child,
                progress=notices.append,
                read_tally=lambda _a, _r: "skip",
                unions=(u,),
            )
        self.assertEqual(res.stop, StopReason.FINISHED)
        self.assertIn("no binary", res.visited[0].error or "")
        self.assertIsNone(res.visited[1].tally)
        self.assertTrue(any("Artist/A0: could not run" in m for m in notices))
        self.assertTrue(any("pid 7777" in m for m in notices))

    def test_changed_union_merges_and_made_nothing(self) -> None:
        albums = self._albums(3)
        for album in albums:
            (album / "01.mp3").write_bytes(b"mp3")
        held_kind = ListKind("--hold-for-genius", every_mp3=False, advice="rm")
        notices: list[str] = []
        handed: dict[str, tuple[Path, ...]] = {}

        def _plan(_a: Path, name: str, cl: tuple[Path, ...]) -> VisitPlan:
            handed[name] = cl
            return VisitPlan(["tool", name], 10.0)

        def _child(
            argv: Sequence[str], _t: float, *, env: ChildEnv = None
        ) -> ChildResult:
            idx = int(argv[1][-1])
            handed[argv[1]][0].write_text(
                f"{albums[idx] / '01.mp3'}\n", encoding="utf-8", newline="\n"
            )
            return ChildResult(1 if idx == 1 else 0)

        real_new = ak_sweep_run.new_run_ids

        def _flaky_new(a: Path, b: frozenset[str], lyt: ToolLayout) -> frozenset[str]:
            if a == albums[2]:
                raise PermissionError("unreadable")
            return real_new(a, b, lyt)

        chg_p, h_p = self.root / "changed.list", self.root / "h.list"
        with (
            changed_union(chg_p, notices.append, layout=_LAYOUT) as chg,
            changed_union(h_p, notices.append, layout=_LAYOUT, kind=held_kind) as held,
            mock.patch.object(ak_sweep_run, "new_run_ids", side_effect=_flaky_new),
        ):
            assert chg is not None and held is not None
            res = _run_loop(
                self.lib,
                albums,
                run_child=_child,
                progress=notices.append,
                plan_visit=_plan,
                unions=(chg, held),
            )
        self.assertEqual(res.stop, StopReason.FINISHED)
        self.assertEqual(len(chg_p.read_text(encoding="utf-8").splitlines()), 3)
        held_notices = [m for m in notices if "--hold-for-genius" in m]
        for idx, want in ((0, False), (1, True), (2, True)):
            self.assertEqual(any(f"Artist/A{idx}" in m for m in held_notices), want)

    def test_ctrl_c_during_absorb_build_record_and_callback(self) -> None:
        albums = self._albums(2)
        with changed_union(self.root / "c.list", lambda _m: None, layout=_LAYOUT) as u:
            assert u is not None
            real_absorb = u.absorb
            hit = [False]

            def _cut_absorb(*args: object, **kwargs: object) -> None:
                if not hit[0]:
                    hit[0] = True
                    raise KeyboardInterrupt
                real_absorb(*args, **kwargs)  # type: ignore[arg-type]

            with mock.patch.object(u, "absorb", side_effect=_cut_absorb):
                res = _run_loop(self.lib, albums, unions=(u,))
            self.assertEqual(
                (res.stop, res.visited[0].interrupted), (StopReason.INTERRUPTED, True)
            )

        flags = [False, False]

        def _cut_build(a: Path, n: str, m: MadeRun[str]) -> _Visit:
            if not flags[0]:
                flags[0] = True
                raise KeyboardInterrupt
            return _build_visit(a, n, m)

        def _cut_rec(_v: _Visit) -> None:
            if not flags[1]:
                flags[1] = True
                raise KeyboardInterrupt

        self.assertEqual(
            _run_loop(self.lib, albums, build_visit=_cut_build).stop,
            StopReason.INTERRUPTED,
        )
        self.assertEqual(
            _run_loop(self.lib, albums, record_visit=_cut_rec).stop,
            StopReason.INTERRUPTED,
        )
        res_cb = _run_loop(
            self.lib, albums, is_interrupted=lambda v: v.name == "Artist/A0"
        )
        self.assertEqual((res_cb.stop, res_cb.remaining), (StopReason.INTERRUPTED, 1))

    def test_ledger_errors_and_stop_after_streak(self) -> None:
        albums = self._albums(6)
        notices: list[str] = []
        res1 = _run_loop(
            self.lib,
            albums[:2],
            progress=notices.append,
            record_visit=_raise(OSError("disk full")),
        )
        self.assertEqual(res1.stop, StopReason.LEDGER)
        self.assertTrue(any("disk full" in m for m in notices))

        custom: list[Exception] = []
        res2 = _run_loop(
            self.lib,
            albums[:2],
            record_visit=_raise(ReadBackError("mismatch")),
            on_ledger_error=custom.append,
        )
        self.assertEqual(res2.stop, StopReason.LEDGER)
        self.assertIsInstance(custom[0], ReadBackError)

        flags = ("ref", "ok", "ref", "neu", "ref", "ok")
        outcomes = {
            f"Artist/A{i}": _Visit(
                f"Artist/A{i}", refused=k == "ref", neutral=k == "neu"
            )
            for i, k in enumerate(flags)
        }

        def _streak(streak: int, v: _Visit) -> int:
            return streak + 1 if v.refused else (streak if v.neutral else 0)

        res3 = _run_loop(
            self.lib,
            albums,
            build_visit=lambda _a, n, _m: outcomes[n],
            stop_after=2,
            next_streak=_streak,
        )
        self.assertEqual(
            (res3.stop, len(res3.visited), res3.remaining),
            (StopReason.REFUSALS, 5, 1),
        )


if __name__ == "__main__":
    unittest.main()
