"""Tests for ``ld_tag_refresh``: config reading, discovery, and post-write execution."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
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
        cmd = ld_tag_refresh.find_tag_refresh(
            None,
            python="py",
            which=lambda name: (
                "/usr/local/bin/tag_refresh" if name == "tag_refresh" else None
            ),
            search_root=self.root,
        )
        self.assertEqual(cmd, ["/usr/local/bin/tag_refresh"])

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


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
