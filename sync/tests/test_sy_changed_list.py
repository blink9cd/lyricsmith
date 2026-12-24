"""--changed-list in `sync`: option checks and unioning embedded tracks' paths."""

from __future__ import annotations

import contextlib
import io
import sys
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
import album_kit  # noqa: E402 - import follows the sys.path bootstrap above
import sy_embed  # noqa: E402 - import follows the sys.path bootstrap above
import sy_models  # noqa: E402 - import follows the sys.path bootstrap above
import sy_modes  # noqa: E402 - import follows the sys.path bootstrap above
import sync  # noqa: E402 - import follows the sys.path bootstrap above
from sweep_child import ChildResult  # noqa: E402 - follows the bootstrap above

fixtures = sy_cases.fixtures
TINY = sy_cases.invented_models("one.bin", "two.bin", "three.bin")
LINES = ("la la", "lo lo")


def _album_ok(argv: Sequence[str], timeout: float) -> ChildResult:
    """A stand-in album runner whose every embed succeeds."""
    del argv, timeout
    return ChildResult(0)


class ChangedListCliTest(sy_cases.IsolatedCase):
    """--changed-list requires --embed in run mode and merges embedded tracks."""

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(mock.patch.object(sy_models, "MANIFEST", TINY))
        self.models = sy_cases.model_folder(self.tmp / "models", TINY)
        self.whisper = sy_cases.invented_whisper_models(self, self.tmp / "whisper")
        self.album = self.tmp / "Album"
        text = "\n".join(LINES)
        tracks = (
            fixtures.TrackSpec("01 A.mp3", seconds=1.0, txt=text),
            fixtures.TrackSpec("02 B.mp3", seconds=1.0, txt=text),
        )
        self.audio = fixtures.build_album(self.album, tracks)

    def _seams(self, embed: sy_embed.AlbumRunner = _album_ok) -> sy_modes.Seams:
        return sy_modes.Seams(
            run=sy_cases.fake_child(sy_cases.reply_for(LINES)),
            embed=embed,
            album_entry=self.tmp / "album.py",
            find_spec=lambda name: object(),
            which=lambda name: f"/usr/bin/{name}",
            version=lambda name: "9.9.9",
        )

    def _run(
        self,
        args: Sequence[str],
        *,
        embed: sy_embed.AlbumRunner = _album_ok,
    ) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        argv = [
            *args,
            "--model-dir",
            str(self.models),
            "--whisper-model-dir",
            str(self.whisper),
        ]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sync.main(argv, seams=self._seams(embed=embed))
        return code, out.getvalue(), err.getvalue()

    def test_refused_without_embed(self) -> None:
        changed = self.tmp / "changed.txt"
        code, _out, err = self._run(
            ["--path", str(self.album), "--changed-list", str(changed)]
        )
        self.assertEqual(code, 2)
        self.assertIn("--embed", err)

    def test_refused_in_fetch_and_hear_modes(self) -> None:
        changed = self.tmp / "changed.txt"
        cases = (
            ["--mode", "fetch-models", "--changed-list", str(changed)],
            [
                "--mode",
                "hear",
                "--path",
                str(self.album),
                "--hearing-log",
                str(self.tmp / "hear"),
                "--changed-list",
                str(changed),
            ],
        )
        for argv in cases:
            with self.subTest(mode=argv[1]):
                code, _out, err = self._run(argv)
                self.assertEqual(code, 2)
                self.assertIn("--changed-list", err)

    def test_unreadable_changed_list_fails_setup_and_dry_run(self) -> None:
        bad_dir = self.tmp / "not-a-file"
        bad_dir.mkdir()
        code, out, _err = self._run(
            [
                "--path",
                str(self.album),
                "--embed",
                "--changed-list",
                str(bad_dir),
                "--dry-run",
            ]
        )
        self.assertEqual(code, 2)
        self.assertIn("setup:", out)

    def test_embed_merges_child_changed_lists_into_target(self) -> None:
        changed = self.tmp / "changed.txt"
        seen_argv: list[list[str]] = []

        def fake_embed(argv: Sequence[str], timeout: float) -> ChildResult:
            del timeout
            seen_argv.append(list(argv))
            flag_index = list(argv).index("--changed-list")
            child_list = Path(argv[flag_index + 1])
            child_list.write_text(
                "\n".join(str(track) for track in self.audio) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            return ChildResult(0)

        code, out, _err = self._run(
            [
                "--path",
                str(self.album),
                "--embed",
                "--changed-list",
                str(changed),
            ],
            embed=fake_embed,
        )
        self.assertEqual(code, 0, out)
        self.assertEqual(len(seen_argv), 1)
        self.assertIn("--changed-list", seen_argv[0])
        written = changed.read_text(encoding="utf-8").splitlines()
        self.assertEqual(written, [str(track) for track in self.audio])

    def test_union_open_error_and_absorb_error_fail_with_notice(self) -> None:
        units = sy_embed.EmbedUnits((self.album,))
        notices: list[str] = []
        with mock.patch.object(
            album_kit.ak_changed,
            "changed_union",
            side_effect=album_kit.ak_changed.ChangedListError("cannot open"),
        ):
            embeds, ok = sy_embed.embed_with_changed_list(
                units,
                self.tmp / "album.py",
                _album_ok,
                changed_list=self.tmp / "changed.txt",
                notice=notices.append,
            )
        self.assertEqual((embeds, ok), ([], False))
        self.assertEqual(notices, ["cannot open"])

        notices.clear()
        changed = self.tmp / "changed-bad.txt"

        def target_becomes_dir(argv: Sequence[str], timeout: float) -> ChildResult:
            del timeout
            child_list = Path(argv[list(argv).index("--changed-list") + 1])
            child_list.write_text(f"{self.audio[0]}\n", encoding="utf-8", newline="\n")
            changed.unlink()
            changed.mkdir()
            return ChildResult(0)

        embeds, ok = sy_embed.embed_with_changed_list(
            units,
            self.tmp / "album.py",
            target_becomes_dir,
            changed_list=changed,
            notice=notices.append,
        )
        self.assertFalse(ok)
        self.assertEqual(len(embeds), 1)
        self.assertTrue(notices)
