"""Bounded vocal-separation child, parent wrapper, setup checks, and track-list reader."""

from __future__ import annotations

import contextlib
import io
import subprocess
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

import at_models
import at_tracks
import at_vocals
import at_vocals_child
import bounded_run
import lyricsmith_stems
from at_types import SetupError
from tests._isolation import IsolatedCase


class VocalsChildTest(IsolatedCase):
    """at_vocals_child refuses the network and writes a 16 kHz mono WAV."""

    def test_parser_requires_audio_model_dir_and_out(self) -> None:
        parser = at_vocals_child.build_parser()
        args = parser.parse_args(
            ["--audio", "/a.mp3", "--model-dir", "/m", "--out", "/o.wav"]
        )
        self.assertEqual(
            (args.audio, args.model_dir, args.out), ("/a.mp3", "/m", "/o.wav")
        )
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                parser.parse_args(["--audio", "/a.mp3"])

    def test_main_refuses_network_then_separates_and_writes_wav(self) -> None:
        audio = self.root / "song.mp3"
        out = self.root / "vocals.wav"
        order: list[str] = []

        def refuse() -> None:
            order.append("refuse")

        def decode(path: Path) -> str:
            order.append(f"decode:{path}")
            return "mix"

        def stems(mix: str, model_dir: Path) -> tuple[str, list[str]]:
            order.append(f"stems:{mix}:{model_dir}")
            return "vocals", []

        def pcm16(vocals: str) -> bytes:
            order.append(f"pcm16:{vocals}")
            return b"\x00\x00" * 4

        with (
            mock.patch.object(at_vocals_child, "_refuse_network", refuse),
            mock.patch.object(at_vocals_child, "_decode", decode),
            mock.patch.object(at_vocals_child, "_stems", stems),
            mock.patch.object(at_vocals_child, "_pcm16", pcm16),
        ):
            code = at_vocals_child.main(
                [
                    "--audio",
                    str(audio),
                    "--model-dir",
                    str(self.root / "m"),
                    "--out",
                    str(out),
                ]
            )
        self.assertEqual(code, 0)
        self.assertTrue(out.is_file())
        self.assertEqual(order[0], "refuse")

    def test_refuse_network_delegates_with_transcribe_message(self) -> None:
        with mock.patch.object(lyricsmith_stems, "refuse_network") as refuse:
            at_vocals_child._refuse_network()
        refuse.assert_called_once()
        self.assertIn("never uses the network", refuse.call_args.args[0])


