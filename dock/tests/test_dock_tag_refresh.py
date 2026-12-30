"""Tests for ``ld_tag_refresh``: config reading, discovery, and post-write execution."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
_READER_DIR = str(_DOCK_DIR.parent / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(e for e in sys.path if e != _READER_DIR)]
import lyricsmith_project  # noqa: E402 - project manifest bootstrap

lyricsmith_project.add_shared_libraries()

if str(_DOCK_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "src"))

import ld_tag_refresh  # noqa: E402 - sibling src/ inserted above


class ReadConfigTest(unittest.TestCase):
    """Reading ``[tag_refresh]`` from ``config.toml``."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)

    def test_missing_config_returns_disabled(self) -> None:
        cfg = ld_tag_refresh.read_tag_refresh_config({"HOME": str(self.home)})
        self.assertFalse(cfg.auto)
        self.assertIsNone(cfg.script)

    def test_reads_auto_and_script_from_default_config(self) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        script = self.home / "bin" / "tag_refresh.py"
        config.write_text(
            f'[tag_refresh]\nauto = true\nscript = "{script.as_posix()}"\n',
            encoding="utf-8",
            newline="\n",
        )
        cfg = ld_tag_refresh.read_tag_refresh_config({"HOME": str(self.home)})
        self.assertTrue(cfg.auto)
        self.assertEqual(cfg.script, script)

    def test_honors_absolute_xdg_config_home(self) -> None:
        xdg = self.home / "xdg"
        config = xdg / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(
            "[tag_refresh]\nauto = true\n", encoding="utf-8", newline="\n"
        )
        cfg = ld_tag_refresh.read_tag_refresh_config(
            {"HOME": str(self.home), "XDG_CONFIG_HOME": str(xdg)}
        )
        self.assertTrue(cfg.auto)
        self.assertIsNone(cfg.script)

    def test_malformed_or_non_mapping_config_returns_disabled(self) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text("not = [valid toml", encoding="utf-8", newline="\n")
        self.assertFalse(
            ld_tag_refresh.read_tag_refresh_config({"HOME": str(self.home)}).auto
        )
        config.write_text(
            'tag_refresh = "not-a-table"\n', encoding="utf-8", newline="\n"
        )
        self.assertFalse(
            ld_tag_refresh.read_tag_refresh_config({"HOME": str(self.home)}).auto
        )
        config.write_text(
            '[tag_refresh]\nauto = "yes"\nscript = "  "\n',
            encoding="utf-8",
            newline="\n",
        )
        cfg = ld_tag_refresh.read_tag_refresh_config({"HOME": str(self.home)})
        self.assertFalse(cfg.auto)
        self.assertIsNone(cfg.script)

    def test_refuses_symlink_oversized_and_group_writable_config_script(self) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        script = self.home / "bin" / "tag_refresh.py"
        if os.name == "posix":
            target = self.home / "real.toml"
            target.write_text(
                "[tag_refresh]\nauto = true\n", encoding="utf-8", newline="\n"
            )
            config.symlink_to(target)
            self.assertFalse(
                ld_tag_refresh.read_tag_refresh_config({"HOME": str(self.home)}).auto
            )
            config.unlink()
            config.write_text(
                f'[tag_refresh]\nauto = true\nscript = "{script.as_posix()}"\n',
                encoding="utf-8",
                newline="\n",
            )
            config.chmod(0o620)
            cfg = ld_tag_refresh.read_tag_refresh_config({"HOME": str(self.home)})
            self.assertTrue(cfg.auto)
            self.assertIsNone(cfg.script)
            config.chmod(0o600)
        # Non-regular (directory) and oversized configs fail closed to defaults.
        config.unlink(missing_ok=True)
        config.mkdir()
        self.assertFalse(
            ld_tag_refresh.read_tag_refresh_config({"HOME": str(self.home)}).auto
        )
        config.rmdir()
        config.write_bytes(b"a" * (ld_tag_refresh.MAX_CONFIG_BYTES + 1))
        self.assertFalse(
            ld_tag_refresh.read_tag_refresh_config({"HOME": str(self.home)}).auto
        )

    def test_should_auto_refresh_combines_flag_and_config(self) -> None:
        off = ld_tag_refresh.TagRefreshConfig(auto=False, script=None)
        on = ld_tag_refresh.TagRefreshConfig(auto=True, script=None)
        self.assertFalse(ld_tag_refresh.should_auto_refresh(False, off))
        self.assertTrue(ld_tag_refresh.should_auto_refresh(True, off))
        self.assertTrue(ld_tag_refresh.should_auto_refresh(False, on))
        self.assertTrue(ld_tag_refresh.should_auto_refresh(True, on))


