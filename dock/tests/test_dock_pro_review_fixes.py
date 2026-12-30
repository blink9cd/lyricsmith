"""Regression tests for Round 1 Pro Review fixes in `dock/`."""

from __future__ import annotations

import argparse
import io
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DOCK_SRC = _PROJECT_ROOT / "dock" / "src"
_READER_DIR = _PROJECT_ROOT / "lyricsmith_project"
for _entry in (str(_DOCK_SRC), str(_READER_DIR)):
    sys.path[:] = [_entry, *(entry for entry in sys.path if entry != _entry)]

import lyricsmith_project  # noqa: E402

lyricsmith_project.add_shared_libraries()
import dock_kit  # noqa: E402, F401 - puts dock_kit/src on sys.path

import ld_argv  # noqa: E402
import ld_child  # noqa: E402
import ld_config_admin  # noqa: E402
import ld_config_toml  # noqa: E402
import ld_dispatch  # noqa: E402
import ld_doctor  # noqa: E402
import ld_sweep_record  # noqa: E402
import ld_tag_refresh  # noqa: E402
from sweep_ledger import Outcome  # noqa: E402


class _FakeProcess:
    """Minimal subprocess stand-in returning a negative POSIX signal exit status."""

    def __init__(self, code: int, *, timeout_first: bool = False) -> None:
        self.pid = 4242
        self._code = code
        self._timeout_first = timeout_first
        self._waits = 0

    def wait(self, timeout: float | None = None) -> int:
        self._waits += 1
        if self._timeout_first and self._waits == 1:
            raise subprocess.TimeoutExpired(["cmd"], timeout or 1.0)
        return self._code

    def send_signal(self, _sig: int) -> None:
        pass

    def kill(self) -> None:
        pass


