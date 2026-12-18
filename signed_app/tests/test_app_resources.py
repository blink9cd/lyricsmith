"""app_bundle.assemble's `resources`, and the bound on read_identity's git queries.

Kept beside `test_app_bundle`, whose kit it shares, because that suite is at the file
length bar. Every path is under a temporary root and every name is invented.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _app_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import app_bundle  # noqa: E402 - on sys.path once _app_fixtures is imported
import swgate_signing  # noqa: E402 - on sys.path once _app_fixtures is imported

#: The invented entry script, below the invented checkout.
_SCRIPT = "invented_tool/invented_tool.py"


class ResourcesTest(unittest.TestCase):
    """With resources each is copied under its name; with none the bundle is as before."""

    def setUp(self) -> None:
        self.bundle_info = fx.InventedSpec()
        self.kit = fx.make_host_kit(
            self, script=_SCRIPT, product=self.bundle_info.executable
        )
        root = self.kit.home.parent
        self.out_dir = root / "out"
        self.out_dir.mkdir()
        self.built = app_bundle.swift_build(
            self.kit.host,
            self.kit.host.script.parent / "app",
            root / "scratch",
            self.bundle_info.executable,
        )
        self.icon = root / "invented.icns"
        self.icon.write_bytes(b"an invented icon\n")
        self.plist = app_bundle.info_plist(self.bundle_info)

    def assemble(self, **resources: Path) -> Path:
        """Assemble the invented bundle with `resources`."""
        return app_bundle.assemble(
            self.bundle_info, self.out_dir, self.built, self.plist, resources=resources
        )

    def test_a_resource_is_copied_under_its_name(self) -> None:
        bundle = self.assemble(**{"AppIcon.icns": self.icon})
        copied = bundle / "Contents" / "Resources" / "AppIcon.icns"
        self.assertEqual(copied.read_bytes(), b"an invented icon\n")

    def test_no_resources_makes_no_resources_folder(self) -> None:
        bundle = app_bundle.assemble(
            self.bundle_info, self.out_dir, self.built, self.plist
        )
        self.assertFalse((bundle / "Contents" / "Resources").exists())

    def test_a_name_that_is_not_one_file_name_is_refused(self) -> None:
        for name in ("a/b.icns", ".", "..", ""):
            with self.subTest(name=name), self.assertRaises(app_bundle.Refused):
                self.assemble(**{name: self.icon})
        self.assertEqual(list(self.out_dir.iterdir()), [])

    def test_a_resource_that_cannot_be_copied_fails(self) -> None:
        with self.assertRaises(app_bundle.BuildFailed) as caught:
            self.assemble(**{"AppIcon.icns": self.icon.parent / "absent.icns"})
        self.assertIn("could not assemble", str(caught.exception))


class IdentityGitBoundTest(unittest.TestCase):
    """read_identity's git queries are bounded by swift_gate's one git timeout."""

    def test_every_git_query_takes_the_shared_bound(self) -> None:
        kit = fx.make_host_kit(self, script=_SCRIPT, product="invented")
        setting = kit.home / ".config" / "invented" / "signing.toml"
        setting.parent.mkdir(parents=True)
        setting.write_bytes(f'identity = "{fx.FAKE_IDENTITY}"\n'.encode())
        app_bundle.read_identity(kit.host, setting)
        self.assertTrue(kit.tools.git_timeouts)
        self.assertEqual(
            set(kit.tools.git_timeouts), {swgate_signing.GIT_TIMEOUT_SECONDS}
        )


if __name__ == "__main__":
    unittest.main()
