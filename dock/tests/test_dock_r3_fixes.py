"""Round 3 Pro Review regression tests for lyricsmith Dock."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
_SRC_DIR = _DOCK_DIR / "src"
for _path in (_DOCK_DIR, _SRC_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import dock as _dock  # noqa: E402, F401 - puts dock_kit/src on sys.path
import dk_roles  # noqa: E402 - on sys.path after dock import
import dk_settings_values  # noqa: E402 - on sys.path after dock import
import dk_spool  # noqa: E402 - on sys.path after dock import
import ld_child  # noqa: E402 - sibling src/
import ld_config_toml  # noqa: E402 - sibling src/
import ld_dispatch  # noqa: E402 - sibling src/
import ld_doctor  # noqa: E402 - sibling src/
import ld_global  # noqa: E402 - sibling src/
import ld_record  # noqa: E402 - sibling src/

_MANIFEST_PATH = _DOCK_DIR / "lyricsmith.dock.json"


def _parse_record(output: str) -> dict[str, object]:
    for line in output.splitlines():
        if line.startswith(ld_record.RECORD_PREFIX):
            parsed = json.loads(line.removeprefix(ld_record.RECORD_PREFIX))
            assert isinstance(parsed, dict)
            return parsed
    raise AssertionError(f"missing dock-record line in:\n{output}")


class ChildBudgetsTest(unittest.TestCase):
    """Per-action timeout and stop-grace budgets stay strictly below manifest limits."""

    def test_all_action_budgets_fit_under_manifest_limits(self) -> None:
        manifest = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
        actions = manifest["actions"]
        expected_actions = {
            "run",
            "undo",
            "strip",
            "accept",
            "accept-preview",
            "prune",
            "check",
            "compare",
            "sync",
            "words",
            "transcribe",
            "setup-models",
            "fetch-large-model",
            "sweep",
            "sweep-survey",
            "sweep-silence",
            "sweep-accept",
            "rescan",
        }
        self.assertEqual(set(ld_child.ACTION_BUDGETS), expected_actions)
        for name, budget in ld_child.ACTION_BUDGETS.items():
            action_cfg = actions[name]
            self.assertLess(
                budget.timeout,
                action_cfg["timeout_seconds"],
                f"{name}: timeout must be below manifest timeout_seconds",
            )
            self.assertLess(
                budget.stop_grace_s + budget.kill_wait_s,
                action_cfg["stop"]["grace_seconds"],
                f"{name}: stop_grace_s + kill_wait_s must be below manifest grace_seconds",
            )

    def test_dispatch_and_global_pass_per_action_budgets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            album = Path(tmp) / "Album"
            album.mkdir()
            seen_grace: list[tuple[float, float, float]] = []

            def fake_child(
                argv: list[str],
                *,
                timeout: float,
                stop_grace_s: float = 0.0,
                kill_wait_s: float = 0.0,
            ) -> int:
                del argv
                seen_grace.append((timeout, stop_grace_s, kill_wait_s))
                return 0

            with mock.patch.object(
                ld_dispatch, "_run_child_argv", side_effect=fake_child
            ):
                self.assertEqual(
                    ld_dispatch.main(
                        [
                            "--dispatch",
                            "undo",
                            "--item",
                            str(album),
                            "--auto-tag-refresh",
                        ],
                        refresh_fn=lambda _p: 0,
                    ),
                    0,
                )
            undo_budget = ld_child.budget_for_action("undo")
            self.assertEqual(
                seen_grace,
                [
                    (
                        undo_budget.timeout,
                        undo_budget.stop_grace_s,
                        undo_budget.kill_wait_s,
                    )
                ],
            )

            seen_stream: list[tuple[float, float, float]] = []

            def fake_stream(
                argv: list[str],
                *,
                budget: ld_child.ChildBudget,
            ) -> tuple[int, list[str]]:
                del argv
                seen_stream.append(
                    (budget.timeout, budget.stop_grace_s, budget.kill_wait_s)
                )
                return 0, []

            with mock.patch.object(
                ld_dispatch, "_default_accept_stream", side_effect=fake_stream
            ):
                self.assertEqual(
                    ld_dispatch.main(
                        ["--dispatch", "accept-preview", "--item", str(album)]
                    ),
                    0,
                )
            preview_budget = ld_child.budget_for_action("accept-preview")
            self.assertEqual(
                seen_stream,
                [
                    (
                        preview_budget.timeout,
                        preview_budget.stop_grace_s,
                        preview_budget.kill_wait_s,
                    )
                ],
            )

        # Global sweep-survey and sweep-accept pass their own budgets to passthrough.
        seen_passthrough: list[ld_child.ChildBudget] = []

        def fake_passthrough(
            argv: list[str], *, budget: ld_child.ChildBudget | None = None
        ) -> tuple[int, list[str]]:
            del argv
            assert budget is not None
            seen_passthrough.append(budget)
            return 0, []

        with mock.patch.object(
            ld_global, "_run_passthrough_subprocess", side_effect=fake_passthrough
        ):
            ld_global.run_sweep(mode="survey", stream=io.StringIO())
            ld_global.run_sweep(mode="accept", stream=io.StringIO())
            ld_global.run_rescan(stream=io.StringIO())
        self.assertEqual(
            seen_passthrough,
            [
                ld_child.budget_for_action("sweep-survey"),
                ld_child.budget_for_action("sweep-accept"),
                ld_child.budget_for_action("rescan"),
            ],
        )


class RescanSettingsValidationTest(unittest.TestCase):
    """``rescan`` rejects unsupported fetching flags before launching a child."""

    def test_rescan_rejects_unsupported_flags(self) -> None:
        cases = [
            (["--offline"], "--offline"),
            (["--only-providers", "lrclib"], "--only-providers"),
            (["--fresh"], "--fresh"),
            (["--refetch-untimed"], "--refetch-untimed"),
            (["--refetch-implausible"], "--refetch-implausible"),
        ]
        for extra, expected in cases:
            err = io.StringIO()
            called: list[list[str]] = []

            def _record(argv: list[str]) -> int:
                called.append(argv)
                return 0

            with mock.patch.object(sys, "stderr", err):
                code = ld_dispatch.main(
                    ["--dispatch", "rescan", *extra],
                    runner=_record,
                )
            self.assertEqual(code, 2, f"expected exit 2 for {extra}")
            self.assertIn(expected, err.getvalue())
            self.assertEqual(called, [])


class SetupModelsInterruptAndEchoTest(unittest.TestCase):
    """``setup-models`` stops on SIGINT without starting sync and avoids double echo."""

    def test_setup_models_interrupt_stops_before_sync_and_returns_130(self) -> None:
        calls: list[list[str]] = []

        def fake_capture(argv: list[str]) -> tuple[int, str]:
            calls.append(argv)
            return ld_child.EXIT_INTERRUPTED, "present     ggml-large-v3-turbo.bin\n"

        buf = io.StringIO()
        code = ld_global.run_setup_models(
            python="py",
            script=Path("/proj/lyricsmith.py"),
            run_capture=fake_capture,
            stream=buf,
        )
        self.assertEqual(code, ld_child.EXIT_INTERRUPTED)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][2], "transcribe")
        rec = _parse_record(buf.getvalue())
        items = rec["items"]
        assert isinstance(items, list)
        interrupted_rows = [
            item for item in items if item.get("badge") == "interrupted"
        ]
        self.assertEqual(len(interrupted_rows), 1)
        self.assertEqual(interrupted_rows[0]["status"], "info")
        self.assertFalse(any(item.get("status") == "fail" for item in items))

    def test_setup_models_live_stream_does_not_duplicate_output(self) -> None:
        def fake_streaming(
            argv: list[str],
            *,
            timeout: float,
            stop_grace_s: float = 0.0,
            kill_wait_s: float = 0.0,
            out_stream: io.TextIOBase | None = None,
        ) -> tuple[int, list[str], list[str]]:
            del argv, timeout, stop_grace_s, kill_wait_s
            line = "present     model-a.bin"
            target = sys.stdout if out_stream is None else out_stream
            target.write(line + "\n")
            return 0, [line], []

        buf = io.StringIO()
        with (
            mock.patch.object(
                ld_child, "run_streaming_child", side_effect=fake_streaming
            ),
            mock.patch.object(sys, "stdout", buf),
        ):
            code = ld_global.run_setup_models(
                whisper_model=ld_global.LARGE_MODEL_NAME,
                python="py",
                script=Path("/proj/lyricsmith.py"),
                stream=buf,
            )
        self.assertEqual(code, 0)
        self.assertEqual(buf.getvalue().count("present     model-a.bin"), 1)


class ConfigClearAndKeptSurfaceTest(unittest.TestCase):
    """``Save config settings`` surfaces kept config keys and clear actions work."""

    def test_kept_keys_are_surfaced_with_clear_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"HOME": tmp, "XDG_CONFIG_HOME": tmp}
            cfg = Path(tmp) / "lyricsmith" / "config.toml"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(
                '[no_lyrics]\ngenres = ["Classical"]\n\n'
                '[tag_refresh]\nscript = "/usr/local/bin/tag_refresh"\n',
                encoding="utf-8",
                newline="\n",
            )
            buf = io.StringIO()
            code = ld_config_toml.run_apply_config_settings(
                no_lyrics_genres=None,
                auto_tag_refresh=None,
                tag_refresh_script=None,
                environ=env,
                stream=buf,
            )
            self.assertEqual(code, 0)
            rec = _parse_record(buf.getvalue())
            items = rec["items"]
            assert isinstance(items, list)
            by_name = {item["name"]: item for item in items}
            self.assertEqual(by_name["[no_lyrics] genres"]["badge"], "kept")
            self.assertEqual(
                by_name["[no_lyrics] genres"]["action"]["target"],
                "clear-no-lyrics-genres",
            )
            self.assertEqual(by_name["[tag_refresh] script"]["badge"], "kept")
            self.assertEqual(
                by_name["[tag_refresh] script"]["action"]["target"],
                "clear-tag-refresh-script",
            )

    def test_manifest_declares_clear_actions(self) -> None:
        manifest = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
        actions = manifest["actions"]
        self.assertIn("clear-no-lyrics-genres", actions)
        self.assertIn("clear-tag-refresh-script", actions)
        self.assertEqual(actions["clear-no-lyrics-genres"]["group"], "Setup")
        self.assertEqual(actions["clear-tag-refresh-script"]["group"], "Setup")
        with mock.patch(
            "ld_config_admin.run_apply_config_settings", return_value=0
        ) as m:
            self.assertEqual(
                ld_dispatch.main(
                    [
                        "--dispatch",
                        "apply-config-settings",
                        "--clear-no-lyrics-genres",
                    ]
                ),
                0,
            )
            m.assert_called_once_with(
                no_lyrics_genres="",
                auto_tag_refresh=None,
                clear_auto_tag_refresh=False,
                tag_refresh_script=None,
            )


class SyncRoleSingleSourceAndDoctorTest(unittest.TestCase):
    """``roles.json`` is single source of truth; doctor warns on mismatch & bad contact."""

    def test_transcribe_vocals_ignores_unapplied_sync_python_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            track = home / "01.mp3"
            track.write_bytes(b"mp3")
            unapplied = home / "unapplied-py"
            unapplied.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
            if os.name == "posix":
                os.chmod(unapplied, 0o755)
            err = io.StringIO()
            with (
                mock.patch.dict(os.environ, {"HOME": tmp}, clear=False),
                mock.patch.object(sys, "stderr", err),
            ):
                code = ld_dispatch.main(
                    [
                        "--dispatch",
                        "transcribe",
                        "--item",
                        str(track),
                        "--vocals",
                        "--sync-python",
                        str(unapplied),
                    ],
                    runner=lambda _a: 0,
                )
            self.assertEqual(code, 2)
            self.assertIn("Apply sync Python", err.getvalue())

    def test_doctor_warns_when_sync_python_differs_and_reveals_corrupt_roles(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            lib = home / "Music"
            lib.mkdir()
            role_py = home / "role-py"
            other_py = home / "other-py"
            for candidate in (role_py, other_py):
                candidate.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
                if os.name == "posix":
                    os.chmod(candidate, 0o755)
            seams = ld_doctor.DoctorSeams(
                environ={"HOME": tmp},
                find_spec=lambda _n: object(),
                which=lambda n: f"/usr/bin/{n}",
                transcribe_model_problems=lambda: (),
                sync_model_problems=lambda: (),
                find_tag_refresh=lambda _s: None,
                read_roles=lambda _s: {"sync": str(role_py)},
                probe_sync_python=lambda _p: (),
            )
            buf = io.StringIO()
            ld_doctor.run_doctor(
                library=lib, sync_python=other_py, seams=seams, stream=buf
            )
            rec = _parse_record(buf.getvalue())
            items = rec["items"]
            assert isinstance(items, list)
            mismatch = [
                item for item in items if item["name"] == "sync interpreter setting"
            ]
            self.assertEqual(len(mismatch), 1)
            self.assertEqual(mismatch[0]["status"], "warn")
            self.assertEqual(mismatch[0]["action"]["target"], "apply-sync-python")

            # Corrupt roles.json offers reveal on roles.json.
            corrupt_seams = ld_doctor.DoctorSeams(
                environ={"HOME": tmp},
                find_spec=lambda _n: object(),
                which=lambda n: f"/usr/bin/{n}",
                transcribe_model_problems=lambda: (),
                sync_model_problems=lambda: (),
                find_tag_refresh=lambda _s: None,
                read_roles=mock.Mock(side_effect=dk_roles.RolesError("bad json")),
                probe_sync_python=lambda _p: (),
            )
            buf2 = io.StringIO()
            code2 = ld_doctor.run_doctor(library=lib, seams=corrupt_seams, stream=buf2)
            self.assertEqual(code2, 1)
            rec2 = _parse_record(buf2.getvalue())
            items2 = rec2["items"]
            assert isinstance(items2, list)
            sync_row = [item for item in items2 if item["name"] == "sync interpreter"][
                0
            ]
            self.assertEqual(sync_row["action"]["kind"], "reveal")
            self.assertTrue(sync_row["action"]["target"].endswith("roles.json"))

    def test_doctor_fails_invalid_musicbrainz_contact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            lib = home / "Music"
            lib.mkdir()
            cfg = home / ".config" / "lyricsmith" / "config.toml"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(
                '[musicbrainz]\ncontact = "bad (parens) contact"\n',
                encoding="utf-8",
                newline="\n",
            )
            if os.name == "posix":
                os.chmod(cfg, 0o600)
            seams = ld_doctor.DoctorSeams(
                environ={"HOME": tmp},
                find_spec=lambda _n: object(),
                which=lambda n: f"/usr/bin/{n}",
                transcribe_model_problems=lambda: (),
                sync_model_problems=lambda: (),
                find_tag_refresh=lambda _s: None,
                read_roles=lambda _s: {},
                probe_sync_python=lambda _p: (),
            )
            buf = io.StringIO()
            code = ld_doctor.run_doctor(library=lib, seams=seams, stream=buf)
            self.assertEqual(code, 1)
            rec = _parse_record(buf.getvalue())
            items = rec["items"]
            assert isinstance(items, list)
            mb_row = [item for item in items if item["name"] == "MusicBrainz contact"][
                0
            ]
            self.assertEqual(mb_row["status"], "fail")
            self.assertEqual(mb_row["action"]["kind"], "open-secret")
            self.assertEqual(mb_row["action"]["target"], "musicbrainz_contact")


class DanglingDockSettingsTest(unittest.TestCase):
    """Dangling symlink at ``tool-settings.json`` fails via ``O_NOFOLLOW``."""

    def test_dangling_symlink_raises_settings_file_error(self) -> None:
        if os.name != "posix":  # pragma: no cover - symlink test on POSIX
            return
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            state = dk_spool.state_dir("lyricsmith", home)
            dk_spool.make_private_dir(state)
            (state / dk_settings_values.SETTINGS_FILE).symlink_to(
                home / "does-not-exist.json"
            )
            out = io.StringIO()
            with (
                mock.patch.dict(os.environ, {"HOME": tmp}, clear=False),
                mock.patch.object(sys, "stdout", out),
            ):
                code = ld_dispatch.main(["--dispatch", "apply-config-settings"])
            self.assertEqual(code, 1)
            self.assertIn("corrupt", out.getvalue())
