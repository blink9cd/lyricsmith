"""Regression tests for Round 1 Pro Review fixes in `transcribe/`."""

from __future__ import annotations

import contextlib
import io
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

_TRANSCRIBE_DIR = Path(__file__).resolve().parents[1]
_TRANSCRIBE_SRC = _TRANSCRIBE_DIR / "src"
for _entry in (str(_TRANSCRIBE_DIR), str(_TRANSCRIBE_SRC)):
    if _entry not in sys.path:  # pragma: no cover - import bootstrap
        sys.path.insert(0, _entry)

import at_modes  # noqa: E402 - import follows the sys.path bootstrap above
import at_place  # noqa: E402 - import follows the sys.path bootstrap above
import at_tracks  # noqa: E402 - import follows the sys.path bootstrap above
import transcribe  # noqa: E402 - import follows the sys.path bootstrap above
from album_kit import (  # noqa: E402 - import follows the sys.path bootstrap above
    ak_sweep_child,
)
from at_types import (  # noqa: E402 - import follows the sys.path bootstrap above
    EXIT_FILE_FAILED,
    EXIT_SETUP,
    FileResult,
    Options,
    Outcome,
)


class TranscribeProReviewFixesTest(unittest.TestCase):
    """Targeted regression tests for transcribe Round 1 Pro Review findings."""

    def test_language_and_extension_regexes_reject_trailing_newline(self) -> None:
        self.assertIsNone(transcribe.LANGUAGE.fullmatch("en\n"))
        self.assertIsNone(transcribe.LANGUAGE.match("en\n"))
        self.assertIsNotNone(transcribe.LANGUAGE.match("en"))
        self.assertIsNone(transcribe.EXTENSION.match("mp3\n"))
        self.assertIsNotNone(transcribe.EXTENSION.match("mp3"))

    def test_make_workdir_rejects_link_like_junction_or_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "dest"
            dest.mkdir()
            with (
                mock.patch.object(
                    at_place.atomic_write, "is_link_like", return_value=True
                ),
                self.assertRaises(OSError),
            ):
                at_place.make_workdir(dest)

    def test_link_error_and_listed_mode_check_parent_links_without_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parent = root / "linked_parent"
            parent.mkdir()
            audio = parent / "01.mp3"
            audio.write_bytes(b"")

            with mock.patch.object(
                at_tracks.album_kit.ak_run_folders,
                "is_link_or_junction",
                side_effect=lambda p: p == audio,
            ):
                self.assertEqual(at_tracks.link_error(audio), "is a symbolic link")

            with mock.patch.object(
                at_tracks.album_kit.ak_run_folders,
                "is_link_or_junction",
                side_effect=lambda p: p == parent,
            ):
                self.assertEqual(
                    at_tracks.link_error(audio), "is inside a symbolic link"
                )
                opts = Options(
                    mode="transcribe",
                    path=None,
                    extensions=frozenset({".mp3"}),
                    output_dir=None,
                    overwrite=False,
                    dry_run=True,
                    language="auto",
                    model=root / "ggml-large-v3-turbo.bin",
                    vad_model=root / "vad.bin",
                    model_dir=root,
                    whisper_cli=None,
                    whisper_model="ggml-large-v3-turbo.bin",
                )
                items = at_modes._plan(opts, path=None, root=None, listed=[audio])
                self.assertEqual(len(items), 1)
                self.assertIsInstance(items[0], FileResult)
                assert isinstance(items[0], FileResult)
                self.assertEqual(items[0].outcome, Outcome.FAILED)
                self.assertIn("symbolic link", items[0].detail[0])

    def test_standalone_prog_with_spaces_keeps_single_word_for_sync_and_album(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models = root / "models"
            models.mkdir()
            (models / transcribe.at_models.WHISPER_MODEL_NAME).write_bytes(b"m")
            (models / transcribe.at_models.VAD_MODEL_NAME).write_bytes(b"v")
            cli = root / "whisper-cli"
            cli.write_bytes(b"")
            cli.chmod(cli.stat().st_mode | stat.S_IXUSR)
            audio = root / "album" / "01.mp3"
            audio.parent.mkdir()
            audio.write_bytes(b"")

            def fake_run(
                argv: Sequence[str], *, timeout: float, memory_limit: int
            ) -> subprocess.CompletedProcess[str]:
                if argv[-1] == "--version":
                    return subprocess.CompletedProcess(
                        list(argv), 0, "whisper.cpp version: 1.9.5\n", ""
                    )
                stem = Path(argv[argv.index("-of") + 1])
                stem.with_suffix(".lrc").write_text(
                    "[by:whisper.cpp]\n\n[00:01.00] hello world\n",
                    encoding="utf-8",
                    newline="\n",
                )
                stem.with_suffix(".txt").write_text(
                    "hello world\n", encoding="utf-8", newline="\n"
                )
                return subprocess.CompletedProcess(list(argv), 0, "", "")

            seams = at_modes.Seams(
                find_spec=lambda _n: object(),
                which=lambda _n: "/usr/bin/ffmpeg",
                embed=lambda _a, _t: ak_sweep_child.ChildResult(1),
                album_entry=root / "album.py",
            )

            # Standalone argv[0] containing spaces must NOT be split into "<first> sync"
            # or "<first> album".
            out, err = io.StringIO(), io.StringIO()
            with (
                mock.patch.object(sys, "argv", ["my transcribe.py"]),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                code_v = transcribe.main(
                    [
                        "--path",
                        str(audio),
                        "--model-dir",
                        str(models),
                        "--whisper-cli",
                        str(cli),
                        "--vocals",
                    ],
                    run=fake_run,
                    seams=seams,
                )
            self.assertEqual(code_v, EXIT_SETUP)
            self.assertIn("fetch them: sync.py --mode fetch-models", err.getvalue())
            self.assertNotIn("my sync", err.getvalue())
            self.assertNotIn("is not an executable file", err.getvalue())

            out2, err2 = io.StringIO(), io.StringIO()
            with (
                mock.patch.object(sys, "argv", ["my transcribe.py"]),
                contextlib.redirect_stdout(out2),
                contextlib.redirect_stderr(err2),
            ):
                code_e = transcribe.main(
                    [
                        "--path",
                        str(audio),
                        "--model-dir",
                        str(models),
                        "--whisper-cli",
                        str(cli),
                        "--embed",
                    ],
                    run=fake_run,
                    seams=seams,
                )
            self.assertEqual(code_e, EXIT_FILE_FAILED)
            self.assertIn("album.py --offline --album", out2.getvalue())
            self.assertNotIn("my album", out2.getvalue())

            # Dispatched prog="lyricsmith transcribe" still splits into dispatcher words.
            out3, err3 = io.StringIO(), io.StringIO()
            with (
                contextlib.redirect_stdout(out3),
                contextlib.redirect_stderr(err3),
            ):
                code_d = transcribe.main(
                    [
                        "--path",
                        str(audio),
                        "--model-dir",
                        str(models),
                        "--whisper-cli",
                        str(cli),
                        "--vocals",
                    ],
                    run=fake_run,
                    prog="lyricsmith transcribe",
                    seams=seams,
                )
            self.assertEqual(code_d, EXIT_SETUP)
            self.assertIn(
                "fetch them: lyricsmith sync --mode fetch-models", err3.getvalue()
            )
            self.assertNotIn("is not an executable file", err3.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct runner
    unittest.main()
