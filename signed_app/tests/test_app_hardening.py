"""The signing output folder's safety, and the system tools run by absolute path.

Regression tests for the security review of the signed-app build: `sign_bundle` refuses
to sign in an output folder another user could write in or owns, since a bundle there
could be swapped between assembly and signing; and codesign, sips and iconutil run from
``/usr/bin``, never whichever copy comes first on ``PATH``, while swift and git stay PATH
lookups. Every path is under a temporary root and every name is invented.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _app_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import app_bundle  # noqa: E402 - on sys.path once _app_fixtures is imported
import app_host  # noqa: E402 - on sys.path once _app_fixtures is imported

#: The invented entry script, below the invented checkout.
_SCRIPT = "invented_tool/invented_tool.py"
_SHARED_READ_MODE = 0o755


def _another_uid() -> int:
    """A user id that is not the running user's; Windows has no POSIX uid to differ."""
    if sys.platform == "win32":  # pragma: only-on win32
        return 1
    return os.getuid() + 1


class SignOutFolderTest(unittest.TestCase):
    """L4: an output folder of another user's, or one others may write, is never signed in."""

    def setUp(self) -> None:
        self.kit = fx.make_host_kit(
            self, script=_SCRIPT, product=fx.InventedSpec().executable
        )
        self.out_dir = self.kit.home.parent / "out"
        self.out_dir.mkdir()
        self.bundle = self.out_dir / "Invented Example.app"
        self.bundle.mkdir()

    def sign(self) -> None:
        """sign_bundle on the invented bundle with the fake identity."""
        app_bundle.sign_bundle(self.kit.host, self.bundle, fx.FAKE_IDENTITY)

    def refused(self) -> str:
        """The Refused message, asserting no codesign call was made."""
        with self.assertRaises(app_bundle.Refused) as caught:
            self.sign()
        self.assertEqual(self.kit.tools.calls, [])
        self.assertNotIn(fx.FAKE_IDENTITY, str(caught.exception))
        return str(caught.exception)

    def test_a_safe_output_folder_is_signed_in(self) -> None:
        self.out_dir.chmod(_SHARED_READ_MODE)
        self.sign()
        self.assertEqual(self.kit.log[-2:], ["sign", "verify"])

    @unittest.skipIf(
        sys.platform == "win32", "POSIX directory modes do not exist on Windows"
    )
    def test_a_group_or_other_writable_output_folder_is_refused(self) -> None:
        for mode in (0o775, 0o757, 0o1777):
            self.out_dir.chmod(mode)
            with self.subTest(mode=f"{mode:04o}"):
                text = self.refused()
                self.assertIn(f"mode {mode:04o}", text)
                self.assertIn("chmod go-w", text)

    @unittest.skipIf(
        sys.platform == "win32", "POSIX ownership does not exist on Windows"
    )
    def test_an_output_folder_of_another_user_is_refused(self) -> None:
        with mock.patch.object(app_bundle.os, "getuid", return_value=_another_uid()):
            self.assertIn("belongs to another user", self.refused())

    def test_an_output_folder_that_cannot_be_checked_is_refused(self) -> None:
        self.bundle.rmdir()
        self.out_dir.rmdir()
        self.assertIn("could not check the output folder", self.refused())


class SystemToolTest(unittest.TestCase):
    """L5: the real host runs codesign, sips and iconutil from /usr/bin."""

    def test_each_system_tool_is_pinned_to_usr_bin(self) -> None:
        for name in ("codesign", "sips", "iconutil"):
            with self.subTest(tool=name):
                self.assertEqual(
                    app_host.system_tool_argv([name, "-x"]), [f"/usr/bin/{name}", "-x"]
                )

    def test_swift_git_and_absolute_paths_are_left_as_given(self) -> None:
        for argv in (
            ["swift", "build"],
            ["git", "-C", "x"],
            ["/opt/x/codesign", "-v"],
        ):
            with self.subTest(tool=argv[0]):
                self.assertEqual(app_host.system_tool_argv(argv), argv)


if __name__ == "__main__":  # pragma: no cover - direct-run entry point
    unittest.main()