class VocalsParentTest(IsolatedCase):
    """Bounds, setup checks, and separate_one error handling."""

    def test_bounds_scale_and_cap(self) -> None:
        self.assertEqual(
            at_vocals.separate_timeout(None),
            lyricsmith_stems.CHILD_BASE_S
            + lyricsmith_stems.SEPARATE_PER_SECOND * lyricsmith_stems.MAX_TRACK_S,
        )
        self.assertEqual(at_vocals.separate_timeout(100.0), 160.0)
        self.assertEqual(
            at_vocals.separate_memory_limit(100.0, physical=100 << 30),
            lyricsmith_stems.CHILD_MEMORY_BASE
            + lyricsmith_stems.CHILD_MEMORY_PER_SECOND * 100,
        )
        self.assertEqual(
            at_vocals.separate_memory_limit(100.0, physical=4 << 30),
            int((4 << 30) * lyricsmith_stems.CAP_FRACTION),
        )
        with mock.patch.object(lyricsmith_stems, "physical_memory", return_value=None):
            self.assertEqual(
                at_vocals.separate_memory_limit(10.0),
                lyricsmith_stems.CHILD_MEMORY_BASE
                + lyricsmith_stems.CHILD_MEMORY_PER_SECOND * 10,
            )

    def test_setup_problems_report_missing_packages_ffmpeg_and_models(self) -> None:
        sync_models = self.root / "models" / "sync"
        lines, problems = at_vocals.vocals_setup(
            sync_models,
            prog=("lyricsmith", "transcribe"),
            find_spec=lambda name: None if name in ("torch", "demucs") else object(),
            which=lambda _name: None,
        )
        joined = "\n".join(problems)
        self.assertTrue(lines)
        self.assertIn("torch", joined)
        self.assertIn("demucs", joined)
        self.assertIn("venv-sync", joined)
        self.assertIn("ffmpeg", joined)
        self.assertIn("missing model", joined)
        self.assertIn("fetch-models", joined)

    def test_setup_problems_detect_digest_mismatch_and_ok(self) -> None:
        sync_models = self.root / "models" / "sync"
        sync_models.mkdir(parents=True)
        for item in lyricsmith_stems.DEMUCS_FILES:
            (sync_models / item.name).write_bytes(b"wrong")
        _, problems = at_vocals.vocals_setup(
            sync_models,
            prog=("transcribe.py",),
            find_spec=lambda _n: object(),
            which=lambda _n: "/usr/bin/ffmpeg",
        )
        self.assertTrue(any("pinned digest" in p for p in problems))

        fake_spec = lyricsmith_stems.PinnedFile(
            "m.bin",
            "https://example.invalid/m",
            2,
            at_models.file_digest(sync_models / lyricsmith_stems.DEMUCS_BAG),
        )
        (sync_models / "m.bin").write_bytes(b"ok")
        fake_spec = lyricsmith_stems.PinnedFile(
            "m.bin",
            "https://example.invalid/m",
            2,
            at_models.file_digest(sync_models / "m.bin"),
        )
        with mock.patch.object(at_vocals, "DEMUCS_FILES", (fake_spec,)):
            lines, ok_problems = at_vocals.vocals_setup(
                sync_models,
                prog=("transcribe.py",),
                find_spec=lambda _n: object(),
                which=lambda _n: "/usr/bin/ffmpeg",
            )
        self.assertEqual(ok_problems, [])
        self.assertTrue(any("present" in line for line in lines))

    def test_demucs_model_problems_reports_oserror(self) -> None:
        sync_models = self.root / "models" / "sync_err"
        sync_models.mkdir(parents=True)
        (sync_models / "m.bin").write_bytes(b"ok")
        fake_spec = lyricsmith_stems.PinnedFile(
            "m.bin", "https://example.invalid/m", 2, "00"
        )
        with mock.patch.object(at_vocals, "DEMUCS_FILES", (fake_spec,)):
            for target, attr, msg in (
                (Path, "is_file", "no search"),
                (Path, "stat", "no stat"),
                (at_models, "file_digest", "no read"),
            ):
                with self.subTest(attr=attr):
                    with mock.patch.object(
                        target, attr, side_effect=PermissionError(msg)
                    ):
                        problems = at_vocals.demucs_model_problems(sync_models)
                    self.assertEqual(len(problems), 1)
                    self.assertIn("cannot be read", problems[0])

    def test_separate_one_success_and_failures(self) -> None:
        audio = self.root / "a.mp3"
        models = self.root / "m"
        workdir = self.root / "work"
        workdir.mkdir()

        def ok_run(
            argv: Sequence[str], *, timeout: float, memory_limit: int
        ) -> subprocess.CompletedProcess[str]:
            out = Path(argv[argv.index("--out") + 1])
            out.write_bytes(b"RIFF")
            return subprocess.CompletedProcess(list(argv), 0, "", "")

        got = at_vocals.separate_one(audio, models, workdir, run=ok_run)
        self.assertTrue(got.ok)
        self.assertTrue(got.wav.is_file())
        self.assertEqual(got.wav.parent.parent, workdir)

        def fail_with(exc_or_rc: BaseException | int) -> at_vocals.SeparateRun:
            def runner(
                argv: Sequence[str], *, timeout: float, memory_limit: int
            ) -> subprocess.CompletedProcess[str]:
                if isinstance(exc_or_rc, BaseException):
                    raise exc_or_rc
                return subprocess.CompletedProcess(list(argv), exc_or_rc, "", "boom\n")

            return at_vocals.separate_one(audio, models, workdir, run=runner)

        self.assertIn(
            "timed out", fail_with(subprocess.TimeoutExpired(["x"], 1)).detail[0]
        )
        self.assertIn(
            "memory bound",
            fail_with(bounded_run.MemoryLimitExceeded(["x"], 1 << 30, 2 << 30)).detail[
                0
            ],
        )
        self.assertIn("could not start", fail_with(OSError("no python")).detail[0])
        self.assertIn("exited 4", fail_with(4).detail[0])
        self.assertIn("left no vocal stem", fail_with(0).detail[0])
        self.assertEqual(at_vocals.txt_word_count(workdir), 0)


class TracksFromTest(IsolatedCase):
    """--tracks-from strict reading and deduplication."""

    def test_read_tracks_from_deduplicates_and_rejects_bad_files(self) -> None:
        a = str((self.root / "a.mp3").resolve())
        b = str((self.root / "b.mp3").resolve())
        good = self.root / "tracks.txt"
        good.write_text(f"{a}\n\n{b}\n{a}\n", encoding="utf-8", newline="\n")
        self.assertEqual(at_tracks.read_tracks_from(good), (Path(a), Path(b)))

        with self.assertRaisesRegex(SetupError, "cannot be read"):
            at_tracks.read_tracks_from(self.root / "missing.txt")

        bad = self.root / "bad.txt"
        bad.write_bytes(b"relative.mp3\n")
        with self.assertRaisesRegex(SetupError, "not a track list"):
            at_tracks.read_tracks_from(bad)

        with mock.patch.object(at_tracks, "MAX_TRACKS_FROM_BYTES", 5):
            with self.assertRaisesRegex(SetupError, "more than 5 bytes"):
                at_tracks.read_tracks_from(good)

    def test_containment_error_rejects_ntfs_junction_file_and_parent(self) -> None:
        import os
        import stat
        from types import SimpleNamespace

        lib = self.root / "lib"
        sub = lib / "junc"
        sub.mkdir(parents=True)
        track = sub / "01.mp3"
        track.write_bytes(b"")
        junction_stat = SimpleNamespace(
            st_mode=stat.S_IFDIR | 0o755, st_reparse_tag=0xA0000003
        )
        real_lstat = os.lstat

        def lstat_file_junction(p: object) -> object:
            return junction_stat if Path(str(p)) == track else real_lstat(str(p))

        with mock.patch.object(
            at_tracks.album_kit.ak_run_folders, "lstat", side_effect=lstat_file_junction
        ):
            self.assertEqual(
                at_tracks.containment_error(track, lib), "is a symbolic link"
            )

        def lstat_parent_junction(p: object) -> object:
            return junction_stat if Path(str(p)) == sub else real_lstat(str(p))

        with mock.patch.object(
            at_tracks.album_kit.ak_run_folders,
            "lstat",
            side_effect=lstat_parent_junction,
        ):
            self.assertEqual(
                at_tracks.containment_error(track, lib), "is inside a symbolic link"
            )


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
