"""Live smoke test for at_vocals_child.py on an invented 1-second tone.

Skips cleanly when LYRICSMITH_OFFLINE=1 or when ffmpeg, the sync PyTorch/demucs stack,
or the pinned htdemucs models are absent, so offline runs and machines without the sync
install still gate.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import at_models
import at_vocals
import at_vocals_child
import lyricsmith_stems

TIMEOUT_S = 180.0


def _missing_prereq() -> str | None:
    """First missing prerequisite for the live vocal-separation smoke test, or None."""
    if os.environ.get("LYRICSMITH_OFFLINE") == "1":
        return "LYRICSMITH_OFFLINE=1 - live vocal-separation test skipped"
    if shutil.which("ffmpeg") is None:
        return "ffmpeg is not on PATH"
    missing = [
        name
        for name in lyricsmith_stems.REQUIRED_STEM_MODULES
        if importlib.util.find_spec(name) is None
    ]
    if missing:
        return f"sync stack missing: {', '.join(missing)}"
    model_dir = (
        at_models.default_model_dir(sys.platform, os.environ, Path.home()) / "sync"
    )
    problems = at_vocals.demucs_model_problems(model_dir)
    if problems:
        return "; ".join(problems)
    return None


class LiveVocalsChildTest(unittest.TestCase):
    """Run at_vocals_child.py on a generated 1-second sine tone."""

    def test_separates_invented_tone_into_16khz_mono_wav(self) -> None:
        reason = _missing_prereq()
        if reason is not None:
            self.skipTest(reason)
        model_dir = (
            at_models.default_model_dir(sys.platform, os.environ, Path.home()) / "sync"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            tone = root / "tone.wav"
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=duration=1",
                    str(tone),
                ],
                check=True,
                timeout=TIMEOUT_S,
            )
            out = root / "vocals.wav"
            subprocess.run(
                [
                    sys.executable,
                    str(Path(at_vocals_child.__file__).resolve()),
                    "--audio",
                    str(tone),
                    "--model-dir",
                    str(model_dir),
                    "--out",
                    str(out),
                ],
                check=True,
                timeout=TIMEOUT_S,
            )
            with wave.open(str(out), "rb") as reader:
                self.assertEqual(reader.getnchannels(), 1)
                self.assertEqual(reader.getsampwidth(), lyricsmith_stems.PCM_BYTES)
                self.assertEqual(reader.getframerate(), lyricsmith_stems.MODEL_RATE)
                self.assertGreater(reader.getnframes(), 0)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
