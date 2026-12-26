"""Tests for ``--whisper-cli`` option handling and ``sy_whisper_cli`` helpers."""

from __future__ import annotations

import contextlib
import io
import os
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sy_cases  # noqa: E402 - puts the tool, src/ and album's fixtures on the path
import at_models  # noqa: E402 - on sys.path once sy_cases is imported
import sy_models  # noqa: E402 - on sys.path once sy_cases is imported
import sy_whisper_cli  # noqa: E402 - module under test
import sync  # noqa: E402 - entry point under test
from sy_types import EXIT_SETUP, Options  # noqa: E402 - shared types


class WhisperCliTest(sy_cases.IsolatedCase):
    """Covers explicit ``--whisper-cli``, fallback PATH lookup, and fetch refusal."""

    def test_find_whisper_cli_prefers_configured_file_and_falls_back_to_path(
        self,
    ) -> None:
        cli = self.tmp / "whisper-cli"
        cli.write_text("", encoding="utf-8", newline="\n")
        if os.name == "posix":
            cli.chmod(0o755)
        self.assertEqual(
            sy_whisper_cli.find_whisper_cli(lambda _n: "/usr/bin/whisper-cli", cli),
            cli.absolute(),
        )
        if os.name == "posix":
            nonexec = self.tmp / "whisper-cli-noexec"
            nonexec.write_text("", encoding="utf-8", newline="\n")
            nonexec.chmod(0o644)
            self.assertIsNone(
                sy_whisper_cli.find_whisper_cli(
                    lambda _n: "/usr/bin/whisper-cli", nonexec
                )
            )
        self.assertIsNone(
            sy_whisper_cli.find_whisper_cli(
                lambda _n: "/usr/bin/whisper-cli", self.tmp / "missing"
            )
        )
        self.assertEqual(
            sy_whisper_cli.find_whisper_cli(lambda _n: "/usr/bin/whisper-cli", None),
            Path("/usr/bin/whisper-cli").absolute(),
        )

    def test_whisper_problems_reports_missing_override_and_models(self) -> None:
        tiny = sy_cases.invented_models("m1.bin", "m2.bin")
        with mock.patch.object(at_models, "WHISPER_MODEL_NAMES", ("m1.bin", "m2.bin")):
            with mock.patch.object(at_models, "WHISPER_MODEL_NAME", "m1.bin"):
                with mock.patch.object(at_models, "MANIFEST", tiny):
                    with mock.patch.object(sy_models, "MANIFEST", tiny):
                        opts = Options(
                            mode="run",
                            path=self.tmp,
                            extensions=frozenset({"mp3"}),
                            embed=False,
                            overwrite=False,
                            dry_run=False,
                            model_dir=self.tmp / "models",
                            whisper_model_dir=self.tmp / "missing-whisper",
                            whisper_model="m2.bin",
                            whisper_cli=self.tmp / "gone-whisper",
                        )
                        problems = sy_whisper_cli.whisper_problems(
                            opts, None, ("lyricsmith", "sync")
                        )
        joined = "\n".join(problems)
        self.assertIn("--whisper-cli not found", joined)
        self.assertIn("--whisper-model m2.bin", joined)

    def test_fetch_models_refuses_whisper_cli(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = sync.main(
                ["--mode", "fetch-models", "--whisper-cli", str(self.tmp / "wc")]
            )
        self.assertEqual(code, EXIT_SETUP)
        self.assertIn("--whisper-cli", err.getvalue())
