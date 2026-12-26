"""End-to-end CLI tests for --vocals, --tracks-from, --min-words, --embed, --changed-list."""

from __future__ import annotations

import contextlib
import io
import subprocess
import unittest
from collections.abc import Iterator, Sequence
from pathlib import Path
from unittest import mock

import at_engine
import at_models
import at_modes
import at_vocals
import lyricsmith_embed
import lyricsmith_stems
import transcribe
from album_kit import ak_sweep_child
from at_types import EXIT_FILE_FAILED, EXIT_OK, EXIT_SETUP
from tests._cli import CliCase


def _long_transcript(words: int) -> str:
    """An invented transcript with exactly *words* words."""
    return " ".join(f"word{i}" for i in range(words))


class CliVocalsTest(CliCase):
    """CLI behavior for --vocals, --tracks-from, --min-words, --embed, and --changed-list."""

    def setUp(self) -> None:
        super().setUp()
        self.sync_models = self.models / "sync"
        self.sync_models.mkdir()
        (self.sync_models / "m.bin").write_bytes(b"ok")
        self.pinned = (
            lyricsmith_stems.PinnedFile(
                "m.bin",
                "https://example.invalid/m",
                2,
                at_models.file_digest(self.sync_models / "m.bin"),
            ),
        )
        self.enterContext(mock.patch.object(at_vocals, "DEMUCS_FILES", self.pinned))

    def _run_with(
        self,
        *args: str,
        run: at_engine.Runner | None = None,
        seams: at_modes.Seams | None = None,
    ) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        kwargs: dict[str, object] = {}
        if run is not None:
            kwargs["run"] = run
        if seams is not None:
            kwargs["seams"] = seams
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = transcribe.main(
                ["--model-dir", str(self.models), *args],
                run=run or at_engine.run_bounded,
                seams=seams,
            )
        return code, out.getvalue(), err.getvalue()

    def _ok_seams(
        self,
        *,
        embed: lyricsmith_embed.AlbumRunner | None = None,
        find_spec: object = None,
        which: object = None,
    ) -> at_modes.Seams:
        return at_modes.Seams(
            find_spec=(lambda _n: object()) if find_spec is None else find_spec,  # type: ignore[arg-type]
            which=(lambda _n: "/usr/bin/ffmpeg") if which is None else which,  # type: ignore[arg-type]
            embed=embed or (lambda _a, _t: ak_sweep_child.ChildResult(0)),
            album_entry=self.root / "album.py",
        )

    def _make_runner(self, words: int, *, timed: bool = True) -> at_engine.Runner:
        text = _long_transcript(words)

        def run(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> subprocess.CompletedProcess[str]:
            if argv[-1] == "--version":
                return subprocess.CompletedProcess(
                    list(argv), 0, "whisper.cpp version: 1.9.5\n", ""
                )
            if "--out" in argv:
                out = Path(argv[argv.index("--out") + 1])
                out.write_bytes(b"RIFF")
                return subprocess.CompletedProcess(list(argv), 0, "", "")
            stem = Path(argv[argv.index("-of") + 1])
            lrc_body = f"[00:01.00] {text}\n" if timed else f"{text}\n"
            stem.with_suffix(".lrc").write_text(
                f"[by:whisper.cpp]\n\n{lrc_body}", encoding="utf-8", newline="\n"
            )
            stem.with_suffix(".txt").write_text(
                f"{text}\n", encoding="utf-8", newline="\n"
            )
            return subprocess.CompletedProcess(list(argv), 0, "", "")

        return run

    def test_vocals_setup_error_when_stack_missing_and_full_mix_unaffected(
        self,
    ) -> None:
        missing = self._ok_seams(find_spec=lambda _n: None)
        code, _, err = self._run_with(
            "--path", str(self.lib / "a" / "one.mp3"), "--vocals", seams=missing
        )
        self.assertEqual(code, EXIT_SETUP)
        self.assertIn("venv-sync", err)

        # Full-mix never calls find_spec for PyTorch.
        code2, _, _ = self._run_with(
            "--path", str(self.lib / "a" / "one.mp3"), seams=missing
        )
        self.assertEqual(code2, EXIT_OK)

    def test_vocals_transcribes_stem_and_enforces_min_words(self) -> None:
        track = self.lib / "a" / "one.mp3"
        out_dir = self.root / "out"
        code, out, _ = self._run_with(
            "--path",
            str(track),
            "--vocals",
            "--output-dir",
            str(out_dir),
            run=self._make_runner(5),
            seams=self._ok_seams(),
        )
        self.assertEqual(code, EXIT_OK)
        self.assertIn("under the floor", out)
        self.assertIn("under the floor 1", out)
        self.assertFalse((out_dir / "one.lrc").exists())
        self.assertFalse(out_dir.exists())

        # Untimed short instrumental is also under the floor.
        code_u, out_u, _ = self._run_with(
            "--path",
            str(track),
            "--vocals",
            "--min-words",
            "10",
            run=self._make_runner(0, timed=False),
            seams=self._ok_seams(),
        )
        self.assertEqual(code_u, EXIT_OK)
        self.assertIn("under the floor 1", out_u)

        # At or above the floor writes sidecars; rerun skips.
        code_ok, out_ok, _ = self._run_with(
            "--path",
            str(track),
            "--vocals",
            "--min-words",
            "10",
            run=self._make_runner(10),
            seams=self._ok_seams(),
        )
        self.assertEqual(code_ok, EXIT_OK)
        self.assertIn("transcribed 1", out_ok)
        self.assertTrue((self.lib / "a" / "one.lrc").is_file())

        code_re, out_re, _ = self._run_with(
            "--path",
            str(track),
            "--vocals",
            run=self._make_runner(10),
            seams=self._ok_seams(),
        )
        self.assertEqual(code_re, EXIT_OK)
        self.assertIn("skipped 1", out_re)

    def test_tracks_from_with_and_without_path_and_embed_changed_list(self) -> None:
        one = (self.lib / "a" / "one.mp3").resolve()
        two = (self.lib / "b" / "two.mp3").resolve()
        tracks_file = self.root / "tracks.txt"
        tracks_file.write_text(f"{one}\n{two}\n", encoding="utf-8", newline="\n")
        changed = self.root / "changed.list"
        embed_calls: list[list[str]] = []

        def fake_embed(
            argv: Sequence[str], _timeout: float
        ) -> ak_sweep_child.ChildResult:
            embed_calls.append(list(argv))
            child_list = Path(argv[argv.index("--changed-list") + 1])
            folder = Path(argv[argv.index("--album") + 1])
            target = one if folder == one.parent else two
            child_list.write_text(f"{target}\n", encoding="utf-8", newline="\n")
            return ak_sweep_child.ChildResult(0)

        code, out, _ = self._run_with(
            "--tracks-from",
            str(tracks_file),
            "--embed",
            "--changed-list",
            str(changed),
            run=self._make_runner(12),
            seams=self._ok_seams(embed=fake_embed),
        )
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(len(embed_calls), 2)
        self.assertIn("embedded:", out)
        self.assertEqual(
            changed.read_text(encoding="utf-8").splitlines(), [str(one), str(two)]
        )

    def test_option_validation_errors(self) -> None:
        track = str(self.lib / "a" / "one.mp3")
        cases = (
            ((), "needs --path or --tracks-from"),
            (
                ("--path", track, "--changed-list", str(self.root / "c.list")),
                "requires --embed",
            ),
            (
                ("--path", track, "--embed", "--output-dir", str(self.root / "o")),
                "cannot be used with --output-dir",
            ),
            (("--path", track, "--min-words", "5"), "for --vocals only"),
            (("--path", track, "--vocals", "--min-words", "-1"), "0 or more"),
        )
        for args, fragment in cases:
            with self.subTest(args=args):
                code, _, err = self._run_with(*args)
                self.assertEqual(code, EXIT_SETUP)
                self.assertIn(fragment, err)

    def test_embed_failure_and_sidecar_note(self) -> None:
        wav = self.lib / "a" / "clip.wav"
        wav.write_bytes(b"")
        code, out, _ = self._run_with(
            "--path",
            str(wav),
            "--embed",
            run=self._make_runner(12),
            seams=self._ok_seams(),
        )
        self.assertEqual(code, EXIT_OK)
        self.assertIn("stays a sidecar:", out)

        code_f, out_f, _ = self._run_with(
            "--path",
            str(self.lib / "a" / "one.mp3"),
            "--embed",
            run=self._make_runner(12),
            seams=self._ok_seams(embed=lambda _a, _t: ak_sweep_child.ChildResult(1)),
        )
        self.assertEqual(code_f, EXIT_FILE_FAILED)
        self.assertIn("embed not done", out_f)

    def test_separation_failure_and_out_of_root_and_union_error(self) -> None:
        track = (self.lib / "a" / "one.mp3").resolve()

        def fail_sep(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> subprocess.CompletedProcess[str]:
            if argv[-1] == "--version":
                return subprocess.CompletedProcess(
                    list(argv), 0, "whisper.cpp version: 1.9.5\n", ""
                )
            return subprocess.CompletedProcess(list(argv), 2, "", "sep failed\n")

        code_s, out_s, _ = self._run_with(
            "--path", str(track), "--vocals", run=fail_sep, seams=self._ok_seams()
        )
        self.assertEqual(code_s, EXIT_FILE_FAILED)
        self.assertIn("vocal separation exited 2", out_s)

        outside = (self.root / "elsewhere.mp3").resolve()
        outside.write_bytes(b"")
        tfile = self.root / "out_list.txt"
        tfile.write_text(f"{outside}\n", encoding="utf-8", newline="\n")
        code_o, out_o, _ = self._run_with(
            "--path",
            str(self.lib),
            "--tracks-from",
            str(tfile),
            "--output-dir",
            str(self.root / "mirror"),
            run=self._make_runner(12),
            seams=self._ok_seams(),
        )
        self.assertEqual(code_o, EXIT_FILE_FAILED)
        self.assertIn("not under --path", out_o)

        @contextlib.contextmanager
        def failing_union(
            *_args: object, **_kwargs: object
        ) -> Iterator[mock.MagicMock]:
            fake = mock.MagicMock()
            fake.error = "could not write --changed-list"
            fake.child_list.return_value = self.root / "c.tmp"
            yield fake

        with mock.patch("album_kit.ak_changed.changed_union", failing_union):
            code_u, _, err_u = self._run_with(
                "--path",
                str(track),
                "--embed",
                "--changed-list",
                str(self.root / "bad.list"),
                run=self._make_runner(12),
                seams=self._ok_seams(),
            )
        self.assertEqual(code_u, EXIT_FILE_FAILED)
        self.assertIn("could not write --changed-list", err_u)

    def test_changed_list_errors_and_tracks_from_guards(self) -> None:
        import album_kit

        track = (self.lib / "a" / "one.mp3").resolve()
        bad_list = self.root / "corrupt.list"
        bad_list.write_bytes(b"relative/not/absolute.mp3\n")
        code_setup, _, err_setup = self._run_with(
            "--path",
            str(track),
            "--embed",
            "--changed-list",
            str(bad_list),
            run=self._make_runner(12),
            seams=self._ok_seams(),
        )
        self.assertEqual(code_setup, EXIT_SETUP)
        self.assertIn("not a readable list", err_setup)

        def boom(*_args: object, **_kwargs: object) -> object:
            raise album_kit.ak_changed.ScratchFolderError("no scratch")

        with mock.patch("album_kit.ak_changed.changed_union", boom):
            code_race, _, err_race = self._run_with(
                "--path",
                str(track),
                "--embed",
                "--changed-list",
                str(self.root / "new.list"),
                run=self._make_runner(12),
                seams=self._ok_seams(),
            )
        self.assertEqual(code_race, EXIT_FILE_FAILED)
        self.assertIn("no scratch", err_race)

        outside = (self.root / "outside.mp3").resolve()
        outside.write_bytes(b"")
        tfile = self.root / "embed_out.txt"
        tfile.write_text(f"{outside}\n", encoding="utf-8", newline="\n")
        code_out, out_out, _ = self._run_with(
            "--path",
            str(self.lib),
            "--tracks-from",
            str(tfile),
            "--embed",
            run=self._make_runner(12),
            seams=self._ok_seams(),
        )
        self.assertEqual(code_out, EXIT_FILE_FAILED)
        self.assertIn("not under --path", out_out)

        lrc = (self.lib / "a" / "note.LRC").resolve()
        txt = (self.lib / "a" / "note.txt").resolve()
        ttml = (self.lib / "a" / "note.TTML").resolve()
        lrc.write_text("[00:01.00]hi\n", encoding="utf-8", newline="\n")
        txt.write_text("hi\n", encoding="utf-8", newline="\n")
        ttml.write_text("<tt/>\n", encoding="utf-8", newline="\n")
        for sidecar_path in (lrc, txt, ttml):
            sfile = self.root / f"sidecar_{sidecar_path.suffix.lstrip('.')}.txt"
            sfile.write_text(f"{sidecar_path}\n", encoding="utf-8", newline="\n")
            code_sc, out_sc, _ = self._run_with(
                "--tracks-from",
                str(sfile),
                run=self._make_runner(12),
                seams=self._ok_seams(),
            )
            self.assertEqual(code_sc, EXIT_FILE_FAILED, sidecar_path)
            self.assertIn("sidecar", out_sc, sidecar_path)

        # Out-of-root path is refused even without --output-dir or --embed.
        code_plain, out_plain, _ = self._run_with(
            "--path",
            str(self.lib),
            "--tracks-from",
            str(tfile),
            run=self._make_runner(12),
            seams=self._ok_seams(),
        )
        self.assertEqual(code_plain, EXIT_FILE_FAILED)
        self.assertIn("not under --path", out_plain)

        # Symlink inside root (escaping or local) and symlinked parent are refused.
        esc_link = self.lib / "a" / "escape.mp3"
        esc_link.symlink_to(outside)
        local_link = self.lib / "a" / "local.mp3"
        local_link.symlink_to(track)
        link_dir = self.lib / "linked_dir"
        link_dir.symlink_to(self.lib / "a", target_is_directory=True)
        for bad_target, expected in (
            (esc_link, "not under --path"),
            (local_link, "symbolic link"),
            (link_dir / "one.mp3", "symbolic link"),
        ):
            lf = self.root / "links.txt"
            lf.write_text(f"{bad_target}\n", encoding="utf-8", newline="\n")
            code_l, out_l, _ = self._run_with(
                "--path",
                str(self.lib),
                "--tracks-from",
                str(lf),
                run=self._make_runner(12),
                seams=self._ok_seams(),
            )
            self.assertEqual(code_l, EXIT_FILE_FAILED, bad_target)
            self.assertIn(expected, out_l)

        # A valid regular track nested inside --path succeeds (covers break and return None).
        ok_list = self.root / "ok.txt"
        ok_list.write_text(f"{track}\n", encoding="utf-8", newline="\n")
        code_ok, _, _ = self._run_with(
            "--path",
            str(self.lib),
            "--tracks-from",
            str(ok_list),
            "--dry-run",
            run=self._make_runner(12),
            seams=self._ok_seams(),
        )
        self.assertEqual(code_ok, EXIT_OK)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
