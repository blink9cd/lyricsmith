"""Tests for extended item, maintenance, sweep, and accept dispatch modes."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
if str(_DOCK_DIR) not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR))

import dock  # noqa: E402, F401 - puts dock_kit and src/ on sys.path
import ld_dispatch  # noqa: E402 - sibling module


class DispatchExtraTest(unittest.TestCase):
    """Covers accept refusal forwarding, new item modes, and global maintenance modes."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "home"
        self.home.mkdir()
        env_patch = mock.patch.dict(
            os.environ,
            {"HOME": str(self.home), "XDG_CONFIG_HOME": ""},
            clear=False,
        )
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self.album = Path(self._tmp.name) / "Album"
        self.album.mkdir()
        self.track = self.album / "01 Song.mp3"
        self.track.write_bytes(b"mp3")

    def test_accept_and_accept_preview_forward_refusals_to_stderr_on_exit_two(
        self,
    ) -> None:
        err = io.StringIO()
        code = ld_dispatch._run_accept_with_refusals(
            ["py", "lyricsmith.py", "album", "--mode", "accept", "--apply"],
            stream_runner=lambda _argv: (
                2,
                [
                    "refused: unfinished run: 20260101T000000Z is unfinished",
                    "refused: nothing was removed",
                ],
            ),
            err_stream=err,
        )
        self.assertEqual(code, 2)
        self.assertIn("unfinished run", err.getvalue())
        self.assertNotIn("nothing was removed", err.getvalue())

        err = io.StringIO()
        code = ld_dispatch._run_accept_with_refusals(
            ["py", "lyricsmith.py", "album", "--mode", "accept"],
            stream_runner=lambda _argv: (2, ["refused: nothing was removed"]),
            err_stream=err,
        )
        self.assertEqual(code, 2)
        self.assertIn("nothing was removed", err.getvalue())

        err = io.StringIO()
        code = ld_dispatch._run_accept_with_refusals(
            ["py", "lyricsmith.py", "album", "--mode", "accept"],
            stream_runner=lambda _argv: (0, ["refused: ignored on exit zero"]),
            err_stream=err,
        )
        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")

        err = io.StringIO()
        code = ld_dispatch._run_accept_with_refusals(
            ["py", "lyricsmith.py", "album", "--mode", "accept"],
            stream_runner=lambda _argv: (2, ["ERROR: album locked"]),
            err_stream=err,
        )
        self.assertEqual(code, 2)
        self.assertIn("ERROR: album locked", err.getvalue())

    def test_new_item_modes_and_scoped_settings_dispatch(self) -> None:
        seen: list[list[str]] = []

        def capture(argv: list[str]) -> int:
            seen.append(argv)
            return 0

        code = ld_dispatch.main(
            [
                "--dispatch",
                "run",
                "--item",
                str(self.album),
                "--no-genius",
                "--no-netease",
                "--no-bandcamp",
                "--no-youtube-music",
                "--no-tekstowo",
                "--lang",
                "fra",
                "--refetch-untimed",
                "--refetch-implausible",
                "--sync-overwrite",
                "--whisper-cli",
                "/bin/whisper-cli",
            ],
            runner=capture,
        )
        self.assertEqual(code, 0)
        for flag in (
            "--no-genius",
            "--no-netease",
            "--no-bandcamp",
            "--no-youtube-music",
            "--no-tekstowo",
            "--lang",
            "--refetch-untimed",
            "--refetch-implausible",
        ):
            self.assertIn(flag, seen[-1])
        self.assertNotIn("--overwrite", seen[-1])
        self.assertNotIn("--whisper-cli", seen[-1])

        code = ld_dispatch.main(
            ["--dispatch", "run", "--item", str(self.album), "--fresh"],
            runner=capture,
        )
        self.assertEqual(code, 0)
        self.assertIn("--fresh", seen[-1])

        code = ld_dispatch.main(
            [
                "--dispatch",
                "run",
                "--item",
                str(self.album),
                "--only-providers",
                "lrclib",
            ],
            runner=capture,
        )
        self.assertEqual(code, 0)
        self.assertIn("--only-providers", seen[-1])

        code = ld_dispatch.main(
            ["--dispatch", "run", "--item", str(self.album), "--offline"],
            runner=capture,
        )
        self.assertEqual(code, 0)
        self.assertIn("--offline", seen[-1])

        for mode in ("strip", "prune", "check", "compare", "accept-preview"):
            with self.subTest(mode=mode):
                rc = ld_dispatch.main(
                    ["--dispatch", mode, "--item", str(self.track)], runner=capture
                )
                self.assertEqual(rc, 0)

        code = ld_dispatch.main(
            [
                "--dispatch",
                "sync",
                "--item",
                str(self.album),
                "--sync-overwrite",
                "--by-hand-list",
                str(self.album / "byhand.txt"),
                "--heard-dir",
                str(self.album / "heard"),
                "--whisper-cli",
                "/bin/whisper-cli",
            ],
            runner=capture,
        )
        self.assertEqual(code, 0)
        for flag in ("--overwrite", "--by-hand-list", "--heard-dir", "--whisper-cli"):
            self.assertIn(flag, seen[-1])

        fake_sync_py = self.home / "sync-py"
        fake_sync_py.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
        if os.name == "posix":
            os.chmod(fake_sync_py, 0o755)
        import dk_roles
        import dk_spool

        state = dk_spool.state_dir("lyricsmith", self.home)
        dk_spool.make_private_dir(state)
        dk_roles.write_roles(state, {"sync": str(fake_sync_py)})
        with (
            mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=False),
            mock.patch.object(
                ld_dispatch, "_default_whisper_model_dir", return_value=self.album
            ),
        ):
            code = ld_dispatch.main(
                [
                    "--dispatch",
                    "transcribe",
                    "--item",
                    str(self.track),
                    "--language",
                    "auto",
                    "--whisper-cli",
                    "/bin/whisper-cli",
                    "--whisper-model",
                    "ggml-large-v3.bin",
                    "--vocals",
                    "--auto-tag-refresh",
                ],
                runner=capture,
                refresh_fn=lambda _p: 0,
            )
        self.assertEqual(code, 0)
        for flag in (
            "--language",
            "--whisper-cli",
            "--model",
            "--vocals",
            "--changed-list",
        ):
            self.assertIn(flag, seen[-1])
        code = ld_dispatch.main(
            ["--dispatch", "transcribe", "--item", str(self.track)],
            runner=capture,
        )
        self.assertEqual(code, 0)
        for flag in ("--language", "--whisper-cli", "--model", "--vocals"):
            self.assertNotIn(flag, seen[-1])
        self.assertEqual(
            ld_dispatch.transcribe_argv(self.track, python="py")[:4],
            ["py", str(ld_dispatch.LYRICSMITH_SCRIPT), "transcribe", "--mode"],
        )

    def test_new_global_maintenance_and_sweep_modes_dispatch(self) -> None:
        with mock.patch(
            "ld_config_admin.run_fix_config_permissions", return_value=0
        ) as m:
            self.assertEqual(
                ld_dispatch.main(["--dispatch", "fix-config-permissions"]), 0
            )
            m.assert_called_once()
        with mock.patch("ld_config_admin.run_repair_config", return_value=0) as m:
            self.assertEqual(ld_dispatch.main(["--dispatch", "repair-config"]), 0)
            m.assert_called_once()
        with mock.patch("ld_config_admin.run_apply_sync_python", return_value=0) as m:
            self.assertEqual(
                ld_dispatch.main(
                    ["--dispatch", "apply-sync-python", "--sync-python", "/py"]
                ),
                0,
            )
            m.assert_called_once()
        with mock.patch(
            "ld_config_admin.run_apply_config_settings", return_value=0
        ) as m:
            self.assertEqual(
                ld_dispatch.main(
                    [
                        "--dispatch",
                        "apply-config-settings",
                        "--no-lyrics-genres",
                        "Podcast",
                        "--auto-tag-refresh",
                        "--tag-refresh-script",
                        "/tr",
                    ]
                ),
                0,
            )
            m.assert_called_once()
        with mock.patch("ld_config_admin.run_trim_history", return_value=0) as m:
            self.assertEqual(ld_dispatch.main(["--dispatch", "trim-history"]), 0)
            m.assert_called_once()
        with mock.patch("ld_global.run_setup_models", return_value=0) as m:
            self.assertEqual(ld_dispatch.main(["--dispatch", "fetch-large-model"]), 0)
            m.assert_called_once_with(
                whisper_model=ld_dispatch.ld_global.LARGE_MODEL_NAME
            )
        for mode in ("sweep-survey", "sweep-silence"):
            with mock.patch("ld_global.run_sweep", return_value=0) as m:
                self.assertEqual(
                    ld_dispatch.main(
                        ["--dispatch", mode, "--library", str(self.album)],
                        runner=lambda _: 0,
                    ),
                    0,
                )
                m.assert_called_once()
        with mock.patch.object(
            ld_dispatch, "_run_accept_with_refusals", return_value=2
        ) as m:
            self.assertEqual(
                ld_dispatch.main(["--dispatch", "accept", "--item", str(self.album)]), 2
            )
            m.assert_called_once()

    def test_apply_config_settings_clears_and_disables_from_settings_or_flags(
        self,
    ) -> None:
        import dk_settings_values
        import dk_spool

        with mock.patch(
            "ld_config_admin.run_apply_config_settings", return_value=0
        ) as m:
            self.assertEqual(
                ld_dispatch.main(["--dispatch", "apply-config-settings"]), 0
            )
            m.assert_called_once_with(
                no_lyrics_genres=None,
                auto_tag_refresh=None,
                clear_auto_tag_refresh=False,
                tag_refresh_script=None,
            )

        with mock.patch(
            "ld_config_admin.run_apply_config_settings", return_value=0
        ) as m:
            self.assertEqual(
                ld_dispatch.main(
                    [
                        "--dispatch",
                        "apply-config-settings",
                        "--clear-no-lyrics-genres",
                        "--clear-tag-refresh-script",
                    ]
                ),
                0,
            )
            m.assert_called_once_with(
                no_lyrics_genres="",
                auto_tag_refresh=None,
                clear_auto_tag_refresh=False,
                tag_refresh_script="",
            )

        with mock.patch(
            "ld_config_admin.run_apply_config_settings", return_value=0
        ) as m:
            self.assertEqual(
                ld_dispatch.main(
                    [
                        "--dispatch",
                        "apply-config-settings",
                        "--no-lyrics-genres",
                        "",
                        "--tag-refresh-script",
                        "",
                    ]
                ),
                0,
            )
            m.assert_called_once_with(
                no_lyrics_genres="",
                auto_tag_refresh=None,
                clear_auto_tag_refresh=False,
                tag_refresh_script="",
            )

        # When tool-settings.json omits keys, leave hand-edited config.toml untouched.
        with tempfile.TemporaryDirectory() as home_tmp:
            home = Path(home_tmp)
            state = dk_spool.state_dir("lyricsmith", home)
            dk_spool.make_private_dir(state)
            dk_settings_values.write_values(state, {"library_path": str(home)})
            with (
                mock.patch.dict("os.environ", {"HOME": str(home)}, clear=False),
                mock.patch(
                    "ld_config_admin.run_apply_config_settings", return_value=0
                ) as m,
            ):
                self.assertEqual(
                    ld_dispatch.main(["--dispatch", "apply-config-settings"]), 0
                )
                m.assert_called_once_with(
                    no_lyrics_genres=None,
                    auto_tag_refresh=None,
                    clear_auto_tag_refresh=False,
                    tag_refresh_script=None,
                )
            # Corrupt tool-settings.json fails non-zero cleanly.
            (state / dk_settings_values.SETTINGS_FILE).write_text(
                "{not json", encoding="utf-8", newline="\n"
            )
            with mock.patch.dict("os.environ", {"HOME": str(home)}, clear=False):
                self.assertEqual(
                    ld_dispatch.main(["--dispatch", "apply-config-settings"]), 1
                )

        # End-to-end: absent keys preserve hand-edited [no_lyrics] and [tag_refresh] script.
        with tempfile.TemporaryDirectory() as home_tmp:
            home = Path(home_tmp).resolve()
            state = dk_spool.state_dir("lyricsmith", home)
            dk_spool.make_private_dir(state)
            dk_settings_values.write_values(state, {"library_path": str(home)})
            config = home / ".config" / "lyricsmith" / "config.toml"
            config.parent.mkdir(parents=True)
            config.write_text(
                '[genius]\naccess_token = "tok"\n\n'
                '[no_lyrics]\ngenres = ["Podcast"]\n\n'
                '[tag_refresh]\nscript = "/opt/bin/tag_refresh"\n',
                encoding="utf-8",
                newline="\n",
            )
            with mock.patch.dict(
                os.environ,
                {"HOME": str(home), "XDG_CONFIG_HOME": ""},
                clear=False,
            ):
                self.assertEqual(
                    ld_dispatch.main(["--dispatch", "apply-config-settings"]), 0
                )
            parsed = tomllib.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(parsed["no_lyrics"], {"genres": ["Podcast"]})
            self.assertEqual(parsed["genius"], {"access_token": "tok"})
            self.assertEqual(parsed["tag_refresh"], {"script": "/opt/bin/tag_refresh"})

    def test_argv_builders_reject_leading_dash_values(self) -> None:
        import argparse
        import ld_argv

        base = argparse.Namespace(
            no_genius=False,
            no_netease=False,
            no_bandcamp=False,
            no_youtube_music=False,
            no_tekstowo=False,
            only_providers=None,
            lang=None,
            offline=False,
            fresh=False,
            refetch_untimed=False,
            refetch_implausible=False,
            sync_overwrite=False,
            by_hand_list="-evil",
            heard_dir=None,
            whisper_cli=None,
            language=None,
            whisper_model=None,
            vocals=False,
        )
        with self.assertRaises(ValueError):
            ld_argv.sync_argv("sync", self.album, parsed=base)
        base.by_hand_list = None
        base.whisper_cli = "-evil"
        with self.assertRaises(ValueError):
            ld_argv.transcribe_argv(self.track, parsed=base)
        base.whisper_cli = None
        for bad_model in (
            "../evil.bin",
            "sub/model.bin",
            "sub\\model.bin",
            ".",
            "..",
            "bad\x00.bin",
            "C:evil.bin",
            "   ",
        ):
            base.whisper_model = bad_model
            with self.assertRaises(ValueError):
                ld_argv.transcribe_argv(self.track, parsed=base)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
