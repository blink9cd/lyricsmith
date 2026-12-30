"""Tests for ``ld_doctor``: in-app preflight doctor checks and summary output."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

_DOCK_DIR = Path(__file__).resolve().parents[1]
_READER_DIR = str(_DOCK_DIR.parent / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(e for e in sys.path if e != _READER_DIR)]
import lyricsmith_project  # noqa: E402 - project manifest bootstrap

lyricsmith_project.add_shared_libraries()

if str(_DOCK_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "src"))

import dock_kit  # noqa: E402, F401 - puts dock_kit/src on sys.path
import dk_global_record  # noqa: E402 - dock_kit module
import dk_history  # noqa: E402 - dock_kit module
import dk_roles  # noqa: E402 - dock_kit module
import dk_spool  # noqa: E402 - dock_kit module
import ld_doctor  # noqa: E402 - sibling src/ inserted above


def _parse_record(output: str) -> dict[str, object]:
    """Parse and validate the final ``dock-record:`` line in *output*."""
    lines = [
        line.removeprefix(dk_global_record.GLOBAL_RECORD_PREFIX)
        for line in output.splitlines()
        if line.startswith(dk_global_record.GLOBAL_RECORD_PREFIX)
    ]
    assert lines, f"no dock-record line in:\n{output}"
    parsed = dk_global_record.parse_global_record(lines[-1])
    assert parsed is not None, f"invalid dock-record:\n{lines[-1]}"
    return parsed


class DoctorChecksTest(unittest.TestCase):
    """Preflight checks report ok, warn, and fail counts deterministically."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        self.library = self.home / "Music"
        self.library.mkdir()

    def _seams(
        self,
        *,
        missing_deps: frozenset[str] = frozenset(),
        bins: dict[str, str] | None = None,
        transcribe_missing: tuple[str, ...] = (),
        sync_missing: tuple[str, ...] = (),
        tag_refresh_cmd: list[str] | None = None,
        environ: dict[str, str] | None = None,
        roles: dict[str, str] | None = None,
        probe_missing: tuple[str, ...] = (),
        large_missing: tuple[str, ...] = (),
        roles_error: Exception | None = None,
    ) -> ld_doctor.DoctorSeams:
        available_bins = {
            "ffmpeg": "/usr/bin/ffmpeg",
            "whisper-cli": "/usr/bin/whisper-cli",
        }
        if bins is not None:
            available_bins = bins
        sync_py = self.home / "sync-py"
        if roles is None and roles_error is None:
            sync_py.write_text("", encoding="utf-8", newline="\n")
            if os.name == "posix":
                sync_py.chmod(0o755)
        role_map = {"sync": str(sync_py)} if roles is None else roles

        def read_roles(_state: Path) -> dict[str, str]:
            if roles_error is not None:
                raise roles_error
            return role_map

        return ld_doctor.DoctorSeams(
            environ={"HOME": str(self.home)} if environ is None else environ,
            find_spec=lambda name: None if name in missing_deps else object(),
            which=lambda name: available_bins.get(name),
            transcribe_model_problems=lambda: transcribe_missing,
            sync_model_problems=lambda: sync_missing,
            find_tag_refresh=lambda _script: tag_refresh_cmd,
            read_roles=read_roles,
            probe_sync_python=lambda _p: probe_missing,
            large_model_problems=lambda: large_missing,
        )

    def test_all_healthy_exits_zero_with_zero_warnings_and_failures(self) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(
            '[genius]\naccess_token = "tok"\n[musicbrainz]\ncontact = "a@example.com"\n',
            encoding="utf-8",
            newline="\n",
        )
        if os.name == "posix":
            config.chmod(0o600)
        buf = io.StringIO()
        code = ld_doctor.run_doctor(
            library=self.library,
            auto_tag_refresh=True,
            seams=self._seams(tag_refresh_cmd=["/usr/local/bin/tag_refresh"]),
            stream=buf,
        )
        self.assertEqual(code, 0)
        lines = buf.getvalue().splitlines()
        self.assertRegex(lines[-2], r"^doctor: \d+ ok · 0 warn · 0 fail$")
        rec = _parse_record(buf.getvalue())
        self.assertEqual(rec["schema"], 1)

    def test_default_library_path_under_home_is_checked_when_omitted(self) -> None:
        default_lib = self.home / "Music" / "Albums"
        default_lib.mkdir(parents=True)
        buf = io.StringIO()
        code = ld_doctor.run_doctor(
            library=None,
            auto_tag_refresh=False,
            seams=self._seams(),
            stream=buf,
        )
        self.assertEqual(code, 0)
        self.assertIn(str(default_lib), buf.getvalue())

    def test_missing_optional_secrets_models_and_tools_warn_and_exit_zero(self) -> None:
        buf = io.StringIO()
        code = ld_doctor.run_doctor(
            library=self.library,
            auto_tag_refresh=True,
            seams=self._seams(
                bins={},
                transcribe_missing=("ggml-small.en.bin missing",),
                sync_missing=("htdemucs.th missing",),
                tag_refresh_cmd=None,
            ),
            stream=buf,
        )
        self.assertEqual(code, 0)
        output = buf.getvalue()
        self.assertIn("Genius API access token", output)
        self.assertIn("MusicBrainz contact", output)
        self.assertIn("Setup models", output)
        self.assertRegex(
            output.splitlines()[-2], r"^doctor: \d+ ok · [1-9]\d* warn · 0 fail$"
        )
        rec = _parse_record(output)
        items = rec["items"]
        assert isinstance(items, list)
        actions = {i["name"]: i["action"]["target"] for i in items if "action" in i}
        self.assertEqual(actions["Genius API access token"], "genius_access_token")
        self.assertEqual(actions["MusicBrainz contact"], "musicbrainz_contact")
        self.assertEqual(actions["transcribe models"], "setup-models")
        self.assertEqual(actions["whisper-cli"], "whisper_cli")
        self.assertEqual(actions["auto tag_refresh"], "tag_refresh_script")

    def test_core_dependencies_match_project_manifest(self) -> None:
        self.assertEqual(
            ld_doctor.CORE_DEPENDENCIES,
            ("mutagen", "requests", "urllib3", "lyricsgenius"),
        )
        buf = io.StringIO()
        code = ld_doctor.run_doctor(
            library=self.library,
            auto_tag_refresh=False,
            seams=self._seams(missing_deps=frozenset({"requests", "urllib3"})),
            stream=buf,
        )
        self.assertEqual(code, 1)
        output = buf.getvalue()
        self.assertIn("requests", output)
        self.assertIn("urllib3", output)

    def test_missing_core_dependency_and_missing_library_fail_with_exit_one(
        self,
    ) -> None:
        buf = io.StringIO()
        code = ld_doctor.run_doctor(
            library=self.home / "no-such-library",
            auto_tag_refresh=False,
            seams=self._seams(missing_deps=frozenset({"mutagen"})),
            stream=buf,
        )
        self.assertEqual(code, 1)
        output = buf.getvalue()
        self.assertIn("mutagen", output)
        self.assertRegex(
            output.splitlines()[-2], r"^doctor: \d+ ok · \d+ warn · [2-9]\d* fail$"
        )

    def test_malformed_or_unreadable_config_reports_failure(self) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text("broken = [toml", encoding="utf-8", newline="\n")
        buf = io.StringIO()
        code = ld_doctor.run_doctor(
            library=self.library,
            auto_tag_refresh=False,
            seams=self._seams(),
            stream=buf,
        )
        self.assertEqual(code, 1)
        self.assertIn("config.toml", buf.getvalue())
        config.unlink()
        config.mkdir()
        buf = io.StringIO()
        code = ld_doctor.run_doctor(
            library=self.library,
            auto_tag_refresh=False,
            seams=self._seams(),
            stream=buf,
        )
        self.assertEqual(code, 1)
        self.assertIn("cannot be read", buf.getvalue())

    def test_genius_token_from_env_and_shared_permissions_warning(self) -> None:
        config = self.home / ".config" / "lyricsmith" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(
            '[genius]\naccess_token = "tok"\n', encoding="utf-8", newline="\n"
        )
        if os.name == "posix":
            config.chmod(0o644)
        seams = ld_doctor.DoctorSeams(
            environ={"HOME": str(self.home), "GENIUS_ACCESS_TOKEN": "env-tok"},
            find_spec=lambda _: object(),
            which=lambda name: f"/usr/bin/{name}",
            transcribe_model_problems=lambda: (),
            sync_model_problems=lambda: (),
            find_tag_refresh=lambda _: None,
            read_roles=lambda _state: {},
            probe_sync_python=lambda _p: (),
        )
        buf = io.StringIO()
        code = ld_doctor.run_doctor(
            library=self.library,
            auto_tag_refresh=False,
            seams=seams,
            stream=buf,
        )
        self.assertEqual(code, 0)
        self.assertIn("GENIUS_ACCESS_TOKEN", buf.getvalue())

    def test_missing_tag_refresh_wording_matches_config_and_path_discovery(
        self,
    ) -> None:
        buf = io.StringIO()
        code = ld_doctor.run_doctor(
            library=self.library,
            auto_tag_refresh=True,
            seams=self._seams(tag_refresh_cmd=None),
            stream=buf,
        )
        self.assertEqual(code, 0)
        output = buf.getvalue()
        self.assertIn("config.toml", output)
        self.assertIn("PATH", output)
        self.assertNotIn("beside this project", output)

    def test_doctor_escapes_control_and_bidi_chars_in_detail(self) -> None:
        hostile = self.home / "lib\x1b[31m\u202efake"
        buf = io.StringIO()
        code = ld_doctor.run_doctor(
            library=hostile,
            auto_tag_refresh=False,
            seams=self._seams(),
            stream=buf,
        )
        self.assertEqual(code, 1)
        output = buf.getvalue()
        self.assertNotIn("\x1b", output)
        self.assertNotIn("\u202e", output)
        self.assertIn("\\x1b", output)
        self.assertIn("\\u202e", output)

    def test_xdg_divergence_roles_and_history_size_and_large_model_checks(
        self,
    ) -> None:
        xdg = self.home / "xdg"
        xdg.mkdir()
        state = dk_spool.state_dir("lyricsmith", self.home)
        dk_spool.make_private_dir(state)
        history = state / "history.jsonl"
        history.write_text("x", encoding="utf-8", newline="\n")
        # Oversized history -> fail with trim-history action.
        buf = io.StringIO()
        from unittest import mock

        with mock.patch.object(dk_history, "MAX_HISTORY_BYTES", 0):
            code = ld_doctor.run_doctor(
                library=self.library,
                auto_tag_refresh=False,
                sync_python=self.home / "candidate-py",
                whisper_cli=self.home / "missing-whisper",
                seams=self._seams(
                    environ={"HOME": str(self.home), "XDG_CONFIG_HOME": str(xdg)},
                    roles={},
                    large_missing=("ggml-large-v3.bin digest mismatch",),
                ),
                stream=buf,
            )
        self.assertEqual(code, 1)
        rec = _parse_record(buf.getvalue())
        items = rec["items"]
        assert isinstance(items, list)
        by_name = {i["name"]: i for i in items}
        self.assertEqual(by_name["config.toml location"]["status"], "warn")
        self.assertEqual(
            by_name["sync interpreter"]["action"]["target"], "apply-sync-python"
        )
        self.assertEqual(by_name["history.jsonl"]["status"], "fail")
        self.assertEqual(by_name["history.jsonl"]["action"]["target"], "trim-history")
        self.assertEqual(
            by_name["large-v3 model"]["action"]["target"], "fetch-large-model"
        )

    def test_roles_error_missing_file_probe_failure_and_history_warn(self) -> None:
        buf = io.StringIO()
        code = ld_doctor.run_doctor(
            library=self.library,
            seams=self._seams(roles_error=dk_roles.RolesError("bad json")),
            stream=buf,
        )
        self.assertEqual(code, 1)
        self.assertIn("roles.json is invalid", buf.getvalue())

        buf = io.StringIO()
        ld_doctor.run_doctor(
            library=self.library,
            seams=self._seams(roles={"sync": str(self.home / "gone-py")}),
            stream=buf,
        )
        self.assertIn("missing file", buf.getvalue())

        real_py = self.home / "bad-sync-py"
        real_py.write_text("", encoding="utf-8", newline="\n")
        if os.name == "posix":
            real_py.chmod(0o755)
        state = dk_spool.state_dir("lyricsmith", self.home)
        dk_spool.make_private_dir(state)
        (state / "history.jsonl").write_bytes(b"a" * 10)
        from unittest import mock

        buf = io.StringIO()
        with (
            mock.patch.object(dk_history, "MAX_HISTORY_BYTES", 20),
            mock.patch.object(ld_doctor, "_HISTORY_WARN_BYTES", 5),
        ):
            ld_doctor.run_doctor(
                library=self.library,
                whisper_cli=real_py,
                seams=self._seams(
                    roles={"sync": str(real_py)}, probe_missing=("demucs",)
                ),
                stream=buf,
            )
        self.assertIn("demucs", buf.getvalue())
        self.assertIn("nearing the 256 MiB limit", buf.getvalue())

        if os.name == "posix":
            nonexec = self.home / "nonexec-bin"
            nonexec.write_text("", encoding="utf-8", newline="\n")
            nonexec.chmod(0o644)
            buf = io.StringIO()
            code = ld_doctor.run_doctor(
                library=self.library,
                whisper_cli=nonexec,
                seams=self._seams(
                    bins={"whisper-cli": "/usr/bin/whisper-cli"},
                    roles={"sync": str(nonexec)},
                ),
                stream=buf,
            )
            self.assertEqual(code, 1)
            self.assertIn("not executable", buf.getvalue())
            self.assertIn(
                "fail  whisper-cli: configured path is missing or not executable",
                buf.getvalue(),
            )
            self.assertNotIn("/usr/bin/whisper-cli", buf.getvalue())

        # Small history.jsonl produces no history row; lstat OSError is skipped cleanly.
        buf = io.StringIO()
        with mock.patch.object(ld_doctor, "_HISTORY_WARN_BYTES", 100):
            ld_doctor.run_doctor(library=self.library, seams=self._seams(), stream=buf)
        self.assertNotIn("history.jsonl", buf.getvalue())
        real_lstat = Path.lstat

        def fail_history_lstat(path: Path) -> os.stat_result:
            if path.name == "history.jsonl":
                raise OSError("stat denied")
            return real_lstat(path)

        buf = io.StringIO()
        with mock.patch.object(Path, "lstat", fail_history_lstat):
            ld_doctor.run_doctor(library=self.library, seams=self._seams(), stream=buf)
        self.assertNotIn("history.jsonl", buf.getvalue())

    def test_is_executable_file_non_posix_branch(self) -> None:
        from unittest import mock

        probe = self.home / "tool.exe"
        probe.write_text("", encoding="utf-8", newline="\n")
        with mock.patch.object(ld_doctor.os, "name", "nt"):
            self.assertTrue(ld_doctor._is_executable_file(probe))


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
