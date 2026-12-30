"""Hardening tests for ``ld_config_toml``: arrays of tables, multiline TOML, and escaping."""

from __future__ import annotations

import os
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

_DOCK_DIR = Path(__file__).resolve().parents[1]
_READER_DIR = str(_DOCK_DIR.parent / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(e for e in sys.path if e != _READER_DIR)]
import lyricsmith_project  # noqa: E402 - project manifest bootstrap

lyricsmith_project.add_shared_libraries()

if str(_DOCK_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "src"))

import ld_config_toml  # noqa: E402 - module under test


class UpdateTomlMultilineAndEscapingTest(unittest.TestCase):
    """Covers ``[[array_of_tables]]``, multiline strings/arrays, and ASCII escapes."""

    def test_array_of_tables_is_a_section_boundary(self) -> None:
        original = (
            '[tag_refresh]\nauto = false\n\n[[other]]\nauto = true\nname = "keep"\n'
        )
        updated = ld_config_toml.update_toml_section(
            original, "tag_refresh", {"auto": True}
        )
        parsed = tomllib.loads(updated)
        self.assertEqual(parsed["tag_refresh"], {"auto": True})
        self.assertEqual(parsed["other"], [{"auto": True, "name": "keep"}])

    def test_replaces_multiline_array_without_leaving_trailing_items(self) -> None:
        original = (
            "[no_lyrics]\n"
            "genres = [\n"
            '  "Podcast",\n'
            '  "Spoken Word",\n'
            "]\n"
            'note = """\n'
            'escaped \\"quote\\"\n'
            "[tag_refresh]\n"
            "auto = false\n"
            '"""\n'
            "[tag_refresh]\n"
            "auto = false\n"
        )
        updated = ld_config_toml.update_toml_section(
            original, "no_lyrics", {"genres": ["Interview"]}
        )
        updated = ld_config_toml.update_toml_section(
            updated, "tag_refresh", {"auto": True}
        )
        parsed = tomllib.loads(updated)
        self.assertEqual(parsed["no_lyrics"]["genres"], ["Interview"])
        self.assertIn("[tag_refresh]\nauto = false", parsed["no_lyrics"]["note"])
        self.assertEqual(parsed["tag_refresh"], {"auto": True})

    def test_handles_multiline_literal_string_and_quoted_brackets(self) -> None:
        original = (
            "[no_lyrics]\n"
            "lit = '''\n"
            "[\n"
            "[other]\n"
            "'''\n"
            'genres = ["A[1]", "B]2"] # comment with [\n'
        )
        updated = ld_config_toml.update_toml_section(
            original, "no_lyrics", {"genres": ["C"]}
        )
        parsed = tomllib.loads(updated)
        self.assertEqual(parsed["no_lyrics"]["genres"], ["C"])
        self.assertIn("[other]", parsed["no_lyrics"]["lit"])

    def test_escapes_all_ascii_control_characters_in_toml_strings(self) -> None:
        controls = "".join(chr(code) for code in range(0x20)) + "\x7f"
        updated = ld_config_toml.update_toml_section(
            "", "tag_refresh", {"script": f"a{controls}b"}
        )
        parsed = tomllib.loads(updated)
        self.assertEqual(parsed["tag_refresh"]["script"], f"a{controls}b")

    def test_advance_state_resets_unclosed_single_line_quote(self) -> None:
        self.assertEqual(
            ld_config_toml._advance_toml_state('key = "unclosed', (None, 0)),
            (None, 0),
        )

    def test_escaped_quote_in_single_line_basic_string_preserves_boundary(
        self,
    ) -> None:
        original = (
            "[no_lyrics]\n"
            'note = "a\\"["\n'
            'genres = ["Podcast"]\n'
            "[tag_refresh]\n"
            "auto = false\n"
        )
        updated = ld_config_toml.update_toml_section(
            original, "tag_refresh", {"auto": True}
        )
        parsed = tomllib.loads(updated)
        self.assertEqual(parsed["no_lyrics"]["note"], 'a"[')
        self.assertEqual(parsed["tag_refresh"], {"auto": True})

    def test_four_and_five_quote_multiline_closers_preserve_boundary(self) -> None:
        original = (
            "[no_lyrics]\n"
            'g = ["""a""""]\n'
            'h = ["""b"""""]\n'
            "i = ['''c'''']\n"
            "j = ['''d''''']\n"
            "[tag_refresh]\n"
            "auto = false\n"
        )
        updated = ld_config_toml.update_toml_section(
            original, "tag_refresh", {"auto": True}
        )
        parsed = tomllib.loads(updated)
        self.assertEqual(parsed["no_lyrics"]["g"], ['a"'])
        self.assertEqual(parsed["no_lyrics"]["h"], ['b""'])
        self.assertEqual(parsed["no_lyrics"]["i"], ["c'"])
        self.assertEqual(parsed["no_lyrics"]["j"], ["d''"])
        self.assertEqual(parsed["tag_refresh"], {"auto": True})

    def test_blank_no_lyrics_genres_removes_table_instead_of_empty_list(self) -> None:
        import io

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            env = {"HOME": str(home)}
            config = home / ".config" / "lyricsmith" / "config.toml"
            config.parent.mkdir(parents=True)
            # Clearing when [no_lyrics] is present removes the table completely.
            config.write_text(
                '[genius]\naccess_token = "tok"\n\n[no_lyrics]\ngenres = ["Podcast"]\n',
                encoding="utf-8",
                newline="\n",
            )
            buf = io.StringIO()
            code = ld_config_toml.run_apply_config_settings(
                no_lyrics_genres="", environ=env, stream=buf
            )
            self.assertEqual(code, 0)
            parsed = tomllib.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(parsed, {"genius": {"access_token": "tok"}})
            self.assertIn("config-settings: 1 updated · 0 failed", buf.getvalue())

            # Clearing again when [no_lyrics] is already absent is a no-op.
            buf = io.StringIO()
            code = ld_config_toml.run_apply_config_settings(
                no_lyrics_genres=" , ", environ=env, stream=buf
            )
            self.assertEqual(code, 0)
            self.assertNotIn("no_lyrics", config.read_text(encoding="utf-8"))
            self.assertIn("config-settings: 0 updated · 0 failed", buf.getvalue())

    def test_apply_config_settings_skips_noop_writes_and_counts(self) -> None:
        import io
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            env = {"HOME": str(home)}
            buf = io.StringIO()
            code = ld_config_toml.run_apply_config_settings(
                no_lyrics_genres="Podcast, Spoken Word",
                auto_tag_refresh=True,
                tag_refresh_script="/usr/local/bin/tag_refresh",
                environ=env,
                stream=buf,
            )
            self.assertEqual(code, 0)
            self.assertIn("config-settings: 2 updated · 0 failed", buf.getvalue())

            # Re-applying identical values must report 0 updated and skip writing.
            buf2 = io.StringIO()
            with mock.patch.object(
                ld_config_toml.atomic_write, "replace_bytes"
            ) as write_mock:
                code2 = ld_config_toml.run_apply_config_settings(
                    no_lyrics_genres="Podcast, Spoken Word",
                    auto_tag_refresh=True,
                    tag_refresh_script="/usr/local/bin/tag_refresh",
                    environ=env,
                    stream=buf2,
                )
            self.assertEqual(code2, 0)
            self.assertIn("config-settings: 0 updated · 0 failed", buf2.getvalue())
            write_mock.assert_not_called()

        # Removing [no_lyrics] preserves following sections and handles sole table.
        with_sibling = (
            "[no_lyrics]\n"
            'note = """\n'
            "[tag_refresh]\n"
            '"""\n'
            'genres = ["Podcast"]\n'
            "\n"
            "[tag_refresh]\n"
            "auto = true\n"
        )
        self.assertEqual(
            tomllib.loads(
                ld_config_toml.remove_toml_section(with_sibling, "no_lyrics")
            ),
            {"tag_refresh": {"auto": True}},
        )
        self.assertEqual(
            ld_config_toml.remove_toml_section(
                '[no_lyrics]\ngenres = ["A"]\n', "no_lyrics"
            ),
            "",
        )

    @unittest.skipIf(os.name == "nt", "POSIX symlink test")
    def test_ensure_private_parent_refuses_symlink_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "real"
            target.mkdir(mode=0o755)
            link = base / "link"
            os.symlink(target, link)
            with self.assertRaises(OSError):
                ld_config_toml.ensure_private_parent(link)

    def test_ensure_private_parent_uid_mismatch_and_win32_branch(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "priv"
            if sys.platform != "win32":
                with (
                    mock.patch.object(
                        ld_config_toml.os, "getuid", return_value=os.getuid() + 1
                    ),
                    self.assertRaises(OSError),
                ):
                    ld_config_toml.ensure_private_parent(target)
            with mock.patch.object(ld_config_toml.sys, "platform", "win32"):
                ld_config_toml.ensure_private_parent(target)
            self.assertTrue(target.is_dir())


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
