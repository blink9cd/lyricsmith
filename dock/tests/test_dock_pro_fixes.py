"""TDD regression tests for Lyricsmith Dock Pro-Audit fixes."""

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

import dock  # noqa: E402 - puts dock_kit and src/ on sys.path
import dk_manifest  # noqa: E402 - dock_kit module
import dk_roles  # noqa: E402 - dock_kit module
import dk_settings_values  # noqa: E402 - dock_kit module
import dk_spool  # noqa: E402 - dock_kit module
import ld_child  # noqa: E402 - sibling src/ module
import ld_config_admin  # noqa: E402 - sibling src/ module
import ld_dispatch  # noqa: E402 - sibling src/ module
import ld_global  # noqa: E402 - sibling src/ module
import ld_sweep_record  # noqa: E402 - sibling src/ module


class ManifestProFixesTest(unittest.TestCase):
    """Manifest parity: offer_without_record, groups/subgroups, callouts, file/folder kinds."""

    def setUp(self) -> None:
        self.manifest = dk_manifest.load_manifest(dock.MANIFEST)

    def test_item_actions_offer_without_record_and_offered_on_all(self) -> None:
        no_rec = (
            "undo",
            "sync",
            "words",
            "transcribe",
            "check",
            "compare",
            "prune",
            "accept",
            "accept-preview",
            "strip",
        )
        for name in no_rec:
            with self.subTest(action=name):
                self.assertTrue(self.manifest.actions[name].offer_without_record)
        for name in (
            "undo",
            "words",
            "transcribe",
            "check",
            "compare",
            "prune",
            "accept",
            "accept-preview",
            "strip",
        ):
            with self.subTest(offered_on=name):
                offered = self.manifest.actions[name].offered_on
                self.assertIn("transcribe", offered)
                self.assertIn("prune", offered)

    def test_grouped_menus_subgroups_and_sweep_accept(self) -> None:
        actions = self.manifest.actions
        for name in ("sync", "words", "transcribe"):
            self.assertEqual(actions[name].group, "Timing")
        for name in ("undo", "accept-preview", "accept", "prune"):
            self.assertEqual(actions[name].group, "Undo")
        self.assertEqual(
            (actions["check"].group, actions["check"].subgroup), ("More", "Inspect")
        )
        self.assertEqual(
            (actions["compare"].group, actions["compare"].subgroup), ("More", "Inspect")
        )
        self.assertEqual(
            (actions["strip"].group, actions["strip"].subgroup), ("More", "Cleanup")
        )
        self.assertEqual(
            (actions["sweep-survey"].group, actions["sweep-survey"].subgroup),
            ("Library", "Scan"),
        )
        self.assertEqual(
            (actions["sweep-silence"].group, actions["sweep-silence"].subgroup),
            ("Library", "Scan"),
        )
        self.assertEqual(
            (actions["sweep"].group, actions["sweep"].subgroup), ("Library", "Fix")
        )
        self.assertEqual(
            (actions["rescan"].group, actions["rescan"].subgroup), ("Library", "Fix")
        )
        self.assertEqual(
            (actions["triage"].group, actions["triage"].subgroup),
            ("Library", "Inspect"),
        )
        self.assertEqual(
            (actions["sweep-accept"].group, actions["sweep-accept"].subgroup),
            ("Library", "Backups"),
        )
        self.assertIsNotNone(actions["sweep-accept"].confirm)
        self.assertEqual(
            (actions["setup-models"].group, actions["setup-models"].subgroup),
            ("Setup", "Models"),
        )
        self.assertEqual(
            (actions["fetch-large-model"].group, actions["fetch-large-model"].subgroup),
            ("Setup", "Models"),
        )
        for name in (
            "apply-config-settings",
            "apply-sync-python",
            "fix-config-permissions",
            "repair-config",
        ):
            self.assertEqual(
                (actions[name].group, actions[name].subgroup), ("Setup", "Config")
            )
        self.assertEqual(
            (actions["trim-history"].group, actions["trim-history"].subgroup),
            ("Setup", "Maintenance"),
        )

    def test_callouts_confirms_templates_cover_and_setting_kinds(self) -> None:
        actions = self.manifest.actions
        for name in ("run", "sync", "words", "accept"):
            with self.subTest(callouts=name):
                self.assertTrue(actions[name].callouts)
        self.assertIsNotNone(actions["transcribe"].confirm)
        transcribe_confirm = actions["transcribe"].confirm or ""
        self.assertNotIn("unless overwritten", transcribe_confirm)
        accept_confirm = actions["accept"].confirm or ""
        self.assertIn("→", accept_confirm)
        self.assertNotIn("->", accept_confirm)
        for callout in actions["accept"].callouts:
            self.assertNotEqual(callout.action, "accept-preview")
        self.assertIn("at_risk", actions["accept"].summary.sums["look"])
        rendered_compare = dk_manifest.render_summary(
            self.manifest,
            "agrees 2 · flagged 1 · no second source 3 · errors 0 · not judged 4",
            0,
            action="compare",
        )
        self.assertIn("3 no second source", rendered_compare)
        self.assertIn("4 not judged", rendered_compare)
        settings = {s.key: s for s in self.manifest.settings}
        self.assertEqual(settings["sync_heard_dir"].kind, "folder")
        for key in (
            "tag_refresh_script",
            "sync_python",
            "whisper_cli",
            "sync_by_hand_list",
        ):
            self.assertEqual(settings[key].kind, "file")
        assert self.manifest.app is not None and self.manifest.app.cover is not None
        self.assertTrue(self.manifest.app.cover.row_thumbnail)
        self.assertTrue(self.manifest.app.cover.show_on_finished)


