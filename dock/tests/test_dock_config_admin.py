"""Tests for ``ld_config_admin``: in-app config, roles.json, and history maintenance."""

from __future__ import annotations

import io
import json
import os
import stat
import sys
import tempfile
import tomllib
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

_DOCK_DIR = Path(__file__).resolve().parents[1]
_READER_DIR = str(_DOCK_DIR.parent / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(e for e in sys.path if e != _READER_DIR)]
import lyricsmith_project  # noqa: E402 - project manifest bootstrap

lyricsmith_project.add_shared_libraries()

if str(_DOCK_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "src"))

import dock_kit  # noqa: E402, F401 - puts dock_kit/src on sys.path
import dk_global_record  # noqa: E402 - dock_kit shared library
import dk_roles  # noqa: E402 - dock_kit shared library
import dk_spool  # noqa: E402 - dock_kit shared library
import ld_config_admin  # noqa: E402 - sibling module under test


def _record(output: str) -> dict[str, object]:
    """Parse the final ``dock-record:`` line from *output*."""
    lines = [
        line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
        for line in output.splitlines()
        if line.startswith(dk_global_record.GLOBAL_RECORD_PREFIX)
    ]
    assert lines, f"no dock-record line in:\n{output}"
    parsed = dk_global_record.parse_global_record(lines[-1])
    assert parsed is not None, f"invalid dock-record:\n{lines[-1]}"
    return parsed


class UpdateTomlSectionTest(unittest.TestCase):
    """Pure TOML table updates preserve comments, sibling sections, and parse validity."""

    def test_creates_new_section_and_preserves_existing_sections(self) -> None:
        original = '# header\n[genius]\naccess_token = "tok"\n'
        updated = ld_config_admin.update_toml_section(
            original, "no_lyrics", {"genres": ["Podcast", "Spoken Word"]}
        )
        self.assertIn("# header", updated)
        parsed = tomllib.loads(updated)
        self.assertEqual(parsed["genius"]["access_token"], "tok")
        self.assertEqual(parsed["no_lyrics"]["genres"], ["Podcast", "Spoken Word"])

    def test_replaces_existing_keys_and_adds_missing_keys_in_section(self) -> None:
        original = (
            "[tag_refresh]\n"
            "auto = false\n"
            'keep_me = "yes"\n'
            "\n"
            "[musicbrainz]\n"
            'contact = "a@example.com"\n'
        )
        updated = ld_config_admin.update_toml_section(
            original, "tag_refresh", {"auto": True, "script": "/bin/tag_refresh"}
        )
        parsed = tomllib.loads(updated)
        self.assertEqual(parsed["tag_refresh"]["auto"], True)
        self.assertEqual(parsed["tag_refresh"]["keep_me"], "yes")
        self.assertEqual(parsed["tag_refresh"]["script"], "/bin/tag_refresh")
        self.assertEqual(parsed["musicbrainz"]["contact"], "a@example.com")

    def test_removes_key_when_value_is_none(self) -> None:
        original = '[tag_refresh]\nauto = true\nscript = "/old/path"\n'
        updated = ld_config_admin.update_toml_section(
            original, "tag_refresh", {"script": None}
        )
        parsed = tomllib.loads(updated)
        self.assertEqual(parsed["tag_refresh"], {"auto": True})

    def test_escapes_backslashes_and_quotes_in_strings(self) -> None:
        updated = ld_config_admin.update_toml_section(
            "", "tag_refresh", {"script": 'C:\\dir\\a"b.py'}
        )
        parsed = tomllib.loads(updated)
        self.assertEqual(parsed["tag_refresh"]["script"], 'C:\\dir\\a"b.py')


