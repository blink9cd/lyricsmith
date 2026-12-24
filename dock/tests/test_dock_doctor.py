"""Tests for ``ld_doctor``: in-app preflight doctor checks and summary output."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

_DOCK_DIR = Path(__file__).resolve().parents[1]
if str(_DOCK_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "src"))

import ld_doctor  # noqa: E402 - sibling src/ inserted above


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
    ) -> ld_doctor.DoctorSeams:
        available_bins = {
            "ffmpeg": "/usr/bin/ffmpeg",
            "whisper-cli": "/usr/bin/whisper-cli",
        }
        if bins is not None:
            available_bins = bins
        return ld_doctor.DoctorSeams(
            environ={"HOME": str(self.home)},
            find_spec=lambda name: None if name in missing_deps else object(),
            which=lambda name: available_bins.get(name),
            transcribe_model_problems=lambda: transcribe_missing,
            sync_model_problems=lambda: sync_missing,
            find_tag_refresh=lambda _script: tag_refresh_cmd,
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
        self.assertRegex(lines[-1], r"^doctor: \d+ ok · 0 warn · 0 fail$")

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
            output.splitlines()[-1], r"^doctor: \d+ ok · [1-9]\d* warn · 0 fail$"
        )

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
            output.splitlines()[-1], r"^doctor: \d+ ok · \d+ warn · [2-9]\d* fail$"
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


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