class DockArgvRoutingTest(unittest.TestCase):
    """``dock.py`` only dispatches when ``argv[0]`` is ``--dispatch``."""

    def test_item_named_double_dash_dispatch_does_not_hijack_routing(self) -> None:
        called: list[list[str]] = []

        def fake_kit(
            argv: list[str], *, manifest: Path, entry: Path, albums: object
        ) -> int:
            called.append(argv)
            return 0

        code = dock.main(["--mode", "drop", "--item", "--dispatch"], kit_main=fake_kit)
        self.assertEqual(code, 0)
        self.assertEqual(called, [["--mode", "drop", "--item", "--dispatch"]])


class DispatchProFixesTest(unittest.TestCase):
    """Dispatch timeout, vocals sync venv, config clobber, roles, validation, sweep-accept."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "home"
        self.home.mkdir()
        env_patch = mock.patch.dict(
            os.environ, {"HOME": str(self.home), "XDG_CONFIG_HOME": ""}, clear=False
        )
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self.album = Path(self._tmp.name) / "Artist" / "Album"
        self.album.mkdir(parents=True)
        self.track = self.album / "01 Song.mp3"
        self.track.write_bytes(b"mp3")

    def test_transcribe_auto_refresh_uses_7200s_timeout_and_vocals_uses_sync_python(
        self,
    ) -> None:
        timeouts: list[float] = []
        seen_argv: list[list[str]] = []

        def fake_child(
            argv: list[str],
            *,
            timeout: float = 0.0,
            stop_grace_s: float = 0.0,
            kill_wait_s: float = 0.0,
        ) -> int:
            del stop_grace_s, kill_wait_s
            seen_argv.append(argv)
            timeouts.append(timeout)
            return 0

        fake_sync_py = self.home / "sync-py"
        fake_sync_py.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
        if os.name == "posix":
            os.chmod(fake_sync_py, 0o755)
        state = dk_spool.state_dir("lyricsmith", self.home)
        dk_spool.make_private_dir(state)
        dk_roles.write_roles(state, {"sync": str(fake_sync_py)})
        with mock.patch.object(ld_dispatch, "_run_child_argv", side_effect=fake_child):
            code = ld_dispatch.main(
                [
                    "--dispatch",
                    "transcribe",
                    "--item",
                    str(self.track),
                    "--vocals",
                    "--auto-tag-refresh",
                ],
                refresh_fn=lambda _p: 0,
            )
        self.assertEqual(code, 0)
        self.assertEqual(timeouts, [ld_dispatch._SYNC_TIMEOUT_S])
        self.assertEqual(seen_argv[0][0], str(fake_sync_py))

        # Non-executable or missing sync interpreter fails before exec.
        if os.name == "posix":
            os.chmod(fake_sync_py, 0o644)
            with mock.patch.object(sys, "stderr", io.StringIO()):
                self.assertEqual(
                    ld_dispatch.main(
                        [
                            "--dispatch",
                            "transcribe",
                            "--item",
                            str(self.track),
                            "--vocals",
                        ],
                        runner=lambda _a: 0,
                    ),
                    2,
                )
        err_exec = io.StringIO()
        with (
            mock.patch.object(os, "execv", side_effect=OSError("bad exec")),
            mock.patch.object(sys, "stderr", err_exec),
        ):
            self.assertEqual(ld_dispatch._exec_argv(["/no/such/python"]), 2)
        self.assertIn("could not execute", err_exec.getvalue())

    def test_transcribe_vocals_without_sync_role_fails_clearly(self) -> None:
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            code = ld_dispatch.main(
                ["--dispatch", "transcribe", "--item", str(self.track), "--vocals"],
                runner=lambda _a: 0,
            )
        self.assertEqual(code, 2)
        self.assertIn("sync", err.getvalue().lower())
        state = dk_spool.state_dir("lyricsmith", self.home)
        dk_spool.make_private_dir(state)
        (state / dk_roles.ROLES_FILE).write_text(
            "{corrupt", encoding="utf-8", newline="\n"
        )
        with mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(
                ld_dispatch.main(
                    ["--dispatch", "transcribe", "--item", str(self.track), "--vocals"],
                    runner=lambda _a: 0,
                ),
                2,
            )

    def test_apply_config_settings_preserves_auto_true_and_fails_on_corrupt_settings(
        self,
    ) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(
            "[tag_refresh]\nauto = true\n", encoding="utf-8", newline="\n"
        )
        state = dk_spool.state_dir("lyricsmith", self.home)
        dk_spool.make_private_dir(state)
        dk_settings_values.write_values(state, {"library_path": str(self.home)})
        self.assertEqual(ld_dispatch.main(["--dispatch", "apply-config-settings"]), 0)
        parsed = tomllib.loads(config.read_text(encoding="utf-8"))
        self.assertTrue(parsed["tag_refresh"]["auto"])

        # Corrupt tool-settings.json must fail non-zero, not silently exit 0.
        (state / dk_settings_values.SETTINGS_FILE).write_text(
            "{corrupt", encoding="utf-8", newline="\n"
        )
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            code = ld_dispatch.main(["--dispatch", "apply-config-settings"])
        self.assertEqual(code, 1)
        self.assertIn("config-settings: 0 updated · 1 failed", out.getvalue())

    def test_apply_sync_python_refuses_corrupt_roles_json(self) -> None:
        fake_py = self.home / "sync-py"
        fake_py.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
        os.chmod(fake_py, 0o700)
        state = dk_spool.state_dir("lyricsmith", self.home)
        dk_spool.make_private_dir(state)
        roles_file = state / dk_roles.ROLES_FILE
        roles_file.write_text("{corrupt", encoding="utf-8", newline="\n")
        buf = io.StringIO()
        code = ld_config_admin.run_apply_sync_python(
            sync_python=fake_py,
            environ={"HOME": str(self.home)},
            probe=lambda _p: (),
            stream=buf,
        )
        self.assertEqual(code, 1)
        self.assertEqual(roles_file.read_text(encoding="utf-8"), "{corrupt")
        self.assertIn("Existing roles.json is invalid", buf.getvalue())
        self.assertNotIn("Could not write roles.json", buf.getvalue())

    def test_conflicting_settings_rejected_and_interrupted_skips_tag_refresh(
        self,
    ) -> None:
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            for argv in (
                [
                    "--dispatch",
                    "sync",
                    "--item",
                    str(self.album),
                    "--heard-dir",
                    str(self.album),
                ],
                [
                    "--dispatch",
                    "run",
                    "--item",
                    str(self.album),
                    "--offline",
                    "--fresh",
                ],
                [
                    "--dispatch",
                    "run",
                    "--item",
                    str(self.album),
                    "--offline",
                    "--refetch-untimed",
                ],
                [
                    "--dispatch",
                    "run",
                    "--item",
                    str(self.album),
                    "--offline",
                    "--refetch-implausible",
                ],
                [
                    "--dispatch",
                    "run",
                    "--item",
                    str(self.album),
                    "--offline",
                    "--only-providers",
                    "lrclib",
                ],
                [
                    "--dispatch",
                    "run",
                    "--item",
                    str(self.album),
                    "--fresh",
                    "--refetch-untimed",
                ],
                [
                    "--dispatch",
                    "run",
                    "--item",
                    str(self.album),
                    "--fresh",
                    "--refetch-implausible",
                ],
                [
                    "--dispatch",
                    "run",
                    "--item",
                    str(self.album),
                    "--only-providers",
                    "lrclib",
                    "--no-genius",
                ],
                [
                    "--dispatch",
                    "compare",
                    "--item",
                    str(self.album),
                    "--offline",
                    "--fresh",
                ],
                ["--dispatch", "sweep", "--offline", "--refetch-untimed"],
                ["--dispatch", "sweep", "--offline", "--refetch-implausible"],
            ):
                self.assertEqual(ld_dispatch.main(argv, runner=lambda _a: 0), 2)
        refreshed: list[Path] = []

        def record_refresh(path: Path) -> int:
            refreshed.append(path)
            return 0

        code = ld_dispatch.main(
            ["--dispatch", "run", "--item", str(self.album), "--auto-tag-refresh"],
            runner=lambda _a: ld_child.EXIT_INTERRUPTED,
            refresh_fn=record_refresh,
        )
        self.assertEqual(code, ld_child.EXIT_INTERRUPTED)
        self.assertEqual(refreshed, [])

    def test_sweep_accept_dispatch_and_single_track_notice(self) -> None:
        seen: list[list[str]] = []

        def fake_sweep_runner(argv: list[str]) -> tuple[int, list[str]]:
            seen.append(argv)
            return (
                0,
                [
                    "unrelated header",
                    "albums 2 · cleared 1 · refused 0 · holding at-risk tracks 0 · no run 1 · skipped 0 · errors 0",
                ],
            )

        buf = io.StringIO()
        code = ld_global.run_sweep(
            mode="accept", library=self.home, runner=fake_sweep_runner, stream=buf
        )
        self.assertEqual(code, 0)
        self.assertIn("--apply", seen[0])
        self.assertIn(
            "sweep-accept: 1 cleared · 0 refused · 0 at risk · 0 errors",
            buf.getvalue(),
        )
        with mock.patch("ld_global.run_sweep", return_value=0) as m:
            self.assertEqual(
                ld_dispatch.main(
                    ["--dispatch", "sweep-accept", "--library", str(self.home)],
                    runner=lambda _a: 0,
                ),
                0,
            )
            m.assert_called_once()
        fail_summary, _ = ld_sweep_record.sweep_record_and_summary(
            "accept", ["no summary"], self.home, code=2
        )
        self.assertIn("1 errors", fail_summary)
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            ld_dispatch.main(
                ["--dispatch", "prune", "--item", str(self.track)],
                runner=lambda _a: 0,
            )
        self.assertIn("whole album", err.getvalue().lower())


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