class ConfigAdminActionsTest(unittest.TestCase):
    """In-app config permissions, repair, config settings, sync python, and history trim."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name).resolve()
        self.env = {"HOME": str(self.home)}
        self.fixed_now = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)

    def test_fix_config_permissions_missing_and_present(self) -> None:
        buf = io.StringIO()
        code = ld_config_admin.run_fix_config_permissions(environ=self.env, stream=buf)
        self.assertEqual(code, 0)
        self.assertIn("config-mode: 0 fixed · 0 failed", buf.getvalue())
        self.assertTrue(_record(buf.getvalue())["items"])

        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(
            '[genius]\naccess_token = "t"\n', encoding="utf-8", newline="\n"
        )
        if os.name == "posix":
            config.chmod(0o644)
        buf = io.StringIO()
        code = ld_config_admin.run_fix_config_permissions(environ=self.env, stream=buf)
        self.assertEqual(code, 0)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)
        self.assertIn("config-mode: 1 fixed · 0 failed", buf.getvalue())

    def test_fix_config_permissions_refuses_symlink_or_non_regular(self) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.mkdir()
        buf = io.StringIO()
        code = ld_config_admin.run_fix_config_permissions(environ=self.env, stream=buf)
        self.assertEqual(code, 1)
        self.assertIn("config-mode: 0 fixed · 1 failed", buf.getvalue())
        rec = _record(buf.getvalue())
        items = rec["items"]
        assert isinstance(items, list)
        self.assertEqual(items[0]["status"], "fail")

    def test_fchmod_private_covers_missing_open_error_and_fstat_error(self) -> None:
        missing = self.home / "no-such-file.toml"
        self.assertEqual(ld_config_admin._fchmod_private(missing), (False, "not found"))

        target = self.home / "config.toml"
        target.write_text("", encoding="utf-8", newline="\n")
        with mock.patch.object(os, "open", side_effect=OSError("denied")):
            self.assertEqual(
                ld_config_admin._fchmod_private(target),
                (False, "cannot open (OSError)"),
            )
        with mock.patch.object(os, "fstat", side_effect=OSError("bad fd")):
            self.assertEqual(
                ld_config_admin._fchmod_private(target),
                (False, "cannot update mode (OSError)"),
            )
        with mock.patch.object(
            os, "fstat", return_value=mock.Mock(st_mode=stat.S_IFDIR)
        ):
            self.assertEqual(
                ld_config_admin._fchmod_private(target),
                (False, "not a regular file"),
            )

    def test_apply_config_settings_empty_and_partial_updates(self) -> None:
        self.assertEqual(
            ld_config_admin.update_toml_section("", "no_lyrics", {"genres": None}), ""
        )
        buf = io.StringIO()
        self.assertEqual(
            ld_config_admin.run_apply_config_settings(environ=self.env, stream=buf), 0
        )
        self.assertIn("config-settings: 0 updated · 0 failed", buf.getvalue())

        buf = io.StringIO()
        self.assertEqual(
            ld_config_admin.run_apply_config_settings(
                auto_tag_refresh=False, environ=self.env, stream=buf
            ),
            0,
        )
        self.assertIn("config-settings: 1 updated · 0 failed", buf.getvalue())

        buf = io.StringIO()
        self.assertEqual(
            ld_config_admin.run_apply_config_settings(
                tag_refresh_script="  ", environ=self.env, stream=buf
            ),
            0,
        )
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        parsed = tomllib.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(parsed["tag_refresh"], {"auto": False})

    def test_repair_config_moves_corrupt_file_aside_and_creates_empty_file(
        self,
    ) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text("broken = [toml", encoding="utf-8", newline="\n")
        buf = io.StringIO()
        code = ld_config_admin.run_repair_config(
            environ=self.env, now=lambda: self.fixed_now, stream=buf
        )
        self.assertEqual(code, 0)
        self.assertEqual(config.read_text(encoding="utf-8"), "")
        backups = list(config.parent.glob("config.toml.corrupt-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "broken = [toml")
        self.assertIn("config-repair: 1 repaired · 0 failed", buf.getvalue())
        rec = _record(buf.getvalue())
        items = rec["items"]
        assert isinstance(items, list)
        action_targets = {
            item["action"]["target"] for item in items if "action" in item
        }
        self.assertIn("genius_access_token", action_targets)
        self.assertIn("musicbrainz_contact", action_targets)

    def test_repair_config_creates_new_file_when_missing(self) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        buf = io.StringIO()
        code = ld_config_admin.run_repair_config(
            environ=self.env, now=lambda: self.fixed_now, stream=buf
        )
        self.assertEqual(code, 0)
        self.assertTrue(config.is_file())
        self.assertIn("config-repair: 1 repaired · 0 failed", buf.getvalue())

    def test_repair_config_handles_oserror_cleanly(self) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text("bad", encoding="utf-8", newline="\n")
        buf = io.StringIO()
        with mock.patch.object(os, "replace", side_effect=OSError("denied")):
            code = ld_config_admin.run_repair_config(
                environ=self.env, now=lambda: self.fixed_now, stream=buf
            )
        self.assertEqual(code, 1)
        self.assertIn("config-repair: 0 repaired · 1 failed", buf.getvalue())

    def test_apply_config_settings_writes_no_lyrics_and_tag_refresh(self) -> None:
        buf = io.StringIO()
        code = ld_config_admin.run_apply_config_settings(
            no_lyrics_genres="Podcast, Spoken Word",
            auto_tag_refresh=True,
            tag_refresh_script="/usr/local/bin/tag_refresh",
            environ=self.env,
            stream=buf,
        )
        self.assertEqual(code, 0)
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        parsed = tomllib.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(parsed["no_lyrics"]["genres"], ["Podcast", "Spoken Word"])
        self.assertEqual(
            parsed["tag_refresh"],
            {"auto": True, "script": "/usr/local/bin/tag_refresh"},
        )
        self.assertIn("config-settings: 2 updated · 0 failed", buf.getvalue())

    def test_apply_config_settings_reports_corrupt_file_failure(self) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text("broken = [toml", encoding="utf-8", newline="\n")
        buf = io.StringIO()
        code = ld_config_admin.run_apply_config_settings(
            no_lyrics_genres="Podcast",
            environ=self.env,
            stream=buf,
        )
        self.assertEqual(code, 1)
        self.assertIn("config-settings: 0 updated · 1 failed", buf.getvalue())

    def test_apply_sync_python_validates_and_writes_roles_json(self) -> None:
        fake_py = self.home / "venv-sync" / "bin" / "python"
        fake_py.parent.mkdir(parents=True)
        fake_py.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
        if os.name == "posix":
            fake_py.chmod(0o755)
        buf = io.StringIO()
        with mock.patch.object(dk_roles, "_is_absolute_path", return_value=True):
            code = ld_config_admin.run_apply_sync_python(
                sync_python=fake_py,
                environ=self.env,
                probe=lambda _p: (),
                stream=buf,
            )
        self.assertEqual(code, 0)
        state = dk_spool.state_dir("lyricsmith", self.home)
        roles = json.loads((state / dk_roles.ROLES_FILE).read_text(encoding="utf-8"))
        self.assertEqual(roles["sync"], str(fake_py))
        self.assertIn("sync-python: ok", buf.getvalue())

    def test_apply_sync_python_refuses_missing_path_and_missing_modules(self) -> None:
        buf = io.StringIO()
        code = ld_config_admin.run_apply_sync_python(
            sync_python=None, environ=self.env, probe=lambda _p: (), stream=buf
        )
        self.assertEqual(code, 1)
        self.assertIn("sync-python: failed", buf.getvalue())

        fake_py = self.home / "python-sync"
        fake_py.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
        if os.name == "posix":
            fake_py.chmod(0o755)
        buf = io.StringIO()
        code = ld_config_admin.run_apply_sync_python(
            sync_python=fake_py,
            environ=self.env,
            probe=lambda _p: ("demucs", "torch"),
            stream=buf,
        )
        self.assertEqual(code, 1)
        self.assertIn("demucs", buf.getvalue())
        self.assertIn("torch", buf.getvalue())

        # Missing executable path -> invalid.
        buf = io.StringIO()
        code = ld_config_admin.run_apply_sync_python(
            sync_python=self.home / "no-such-python",
            environ=self.env,
            probe=lambda _p: (),
            stream=buf,
        )
        self.assertEqual(code, 1)
        self.assertIn("Not an absolute executable", buf.getvalue())

        # Corrupt existing roles.json is replaced cleanly.
        state = dk_spool.state_dir("lyricsmith", self.home)
        dk_spool.make_private_dir(state)
        (state / dk_roles.ROLES_FILE).write_text(
            "{broken", encoding="utf-8", newline="\n"
        )
        buf = io.StringIO()
        with mock.patch.object(dk_roles, "_is_absolute_path", return_value=True):
            code = ld_config_admin.run_apply_sync_python(
                sync_python=fake_py,
                environ=self.env,
                probe=lambda _p: (),
                stream=buf,
            )
        self.assertEqual(code, 0)

        # Write failure returns 1 cleanly.
        buf = io.StringIO()
        with mock.patch.object(
            dk_roles, "write_roles", side_effect=OSError("disk full")
        ):
            code = ld_config_admin.run_apply_sync_python(
                sync_python=fake_py,
                environ=self.env,
                probe=lambda _p: (),
                stream=buf,
            )
        self.assertEqual(code, 1)
        self.assertIn("Could not write roles.json", buf.getvalue())

    def test_trim_history_rotates_regular_file_and_handles_missing(self) -> None:
        buf = io.StringIO()
        code = ld_config_admin.run_trim_history(
            environ=self.env, now=lambda: self.fixed_now, stream=buf
        )
        self.assertEqual(code, 0)
        self.assertIn("trim-history: 0 moved · 0 failed", buf.getvalue())

        state = dk_spool.state_dir("lyricsmith", self.home)
        dk_spool.make_private_dir(state)
        history = state / "history.jsonl"
        history.write_text('{"job_id":"0"}\n', encoding="utf-8", newline="\n")
        buf = io.StringIO()
        code = ld_config_admin.run_trim_history(
            environ=self.env, now=lambda: self.fixed_now, stream=buf
        )
        self.assertEqual(code, 0)
        self.assertFalse(history.exists())
        backups = list(state.glob("history.jsonl.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertIn("trim-history: 1 moved · 0 failed", buf.getvalue())

        # Non-regular history.jsonl (directory) is refused cleanly.
        history.mkdir()
        buf = io.StringIO()
        self.assertEqual(
            ld_config_admin.run_trim_history(
                environ=self.env, now=lambda: self.fixed_now, stream=buf
            ),
            1,
        )
        self.assertIn("trim-history: 0 moved · 1 failed", buf.getvalue())
        history.rmdir()

        # Lock contention retries once then succeeds; persistent contention times out.
        history.write_text('{"job_id":"1"}\n', encoding="utf-8", newline="\n")

        class _DummyLock:
            def __enter__(self) -> None:
                return None

            def __exit__(self, *args: object) -> None:
                return None

        buf = io.StringIO()
        with mock.patch.object(
            ld_config_admin.run_lock, "acquire", side_effect=[None, _DummyLock()]
        ):
            self.assertEqual(
                ld_config_admin.run_trim_history(
                    environ=self.env, now=lambda: self.fixed_now, stream=buf
                ),
                0,
            )
        history.write_text('{"job_id":"2"}\n', encoding="utf-8", newline="\n")
        buf = io.StringIO()
        with (
            mock.patch.object(ld_config_admin.run_lock, "acquire", return_value=None),
            mock.patch.object(ld_config_admin, "HISTORY_LOCK_WAIT_S", 0.0),
        ):
            self.assertEqual(
                ld_config_admin.run_trim_history(
                    environ=self.env, now=lambda: self.fixed_now, stream=buf
                ),
                1,
            )
        self.assertIn("TimeoutError", buf.getvalue())

    def test_same_second_backups_keep_distinct_names(self) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        for content in ("first", "second"):
            config.write_text(content, encoding="utf-8", newline="\n")
            code = ld_config_admin.run_repair_config(
                environ=self.env, now=lambda: self.fixed_now, stream=io.StringIO()
            )
            self.assertEqual(code, 0)
        repair_backups = sorted(config.parent.glob("config.toml.corrupt-*"))
        self.assertEqual(len(repair_backups), 2)
        self.assertEqual(
            {p.read_text(encoding="utf-8") for p in repair_backups},
            {"first", "second"},
        )

        state = dk_spool.state_dir("lyricsmith", self.home)
        dk_spool.make_private_dir(state)
        history = state / "history.jsonl"
        for content in ("h1\n", "h2\n"):
            history.write_text(content, encoding="utf-8", newline="\n")
            code = ld_config_admin.run_trim_history(
                environ=self.env, now=lambda: self.fixed_now, stream=io.StringIO()
            )
            self.assertEqual(code, 0)
        history_backups = sorted(state.glob("history.jsonl.bak-*"))
        self.assertEqual(len(history_backups), 2)
        self.assertEqual(
            {p.read_text(encoding="utf-8") for p in history_backups},
            {"h1\n", "h2\n"},
        )

    def test_trim_history_revalidates_history_inside_lock(self) -> None:
        state = dk_spool.state_dir("lyricsmith", self.home)
        dk_spool.make_private_dir(state)
        history = state / "history.jsonl"
        history.write_text("ok\n", encoding="utf-8", newline="\n")

        class _SwappingLock:
            def __enter__(self) -> None:
                history.unlink()
                history.mkdir()

            def __exit__(self, *args: object) -> None:
                return None

        buf = io.StringIO()
        with mock.patch.object(
            ld_config_admin.run_lock, "acquire", return_value=_SwappingLock()
        ):
            code = ld_config_admin.run_trim_history(
                environ=self.env, now=lambda: self.fixed_now, stream=buf
            )
        self.assertEqual(code, 1)
        self.assertTrue(history.is_dir())
        self.assertIn("trim-history: 0 moved · 1 failed", buf.getvalue())

    def test_fchmod_private_and_valid_sync_path_platform_branches(self) -> None:
        sample = self.home / "sample.toml"
        sample.write_text("k = 'v'\n", encoding="utf-8", newline="\n")
        if sys.platform != "win32":
            with mock.patch.object(
                ld_config_admin.os, "getuid", return_value=os.getuid() + 1
            ):
                ok, detail = ld_config_admin._fchmod_private(sample)
            self.assertFalse(ok)
            self.assertEqual(detail, "not owned by current user")
        with mock.patch.object(ld_config_admin.sys, "platform", "win32"):
            ok, detail = ld_config_admin._fchmod_private(sample)
        self.assertTrue(ok)
        self.assertEqual(detail, "mode set to 0600")
        with mock.patch.object(ld_config_admin.os, "name", "nt"):
            self.assertTrue(ld_config_admin._is_valid_sync_path(sample))


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
