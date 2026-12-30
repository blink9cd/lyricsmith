"""Tests for GUI parity declarations in ``lyricsmith.dock.json``.

Verifies the native Secret Entry Sheet declarations (``secrets``), Settings declarations
(``settings``), global toolbar actions (``scope: "global"``), and their summary patterns,
and the Word times button: its command, and where it is offered.
"""

from __future__ import annotations

import importlib.util
import sys
import time
import tomllib
import unittest
from pathlib import Path

_DOCK_DIR = Path(__file__).resolve().parents[1]
_PROJECT = _DOCK_DIR.parent
if str(_DOCK_DIR) not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR))

import dock  # noqa: E402 - sibling module puts dock_kit on sys.path
import library_walk  # noqa: E402 - on sys.path once dock is imported
import lyricsmith_project  # noqa: E402 - on sys.path once dock is imported
import dk_argv  # noqa: E402 - on sys.path once dock is imported
import dk_manifest  # noqa: E402 - on sys.path once dock is imported

_PYTHONS = {"": "python-x", "sync": "python-sync"}
_GLOBAL_ACTIONS = (
    "doctor",
    "setup-models",
    "fetch-large-model",
    "fix-config-permissions",
    "repair-config",
    "apply-sync-python",
    "apply-config-settings",
    "trim-history",
    "sweep",
    "sweep-survey",
    "sweep-silence",
    "sweep-accept",
    "rescan",
    "triage",
)
_SETTING_INDEPENDENT_GLOBALS = (
    "doctor",
    "setup-models",
    "fetch-large-model",
    "fix-config-permissions",
    "repair-config",
    "apply-sync-python",
    "apply-config-settings",
    "trim-history",
)
_ITEM_ACTIONS = (
    "run",
    "undo",
    "sync",
    "words",
    "accept",
    "accept-preview",
    "strip",
    "prune",
    "check",
    "compare",
    "transcribe",
)
_ALBUM = Path("/Music/Some Artist/Some Album")
#: Enough items to cost seconds of CPU when each can match two ways, and few enough that
#: such a regression still ends; read one way, they cost well under a millisecond.
_REPEATED_ITEMS = 22
_MAX_MATCH_CPU_SECONDS = 0.5
_APP_LIBRARIES = ("signed_app", "launchd_agent", "inkscape_locate", "swift_gate")
_COVER_FILES = (
    "cover.jpg",
    "cover.jpeg",
    "cover.png",
    "folder.jpg",
    "folder.jpeg",
    "folder.png",
    "front.jpg",
    "front.png",
)