class DockProReviewFixesTest(unittest.TestCase):
    """Targeted regression tests for dock Round 1 Pro Review findings."""

    def test_required_sync_modules_include_core_deps(self) -> None:
        self.assertIn("mutagen", ld_config_admin.REQUIRED_SYNC_MODULES)
        self.assertIn("requests", ld_config_admin.REQUIRED_SYNC_MODULES)
        self.assertIn("urllib3", ld_config_admin.REQUIRED_SYNC_MODULES)
        self.assertIn("lyricsgenius", ld_config_admin.REQUIRED_SYNC_MODULES)
        self.assertTrue(
            set(ld_doctor.CORE_DEPENDENCIES)
            <= set(ld_config_admin.REQUIRED_SYNC_MODULES)
        )
        self.assertIn("torch", ld_config_admin.REQUIRED_SYNC_MODULES)

    def test_normalize_exit_code_and_graceful_child_signal_status(self) -> None:
        with mock.patch.object(ld_child.sys, "platform", "darwin"):
            self.assertEqual(ld_child._normalize_exit_code(-15), 143)
            self.assertEqual(ld_child._normalize_exit_code(-9), 137)
            self.assertEqual(ld_child._normalize_exit_code(0), 0)
            self.assertEqual(ld_child._normalize_exit_code(2), 2)

            proc = _FakeProcess(-15)
            code = ld_child.run_graceful_child(
                ["cmd"], timeout=5.0, popen=lambda _argv: proc
            )
            self.assertEqual(code, 143)

            timeout_proc = _FakeProcess(-9, timeout_first=True)
            err = io.StringIO()
            code2 = ld_child.run_graceful_child(
                ["cmd"],
                timeout=1.0,
                can_forward=False,
                popen=lambda _argv: timeout_proc,
                kill_tree=lambda _pid: None,
                err_stream=err,
            )
            self.assertEqual(code2, 137)

        with mock.patch.object(ld_child.sys, "platform", "win32"):
            self.assertEqual(ld_child._normalize_exit_code(-1073741510), -1073741510)
            self.assertEqual(ld_child._normalize_exit_code(0), 0)
            self.assertEqual(ld_child._normalize_exit_code(2), 2)

    def test_toml_quoted_headers_and_dotted_keys_handled_safely(self) -> None:
        quoted = '["tag_refresh"]\n"auto" = true\n'
        updated = ld_config_toml.update_toml_section(
            quoted, "tag_refresh", {"auto": False}
        )
        self.assertEqual(tomllib.loads(updated)["tag_refresh"]["auto"], False)

        single_quoted = "['tag_refresh']\n'auto' = true\n"
        removed = ld_config_toml.remove_toml_section(single_quoted, "tag_refresh")
        self.assertEqual(tomllib.loads(removed), {})

        # Invalid header syntax in a line is skipped cleanly by _header_matches.
        self.assertFalse(ld_config_toml._header_matches("bad = [header", "tag_refresh"))

        dotted = "tag_refresh.auto = true\n"
        with self.assertRaises(tomllib.TOMLDecodeError):
            ld_config_toml.update_toml_section(dotted, "tag_refresh", {"auto": False})
        with self.assertRaises(tomllib.TOMLDecodeError):
            ld_config_toml.remove_toml_section(dotted, "tag_refresh")

    def test_clear_auto_tag_refresh_and_kept_action_button(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "lyricsmith" / "config.toml"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(
                "[tag_refresh]\nauto = true\n", encoding="utf-8", newline="\n"
            )
            env = {"XDG_CONFIG_HOME": tmp, "HOME": tmp}
            out = io.StringIO()
            rc = ld_config_toml.run_apply_config_settings(environ=env, stream=out)
            self.assertEqual(rc, 0)
            self.assertIn("clear-auto-tag-refresh", out.getvalue())

            out2 = io.StringIO()
            rc2 = ld_config_toml.run_apply_config_settings(
                clear_auto_tag_refresh=True, environ=env, stream=out2
            )
            self.assertEqual(rc2, 0)
            parsed = tomllib.loads(cfg.read_text(encoding="utf-8"))
            self.assertNotIn("auto", parsed.get("tag_refresh", {}))

    def test_sweep_allows_ignored_fresh_and_only_providers_settings(self) -> None:
        ns = argparse.Namespace(
            dispatch="sweep",
            heard_dir=None,
            by_hand_list=None,
            offline=True,
            fresh=True,
            refetch_untimed=False,
            refetch_implausible=False,
            only_providers="lrclib",
            no_genius=True,
            no_netease=False,
            no_bandcamp=False,
            no_youtube_music=False,
            no_tekstowo=False,
        )
        self.assertIsNone(ld_argv.validate_settings(ns))
        ns.dispatch = "run"
        self.assertIsNotNone(ld_argv.validate_settings(ns))

    def test_split_run_row_handles_all_multiword_outcomes_in_single_space_fallback(
        self,
    ) -> None:
        counts = " ".join(["0"] * 10)
        for member in Outcome:
            if " " not in member.value:
                continue
            line = f"Artist/My Album run1 1 {member.value} {counts}"
            parsed = ld_sweep_record._split_run_row(line)
            self.assertIsNotNone(
                parsed, msg=f"failed to parse outcome {member.value!r}"
            )
            assert parsed is not None
            album_name, exit_str, outcome, tail = parsed
            self.assertEqual(album_name, "Artist/My Album")
            self.assertEqual(exit_str, "1")
            self.assertEqual(outcome, member.value)
            self.assertEqual(len(tail), 10)
        # Unknown outcome in fallback still returns None.
        self.assertIsNone(
            ld_sweep_record._split_run_row(f"Artist/Alb run1 1 bogus outcome {counts}")
        )

    def test_safe_silence_reveal_rejects_link_ancestor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / "real"
            real.mkdir()
            target = real / "silence.txt"
            target.write_text("ok", encoding="utf-8", newline="\n")
            with mock.patch.object(
                ld_sweep_record.atomic_write,
                "is_link_like",
                side_effect=lambda *_args: True,
            ):
                self.assertIsNone(ld_sweep_record._safe_silence_reveal(str(target)))

    def test_exec_argv_uses_child_runner_on_win32(self) -> None:
        with (
            mock.patch.object(ld_dispatch.sys, "platform", "win32"),
            mock.patch.object(ld_dispatch, "_run_child_argv", return_value=7) as m_run,
        ):
            self.assertEqual(ld_dispatch._exec_argv(["python", "-V"]), 7)
            m_run.assert_called_once_with(["python", "-V"])

        with (
            mock.patch.object(ld_dispatch.sys, "platform", "win32"),
            mock.patch.object(
                ld_dispatch, "_run_child_argv", side_effect=OSError("missing")
            ),
        ):
            self.assertEqual(ld_dispatch._exec_argv(["python", "-V"]), 2)

    def test_find_tag_refresh_validates_path_executable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "tag_refresh"
            fake.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
            with mock.patch.object(
                ld_tag_refresh, "_is_safe_script", return_value=False
            ):
                self.assertIsNone(
                    ld_tag_refresh.find_tag_refresh(
                        None, which=lambda _name: str(fake), search_root=Path(tmp)
                    )
                )

    def test_doctor_handles_nul_in_library_path(self) -> None:
        out = io.StringIO()
        rc = ld_doctor.run_doctor(
            library=Path("bad\x00path"),
            seams=ld_doctor.DoctorSeams(
                environ={},
                find_spec=lambda _m: object(),
                which=lambda _b: "/usr/bin/tool",
                transcribe_model_problems=lambda: (),
                sync_model_problems=lambda: (),
                find_tag_refresh=lambda _p: None,
                read_roles=lambda _s: {},
                probe_sync_python=lambda _p: (),
                large_model_problems=lambda: (),
            ),
            stream=out,
        )
        self.assertEqual(rc, 1)
        self.assertIn("folder not found", out.getvalue())

    def test_dispatch_clear_auto_tag_refresh_flag(self) -> None:
        with mock.patch.object(
            ld_dispatch.ld_config_admin, "run_apply_config_settings", return_value=0
        ) as m_apply:
            rc = ld_dispatch.main(
                ["--dispatch", "apply-config-settings", "--clear-auto-tag-refresh"]
            )
        self.assertEqual(rc, 0)
        m_apply.assert_called_once()
        self.assertTrue(m_apply.call_args.kwargs["clear_auto_tag_refresh"])

    def test_action_budgets_and_win32_exec_argv_pass_per_action_budget(self) -> None:
        expected = {
            "sync": ld_child.ChildBudget(
                7180.0, ld_child.STOP_GRACE_S, ld_child.KILL_WAIT_S
            ),
            "undo": ld_child.ChildBudget(
                580.0, ld_child.STOP_GRACE_S, ld_child.KILL_WAIT_S
            ),
            "prune": ld_child.ChildBudget(
                580.0, ld_child.SHORT_STOP_GRACE_S, ld_child.SHORT_KILL_WAIT_S
            ),
            "check": ld_child.ChildBudget(
                580.0, ld_child.SHORT_STOP_GRACE_S, ld_child.SHORT_KILL_WAIT_S
            ),
            "compare": ld_child.ChildBudget(
                1780.0, ld_child.STOP_GRACE_S, ld_child.KILL_WAIT_S
            ),
        }
        for mode, budget in expected.items():
            with self.subTest(mode=mode):
                self.assertEqual(ld_child.budget_for_action(mode), budget)
                with (
                    mock.patch.object(ld_dispatch.sys, "platform", "win32"),
                    mock.patch.object(
                        ld_dispatch, "_run_child_argv", return_value=0
                    ) as m_run,
                ):
                    rc = ld_dispatch.main(
                        ["--dispatch", mode, "--item", "/music/Artist/Album"]
                    )
                self.assertEqual(rc, 0)
                m_run.assert_called_once()
                self.assertEqual(
                    m_run.call_args.kwargs,
                    {
                        "timeout": budget.timeout,
                        "stop_grace_s": budget.stop_grace_s,
                        "kill_wait_s": budget.kill_wait_s,
                    },
                )

    def test_run_graceful_child_handles_popen_oserror_cleanly(self) -> None:
        def raising_popen(_argv: list[str]) -> _FakeProcess:
            raise FileNotFoundError("no such binary")

        err = io.StringIO()
        code = ld_child.run_graceful_child(
            ["missing-bin", "--flag"],
            timeout=5.0,
            popen=raising_popen,
            err_stream=err,
        )
        self.assertEqual(code, 2)
        self.assertIn("missing-bin", err.getvalue())
        self.assertIn("FileNotFoundError", err.getvalue())

    def test_nul_bytes_rejected_in_tag_refresh_and_whisper_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "lyricsmith" / "config.toml"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(
                '[tag_refresh]\nauto = true\nscript = "/usr/bin/bad\\u0000script"\n',
                encoding="utf-8",
                newline="\n",
            )
            parsed = ld_tag_refresh.read_tag_refresh_config(
                {"XDG_CONFIG_HOME": tmp, "HOME": tmp}
            )
            self.assertTrue(parsed.auto)
            self.assertIsNone(parsed.script)

        self.assertFalse(ld_tag_refresh._is_safe_script(Path("/tmp/bad\x00.py")))
        self.assertFalse(ld_tag_refresh._is_safe_parent_dir(Path("/tmp/bad\x00"), 0))
        self.assertFalse(ld_doctor._is_executable_file(Path("/tmp/whisper\x00cli")))

        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "lib"
            lib.mkdir()
            out = io.StringIO()
            rc = ld_doctor.run_doctor(
                library=lib,
                whisper_cli=Path("/tmp/whisper\x00cli"),
                seams=ld_doctor.DoctorSeams(
                    environ={"HOME": tmp},
                    find_spec=lambda _m: object(),
                    which=lambda _b: "/usr/bin/tool",
                    transcribe_model_problems=lambda: (),
                    sync_model_problems=lambda: (),
                    find_tag_refresh=lambda _p: None,
                    read_roles=lambda _s: {},
                    probe_sync_python=lambda _p: (),
                    large_model_problems=lambda: (),
                ),
                stream=out,
            )
            self.assertEqual(rc, 1)
            self.assertIn("whisper-cli", out.getvalue())

    def test_safe_silence_reveal_allows_os_root_symlinks_and_anchors_state_root(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            silence_dir = state / "lyricsmith" / "silence"
            silence_dir.mkdir(parents=True)
            good = silence_dir / "silent-1.tsv"
            good.write_text("ok", encoding="utf-8", newline="\n")

            with mock.patch.dict(
                ld_sweep_record.os.environ, {"XDG_STATE_HOME": str(state)}, clear=False
            ):
                # Even if an ancestor above state_root would look like a link,
                # the anchored walk stops at state_root and allows the valid reveal.
                real_lstat = Path.lstat

                def fake_lstat(path: Path) -> object:
                    if path == Path(tmp):
                        raise AssertionError("walk escaped above state_root")
                    return real_lstat(path)

                with (
                    mock.patch.object(Path, "lstat", fake_lstat),
                    mock.patch.object(
                        ld_sweep_record.ld_record,
                        "reveal",
                        return_value={
                            "kind": "reveal",
                            "label": "Reveal",
                            "target": str(good),
                        },
                    ),
                ):
                    self.assertIsNotNone(
                        ld_sweep_record._safe_silence_reveal(str(good))
                    )

                # A link inside state_root is still refused.
                with mock.patch.object(
                    ld_sweep_record.atomic_write,
                    "is_link_like",
                    side_effect=lambda *_args: True,
                ):
                    self.assertIsNone(ld_sweep_record._safe_silence_reveal(str(good)))

                # /tmp, /var, and /etc OS root symlinks are skipped outside state_root
                # without probing the host filesystem (e.g. sandboxed macOS where
                # /var/tmp raises EPERM).
                probed: list[str] = []
                non_link_stat = silence_dir.stat()

                def fake_os_root_lstat(path: Path) -> object:
                    posix = path.as_posix()
                    if posix in ld_sweep_record._OS_ROOT_SYMLINKS:
                        raise AssertionError(
                            f"OS root symlink should be skipped: {path}"
                        )
                    probed.append(posix)
                    return non_link_stat

                with mock.patch.object(Path, "lstat", fake_os_root_lstat):
                    for target, expected_probed in (
                        ("/tmp/silence.tsv", ["/tmp/silence.tsv"]),
                        ("/var/tmp/silence.tsv", ["/var/tmp/silence.tsv", "/var/tmp"]),
                        ("/etc/silence.tsv", ["/etc/silence.tsv"]),
                    ):
                        probed.clear()
                        with self.subTest(target=target):
                            self.assertIsNotNone(
                                ld_sweep_record._safe_silence_reveal(target)
                            )
                            self.assertEqual(probed, expected_probed)

    def test_doctor_handles_oserror_on_sync_role_and_library_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "Music"
            lib.mkdir()
            seams = ld_doctor.DoctorSeams(
                environ={"HOME": tmp},
                find_spec=lambda _m: object(),
                which=lambda _b: "/usr/bin/tool",
                transcribe_model_problems=lambda: (),
                sync_model_problems=lambda: (),
                find_tag_refresh=lambda _p: None,
                read_roles=lambda _s: {"sync": "/restricted/venv/bin/python"},
                probe_sync_python=lambda _p: (),
                large_model_problems=lambda: (),
            )

            out = io.StringIO()
            with mock.patch.object(
                Path, "is_file", side_effect=PermissionError("denied")
            ):
                rc = ld_doctor.run_doctor(library=lib, seams=seams, stream=out)
            self.assertEqual(rc, 0)
            self.assertIn("sync role points to missing file", out.getvalue())

            out_dir = io.StringIO()
            seams_no_roles = ld_doctor.DoctorSeams(
                environ={"HOME": tmp},
                find_spec=lambda _m: object(),
                which=lambda _b: "/usr/bin/tool",
                transcribe_model_problems=lambda: (),
                sync_model_problems=lambda: (),
                find_tag_refresh=lambda _p: None,
                read_roles=lambda _s: {},
                probe_sync_python=lambda _p: (),
                large_model_problems=lambda: (),
            )
            with mock.patch.object(
                Path, "is_dir", side_effect=PermissionError("denied")
            ):
                rc_dir = ld_doctor.run_doctor(
                    library=lib, seams=seams_no_roles, stream=out_dir
                )
            self.assertEqual(rc_dir, 1)
            self.assertIn("folder not found", out_dir.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct runner
    unittest.main()