class FindTagRefreshTest(unittest.TestCase):
    """Runtime discovery of ``tag_refresh`` without hardcoded machine paths."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_prefers_configured_py_script(self) -> None:
        script = self.root / "tag_refresh.py"
        script.write_text("# stub\n", encoding="utf-8", newline="\n")
        cmd = ld_tag_refresh.find_tag_refresh(
            script, python="py", which=lambda _: None, search_root=self.root
        )
        self.assertEqual(cmd, ["py", str(script)])

    def test_prefers_configured_executable(self) -> None:
        exe = self.root / "tag_refresh"
        exe.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
        cmd = ld_tag_refresh.find_tag_refresh(
            exe, python="py", which=lambda _: None, search_root=self.root
        )
        self.assertEqual(cmd, [str(exe)])

    def test_falls_back_to_path_binary(self) -> None:
        exe = self.root / "tag_refresh"
        exe.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
        if os.name == "posix":
            exe.chmod(0o700)
        cmd = ld_tag_refresh.find_tag_refresh(
            None,
            python="py",
            which=lambda name: str(exe) if name == "tag_refresh" else None,
            search_root=self.root,
        )
        self.assertEqual(cmd, [str(exe)])

    def test_discovers_direct_sibling_and_ignores_ancestors_or_unsafe_scripts(
        self,
    ) -> None:
        direct = self.root / "direct" / "tag_refresh" / "tag_refresh.py"
        direct.parent.mkdir(parents=True)
        direct.write_text("# stub\n", encoding="utf-8", newline="\n")
        if os.name == "posix":
            direct.chmod(0o700)
        self.assertEqual(
            ld_tag_refresh.find_tag_refresh(
                None,
                python="py",
                which=lambda _: None,
                search_root=self.root / "direct",
            ),
            ["py", str(direct)],
        )
        # Does not walk up to ancestor directories to execute arbitrary scripts.
        nested = self.root / "direct" / "nested" / "src"
        nested.mkdir(parents=True)
        self.assertIsNone(
            ld_tag_refresh.find_tag_refresh(
                None, python="py", which=lambda _: None, search_root=nested
            )
        )
        # Refuses non-regular or group/world-writable scripts.
        self.assertIsNone(
            ld_tag_refresh.find_tag_refresh(
                direct.parent, python="py", which=lambda _: None, search_root=nested
            )
        )
        if os.name == "posix":
            direct.chmod(0o722)
            self.assertIsNone(
                ld_tag_refresh.find_tag_refresh(
                    direct, python="py", which=lambda _: None, search_root=nested
                )
            )
            with mock.patch.object(ld_tag_refresh.os, "name", "posix"):
                self.assertFalse(ld_tag_refresh._is_safe_script(direct))

    def test_returns_none_when_absent(self) -> None:
        empty = self.root / "alone" / "projects" / "empty_proj"
        empty.mkdir(parents=True)
        cmd = ld_tag_refresh.find_tag_refresh(
            self.root / "missing.py",
            python="py",
            which=lambda _: None,
            search_root=empty,
        )
        self.assertIsNone(cmd)

    def test_default_search_root_targets_project_root_two_levels_up(self) -> None:
        expected_root = Path(ld_tag_refresh.__file__).resolve().parents[2]
        self.assertEqual(ld_tag_refresh.DEFAULT_SEARCH_ROOT, expected_root)
        self.assertTrue((expected_root / "lyricsmith.py").is_file())
        sibling = self.root / "tag_refresh" / "tag_refresh.py"
        sibling.parent.mkdir(parents=True)
        sibling.write_text("# stub\n", encoding="utf-8", newline="\n")
        with mock.patch.object(ld_tag_refresh, "DEFAULT_SEARCH_ROOT", self.root):
            cmd = ld_tag_refresh.find_tag_refresh(
                None, python="py", which=lambda _: None
            )
        self.assertEqual(cmd, ["py", str(sibling)])

    def test_posix_uid_and_mode_checks_refuse_foreign_and_writable_scripts(
        self,
    ) -> None:
        script = self.root / "tag_refresh.py"
        script.write_text("# stub\n", encoding="utf-8", newline="\n")

        class _FakeStat:
            def __init__(self, mode: int, uid: int) -> None:
                self.st_mode = mode
                self.st_uid = uid

        with (
            mock.patch.object(ld_tag_refresh.os, "name", "posix"),
            mock.patch.object(ld_tag_refresh, "_current_uid", return_value=1000),
        ):
            with mock.patch.object(
                Path, "lstat", return_value=_FakeStat(0o100700, 2000)
            ):
                self.assertFalse(ld_tag_refresh._is_safe_script(script))
            with mock.patch.object(
                Path, "lstat", return_value=_FakeStat(0o100720, 1000)
            ):
                self.assertFalse(ld_tag_refresh._is_safe_script(script))
            with mock.patch.object(
                Path,
                "lstat",
                autospec=True,
                side_effect=lambda p: (
                    _FakeStat(0o100700, 1000)
                    if p == script
                    else _FakeStat(0o040755, 1000)
                ),
            ):
                self.assertTrue(ld_tag_refresh._is_safe_script(script))
        # Non-POSIX hosts skip UID and POSIX mode checks.
        with (
            mock.patch.object(ld_tag_refresh.os, "name", "nt"),
            mock.patch.object(Path, "lstat", return_value=_FakeStat(0o100777, 2000)),
        ):
            self.assertTrue(ld_tag_refresh._is_safe_script(script))
        # Exercise the platform-specific uid helper on the active host.
        self.assertIsInstance(ld_tag_refresh._current_uid(), int)


class RunTagRefreshTest(unittest.TestCase):
    """Running ``tag_refresh`` on a non-empty changed-list file."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_missing_or_empty_changed_list_skips_runner(self) -> None:
        called: list[list[str]] = []
        notices: list[str] = []

        def record(argv: list[str]) -> int:
            called.append(argv)
            return 0

        missing = self.root / "missing.txt"
        self.assertEqual(
            ld_tag_refresh.run_tag_refresh(
                missing,
                command_prefix=["tag_refresh"],
                runner=record,
                notice=notices.append,
            ),
            0,
        )
        empty = self.root / "empty.txt"
        empty.write_text("\n  \n", encoding="utf-8", newline="\n")
        self.assertEqual(
            ld_tag_refresh.run_tag_refresh(
                empty,
                command_prefix=["tag_refresh"],
                runner=record,
                notice=notices.append,
            ),
            0,
        )
        self.assertEqual(called, [])
        self.assertEqual(notices, [])

    def test_missing_command_prints_notice_and_returns_zero(self) -> None:
        changed = self.root / "changed.txt"
        changed.write_text(
            "/Music/Artist/Album/01.mp3\n", encoding="utf-8", newline="\n"
        )
        notices: list[str] = []
        code = ld_tag_refresh.run_tag_refresh(
            changed,
            command_prefix=None,
            runner=lambda _: 99,
            notice=notices.append,
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(notices), 1)
        self.assertIn("not found", notices[0])

    def test_invokes_runner_with_tracks_from_and_propagates_code(self) -> None:
        changed = self.root / "changed.txt"
        changed.write_text(
            "/Music/Artist/Album/01.mp3\n", encoding="utf-8", newline="\n"
        )
        seen: list[list[str]] = []
        notices: list[str] = []

        def record(argv: list[str]) -> int:
            seen.append(argv)
            return 0

        code = ld_tag_refresh.run_tag_refresh(
            changed,
            command_prefix=["py", "tag_refresh.py"],
            runner=record,
            notice=notices.append,
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            seen, [["py", "tag_refresh.py", "--tracks-from", str(changed)]]
        )
        self.assertEqual(notices, [])

        fail_notices: list[str] = []
        fail_code = ld_tag_refresh.run_tag_refresh(
            changed,
            command_prefix=["tag_refresh"],
            runner=lambda _: 1,
            notice=fail_notices.append,
        )
        self.assertEqual(fail_code, 1)
        self.assertTrue(any("exit 1" in msg for msg in fail_notices))

    def test_refresh_if_enabled_reads_config_and_invokes_runner(self) -> None:
        script = self.root / "bin" / "tag_refresh.py"
        script.parent.mkdir(parents=True)
        script.write_text("# stub\n", encoding="utf-8", newline="\n")
        config = self.root / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(
            f'[tag_refresh]\nauto = true\nscript = "{script.as_posix()}"\n',
            encoding="utf-8",
            newline="\n",
        )
        changed = self.root / "changed.txt"
        changed.write_text(
            "/Music/Artist/Album/01.mp3\n", encoding="utf-8", newline="\n"
        )
        seen: list[list[str]] = []

        def record(argv: list[str]) -> int:
            seen.append(argv)
            return 0

        code = ld_tag_refresh.refresh_if_enabled(
            changed,
            environ={"HOME": str(self.root)},
            python="py",
            runner=record,
            notice=lambda _: None,
        )
        self.assertEqual(code, 0)
        self.assertEqual(seen, [["py", str(script), "--tracks-from", str(changed)]])

    def test_read_regular_config_rejects_foreign_uid_on_posix(self) -> None:
        config = self.root / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(
            "[tag_refresh]\nauto = true\n", encoding="utf-8", newline="\n"
        )
        st = config.stat()
        foreign_stat = os.stat_result((*st[:4], 9999, *st[5:10]))
        with (
            mock.patch.object(os, "name", "posix"),
            mock.patch.object(ld_tag_refresh, "_current_uid", return_value=1000),
            mock.patch.object(
                ld_tag_refresh, "default_config_path", return_value=config
            ),
            mock.patch.object(os, "fstat", return_value=foreign_stat),
        ):
            with self.assertRaisesRegex(OSError, "not owned by the current user"):
                ld_tag_refresh.read_regular_config(config)
            cfg = ld_tag_refresh.read_tag_refresh_config({"HOME": str(self.root)})
        self.assertEqual(cfg, ld_tag_refresh.TagRefreshConfig())

    def test_is_safe_script_rejects_foreign_or_writable_parent_dir_on_posix(
        self,
    ) -> None:
        script = self.root / "bin" / "tag_refresh.py"
        script.parent.mkdir(parents=True)
        script.write_text("# stub\n", encoding="utf-8", newline="\n")
        good_file = os.stat_result((stat.S_IFREG | 0o700, 0, 0, 0, 1000, 0, 7, 0, 0, 0))
        for label, bad_parent in (
            (
                "foreign",
                os.stat_result((stat.S_IFDIR | 0o755, 0, 0, 0, 9999, 0, 0, 0, 0, 0)),
            ),
            (
                "writable",
                os.stat_result((stat.S_IFDIR | 0o777, 0, 0, 0, 1000, 0, 0, 0, 0, 0)),
            ),
            (
                "symlink",
                os.stat_result((stat.S_IFLNK | 0o777, 0, 0, 0, 1000, 0, 0, 0, 0, 0)),
            ),
        ):
            with self.subTest(case=label):
                with (
                    mock.patch.object(os, "name", "posix"),
                    mock.patch.object(
                        ld_tag_refresh, "_current_uid", return_value=1000
                    ),
                    mock.patch.object(
                        Path,
                        "lstat",
                        autospec=True,
                        side_effect=lambda p, gf=good_file, bp=bad_parent: (
                            gf if p == script else bp
                        ),
                    ),
                ):
                    self.assertFalse(ld_tag_refresh._is_safe_script(script))

    def test_run_subprocess_strips_genius_access_token(self) -> None:
        import bounded_run
        import subprocess

        seen_env: list[dict[str, str] | None] = []

        def fake_run(
            argv: list[str], *, timeout: float, env: dict[str, str] | None = None
        ) -> subprocess.CompletedProcess[str]:
            seen_env.append(env)
            return subprocess.CompletedProcess(argv, 0, "", "")

        with (
            mock.patch.dict(
                os.environ,
                {"GENIUS_ACCESS_TOKEN": "not-a-real-key", "LYRICSMITH_KEEP": "1"},
            ),
            mock.patch.object(bounded_run, "run_bounded", side_effect=fake_run),
        ):
            code = ld_tag_refresh._run_subprocess(["tag_refresh"])
        self.assertEqual(code, 0)
        self.assertEqual(len(seen_env), 1)
        self.assertIsNotNone(seen_env[0])
        assert seen_env[0] is not None
        self.assertNotIn("GENIUS_ACCESS_TOKEN", seen_env[0])
        self.assertEqual(seen_env[0].get("LYRICSMITH_KEEP"), "1")

    def test_is_safe_parent_dir_handles_oserror_and_root_owned_dir(self) -> None:
        parent = self.root / "parent"
        parent.mkdir()
        root_dir = os.stat_result((stat.S_IFDIR | 0o755, 0, 0, 0, 0, 0, 0, 0, 0, 0))
        with mock.patch.object(Path, "lstat", return_value=root_dir):
            self.assertTrue(ld_tag_refresh._is_safe_parent_dir(parent, 1000))
        with mock.patch.object(Path, "lstat", side_effect=OSError("denied")):
            self.assertFalse(ld_tag_refresh._is_safe_parent_dir(parent, 1000))


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