class ManifestGuiTest(unittest.TestCase):
    """Manifest declarations for secrets, settings, and global toolbar actions."""

    def setUp(self) -> None:
        self.manifest = dk_manifest.load_manifest(dock.MANIFEST)

    def test_global_actions_declare_global_scope_without_item(self) -> None:
        for name in _GLOBAL_ACTIONS:
            action = self.manifest.actions[name]
            with self.subTest(action=name):
                self.assertEqual(action.scope, "global")
                self.assertNotIn("{item}", action.command)
                self.assertEqual(
                    dk_argv.action_argv(action, self.manifest.tool_dir, None, _PYTHONS),
                    ["python-x", str(_DOCK_DIR / "dock.py"), "--dispatch", name],
                )
        for name in _SETTING_INDEPENDENT_GLOBALS:
            with self.subTest(requires_setting=name):
                self.assertFalse(self.manifest.actions[name].requires_setting)
        for name in _ITEM_ACTIONS:
            with self.subTest(item_action=name):
                self.assertEqual(self.manifest.actions[name].scope, "item")

    def test_run_has_again_label_and_undo_accept_offer_after_followups(self) -> None:
        self.assertEqual(self.manifest.actions["run"].again_label, "Find lyrics again")
        self.assertIn("sync", self.manifest.actions["undo"].offered_on)
        self.assertIn("words", self.manifest.actions["undo"].offered_on)
        self.assertIn("undo", self.manifest.actions["undo"].offered_on)
        self.assertIn("sync", self.manifest.actions["accept"].offered_on)
        self.assertIn("words", self.manifest.actions["accept"].offered_on)
        self.assertIn("undo", self.manifest.actions["accept"].offered_on)

    def test_sync_and_words_surface_low_confidence_and_not_sung_as_look(self) -> None:
        for action in ("sync", "words"):
            with self.subTest(action=action):
                action_def = self.manifest.actions[action]
                self.assertIn("look", action_def.summary.sums)
                self.assertIsNotNone(action_def.tracks)
                assert action_def.tracks is not None
                self.assertEqual(
                    action_def.tracks.outcomes["not sung: left untimed"], "look"
                )
                self.assertIn(
                    "skip: untimed .lrc (fetch lyrics first)",
                    action_def.tracks.outcomes,
                )

    def test_secrets_declare_genius_and_musicbrainz_in_config_toml(self) -> None:
        secrets = {secret.id: secret for secret in self.manifest.secrets}
        self.assertEqual(set(secrets), {"genius_access_token", "musicbrainz_contact"})
        genius = secrets["genius_access_token"]
        self.assertEqual(genius.target, "~/.config/lyricsmith/config.toml")
        self.assertEqual(genius.format, "toml_key")
        self.assertEqual((genius.section, genius.key), ("genius", "access_token"))
        mb = secrets["musicbrainz_contact"]
        self.assertEqual(mb.target, "~/.config/lyricsmith/config.toml")
        self.assertEqual(mb.format, "toml_key")
        self.assertEqual((mb.section, mb.key), ("musicbrainz", "contact"))

    def test_settings_declare_library_and_auto_tag_refresh(self) -> None:
        settings = {setting.key: setting for setting in self.manifest.settings}
        expected = {
            "library_path",
            "auto_tag_refresh",
            "tag_refresh_script",
            "no_genius",
            "no_netease",
            "no_bandcamp",
            "no_youtube_music",
            "no_tekstowo",
            "only_providers",
            "no_lyrics_genres",
            "refetch_untimed",
            "refetch_implausible",
            "fresh",
            "album_lang",
            "offline",
            "sync_python",
            "whisper_cli",
            "sync_overwrite",
            "sync_by_hand_list",
            "sync_heard_dir",
            "whisper_model",
            "transcribe_language",
            "transcribe_vocals",
            "rescan_days",
            "rescan_kinds",
            "rescan_ignore_history",
            "rescan_dry_run",
        }
        self.assertEqual(set(settings), expected)
        self.assertEqual(settings["library_path"].kind, "folder")
        self.assertEqual(
            settings["library_path"].default_hint, library_walk.DEFAULT_LIBRARY
        )
        self.assertEqual(settings["auto_tag_refresh"].kind, "switch")
        self.assertEqual(settings["rescan_days"].kind, "number")
        self.assertEqual(settings["rescan_kinds"].kind, "choice")
        self.assertEqual(
            settings["whisper_model"].choices,
            ("ggml-large-v3-turbo.bin", "ggml-large-v3.bin"),
        )

    def test_global_action_summary_patterns_render(self) -> None:
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest, "doctor: 8 ok · 1 warn · 0 fail", 0, action="doctor"
            ),
            "8 ok, 1 warning, 0 failures",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest,
                "rescan: 2 synced · 1 unsynced · 4 missing · 9 skipped · 2 errors",
                0,
                action="rescan",
            ),
            "3 got lyrics, 4 still missing, 9 skipped, 2 errors",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest, "models: 3 ready · 0 failed", 0, action="setup-models"
            ),
            "3 models ready, 0 failed",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest,
                "sweep: 4 done · 1 errors · 2 left",
                0,
                action="sweep",
            ),
            "4 done, 1 error, 0 offline, 2 albums left",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest,
                "sweep: 4 done · 0 errors · 3 offline · 2 left",
                0,
                action="sweep",
            ),
            "4 done, 0 errors, 3 offline, 2 albums left",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest,
                "survey: 5 albums · 3 to visit",
                0,
                action="sweep-survey",
            ),
            "5 albums, 3 to visit",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest,
                "survey: 5 albums · 3 to visit · truncated",
                0,
                action="sweep-survey",
            ),
            "5 albums, 3 to visit",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest,
                "sweep: 4 done · 0 errors · 2 left · truncated",
                0,
                action="sweep",
            ),
            "4 done, 0 errors, 0 offline, 2 albums left",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest, "finished; albums left: 0", 0, action="sweep"
            ),
            "0 done, 0 errors, 0 offline, 0 albums left",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest,
                "triage: 2 albums · 1 low confidence · 2 not sung · 3 flagged · 1 errors",
                0,
                action="triage",
            ),
            "1 low confidence, 2 not sung, 3 flagged, 1 error, 0 unreadable across 2 albums",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest,
                "triage: 2 albums · 1 low confidence · 0 not sung · 0 flagged · 0 errors · 3 unreadable",
                0,
                action="triage",
            ),
            "1 low confidence, 0 not sung, 0 flagged, 0 errors, 3 unreadable across 2 albums",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest,
                "lyricsmith album accept: /Music/A has no run",
                0,
                action="accept",
            ),
            "0 runs accepted, 0 at risk, 0 errors",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest,
                "lyricsmith album accept: /Music/A has no run",
                0,
                action="accept-preview",
            ),
            "0 runs to accept, 0 at risk, 0 errors",
        )
        self.assertEqual(
            dk_manifest.render_summary(
                self.manifest,
                "lyricsmith album prune: no run folders under /Music/A",
                0,
                action="prune",
            ),
            "0 pruned, 0 kept, 0 errors",
        )

    def test_path_settings_use_native_file_and_folder_kinds(self) -> None:
        settings = {setting.key: setting for setting in self.manifest.settings}
        for key in (
            "tag_refresh_script",
            "sync_python",
            "whisper_cli",
            "sync_by_hand_list",
        ):
            with self.subTest(setting=key):
                self.assertEqual(settings[key].kind, "file")
        self.assertEqual(settings["sync_heard_dir"].kind, "folder")


