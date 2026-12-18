"""Regression tests for rewiring lyricsmith album onto album_kit.

Confirms that `lyrics_inflate.install()` still runs whenever `album` or `lyrics_tags`
loads while `lyrics_files` / `ak_files` never imports `mutagen`, and that `LyricsError`
aliases `ak_errors.AlbumKitError`.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_TOOL_ROOT = _HERE.parent
_SRC = _TOOL_ROOT / "src"
sys.path[:0] = [str(_HERE), str(_TOOL_ROOT), str(_SRC)]

import fixtures  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_errors  # noqa: E402 - import follows the sys.path bootstrap above
import lyrics_located  # noqa: E402, F401 - puts the shared libraries on sys.path
import lyrics_recorder  # noqa: E402 - import follows the sys.path bootstrap above

_PROBE_TIMEOUT_S = 60


class AlbumKitWiringTest(fixtures.IsolatedCase):
    """album_kit rewiring preserves inflate bounds and keeps ak_files mutagen-free."""

    def test_album_and_lyrics_tags_install_inflate_bound(self) -> None:
        probes = (
            (
                "album",
                (
                    f"import sys; sys.path[:0] = [{str(_TOOL_ROOT)!r}]; "
                    "import album; from mutagen.id3 import _frames; "
                    "import lyrics_inflate; "
                    "sys.exit(0 if _frames.zlib is lyrics_inflate.BOUNDED_ZLIB else 1)"
                ),
            ),
            (
                "lyrics_tags",
                (
                    f"import sys; sys.path[:0] = [{str(_SRC)!r}]; "
                    "import lyrics_tags; from mutagen.id3 import _frames; "
                    "import lyrics_inflate; "
                    "sys.exit(0 if _frames.zlib is lyrics_inflate.BOUNDED_ZLIB else 1)"
                ),
            ),
        )
        for name, code in probes:
            with self.subTest(module=name):
                done = subprocess.run(
                    [sys.executable, "-c", code],
                    timeout=_PROBE_TIMEOUT_S,
                    check=False,
                )
                self.assertEqual(done.returncode, 0)

    def test_lyrics_files_and_ak_files_never_import_mutagen(self) -> None:
        code = (
            f"import sys; sys.path[:0] = [{str(_SRC)!r}]; "
            "import lyrics_files; import ak_files; "
            "assert lyrics_files is ak_files; "
            "sys.exit(1 if any(m == 'mutagen' or m.startswith('mutagen.') "
            "for m in sys.modules) else 0)"
        )
        done = subprocess.run(
            [sys.executable, "-c", code],
            timeout=_PROBE_TIMEOUT_S,
            check=False,
        )
        self.assertEqual(done.returncode, 0)

    def test_lyrics_error_aliases_album_kit_error(self) -> None:
        import album_kit

        self.assertIs(lyrics_errors.LyricsError, album_kit.ak_errors.AlbumKitError)
        self.assertIs(
            lyrics_errors.ManifestSchemaError, album_kit.ak_errors.ManifestSchemaError
        )
        self.assertTrue(
            issubclass(lyrics_errors.TagVersionError, album_kit.ak_errors.AlbumKitError)
        )

    def test_record_line_uses_lyricsmith_run_folder(self) -> None:
        self.assertEqual(
            lyrics_recorder.record_line("20261001T000000Z"),
            "backup: .lyricsmith/20261001T000000Z/",
        )


if __name__ == "__main__":
    unittest.main()