class WordTimesTest(unittest.TestCase):
    """The Word times button: sync with ``--word-times``, on an album already timed too."""

    def setUp(self) -> None:
        self.manifest = dk_manifest.load_manifest(dock.MANIFEST)
        self.words = self.manifest.actions["words"]

    def argv(self, action: str) -> list[str]:
        """*action*'s command for an invented album."""
        return dk_argv.action_argv(
            self.manifest.actions[action], _DOCK_DIR, _ALBUM, _PYTHONS
        )

    def test_it_runs_sync_with_word_times_in_syncs_interpreter(self) -> None:
        self.assertEqual(
            self.argv("words"),
            [
                "python-sync",
                str(_DOCK_DIR / "dock.py"),
                "--dispatch",
                "words",
                "--item",
                str(_ALBUM),
            ],
        )

    def test_only_the_option_sets_it_apart_from_sync_timing(self) -> None:
        argv = self.argv("words")
        argv[argv.index("words")] = "sync"
        self.assertEqual(argv, self.argv("sync"))

    def test_it_is_always_offered_on_all_item_actions(self) -> None:
        # Sync timing's own rule grays it on an album already timed; this one has none.
        # Offered on every item action via "*", so follow-ups never dead-end a row.
        self.assertEqual(set(self.words.offered_on), set(_ITEM_ACTIONS))
        self.assertIsNone(self.words.offer_when)

    def test_it_asks_nothing_first(self) -> None:
        self.assertIsNone(self.words.confirm)

    def test_a_long_line_that_is_no_count_line_is_refused_at_once(self) -> None:
        # Were the pattern's general label to take a named count too, each item would
        # match two ways, and each one more would double the time.
        for item in ("timed 1, ", "word times added 1, "):
            line = item * _REPEATED_ITEMS + "!"
            with self.subTest(item=item):
                started = time.process_time()
                self.assertIsNone(self.words.summary.pattern.search(line))
                spent = time.process_time() - started
                self.assertLess(spent, _MAX_MATCH_CPU_SECONDS)


class CoverTest(unittest.TestCase):
    """The window looks for an album's cover by its usual file names, then embedded."""

    def test_the_cover_names_the_usual_files_then_the_embedded_picture(self) -> None:
        app = dk_manifest.load_manifest(dock.MANIFEST).app
        assert app is not None  # narrows: the manifest names one
        cover = app.cover
        assert cover is not None, "the manifest names no cover"
        self.assertEqual(cover.files, _COVER_FILES)
        self.assertTrue(cover.embedded)


def _type_check_dirs(project: Path, target: Path) -> set[Path]:
    """Return mypy search dirs for *target*: explicit ``mypy_path`` or derived."""
    with (project / "pyproject.toml").open("rb") as stream:
        raw = tomllib.load(stream).get("tool", {}).get("mypy", {}).get("mypy_path")
    if isinstance(raw, list):
        return {
            Path(entry.replace("$MYPY_CONFIG_FILE_DIR", str(project))).resolve()
            for entry in raw
        }
    gate = next(
        (
            ancestor / "utilities" / "python_gate" / "python_gate.py"
            for ancestor in project.resolve().parents[:4]
            if (ancestor / "utilities" / "python_gate" / "python_gate.py").is_file()
        ),
        None,
    )
    assert gate is not None, "no mypy_path declared and utilities/python_gate not found"
    mod_spec = importlib.util.spec_from_file_location("_pg_mypypath", gate)
    assert mod_spec is not None and mod_spec.loader is not None
    module = importlib.util.module_from_spec(mod_spec)
    sys.modules[mod_spec.name] = module
    try:
        mod_spec.loader.exec_module(module)
    finally:
        sys.modules.pop(mod_spec.name, None)
    return {Path(entry).resolve() for entry in module.resolve_mypy_paths(target, ())}


class SharedLibrariesTest(unittest.TestCase):
    """The project's manifest names the kit and the libraries it needs beside the others."""

    def test_the_kit_and_its_app_install_libraries_are_shared_libraries(self) -> None:
        names = {folder.name for folder in lyricsmith_project.shared_library_folders()}
        self.assertLessEqual({"dock_kit", "atomic_write", *_APP_LIBRARIES}, names)

    def test_the_dock_folder_and_the_app_libraries_are_type_checked(self) -> None:
        # The project's pyproject.toml at the repository root.
        dirs = _type_check_dirs(_PROJECT, _DOCK_DIR)
        self.assertIn(_DOCK_DIR.resolve(), dirs)
        named = {entry.name for entry in dirs}
        self.assertLessEqual(set(_APP_LIBRARIES) - {"swift_gate"}, named)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
