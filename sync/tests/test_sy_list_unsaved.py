"""A --by-hand-list that could not be saved is said, whenever a Ctrl-C lands."""

from __future__ import annotations

import signal
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_sy_word_times_changed import (  # noqa: E402 - puts src/ on the path
    DENIED,
    SLOW,
    ChangedCase,
)
import sy_by_hand as bh  # noqa: E402 - import follows the sys.path bootstrap above
import sy_heard_dir  # noqa: E402 - import follows the sys.path bootstrap above
import sy_summary  # noqa: E402 - import follows the sys.path bootstrap above


class UnsavedListTest(ChangedCase):
    """A list that could not be saved is said once, whenever a Ctrl-C lands."""

    def setUp(self) -> None:
        super().setUp()
        self.timed()
        self.list_no_words()

    def run_unsaved(self, act: Callable[[], object]) -> tuple[int, str]:
        """A re-time whose list save runs *act*, then fails; the failure is said once."""

        def fail(*_args: object) -> None:
            act()
            raise DENIED

        with mock.patch.object(bh, "write_state_file", side_effect=fail):
            code, out = self.words(SLOW, "--overwrite", *self.listing)
        said = f"--by-hand-list: could not write {self.rows}: {DENIED}\n"
        self.assertEqual(out.count(said), 1, out)
        return code, out

    def assert_in_footer(self, code: int, out: str) -> None:
        """The stopped run said it on a line of its own, after the interrupted line."""
        self.assertEqual(code, 130)
        _rows, _line, footer = out.partition("interrupted: timing stopped")
        self.assertIn("\n--by-hand-list: could not write", footer)

    def ctrl_c(self) -> None:
        """A Ctrl-C, as the terminal sends one."""
        signal.raise_signal(signal.SIGINT)

    def test_a_second_ctrl_c_during_the_save(self) -> None:
        def stop() -> None:
            raise KeyboardInterrupt

        self.landing_then(stop)
        self.assert_in_footer(*self.run_unsaved(self.ctrl_c))

    def test_a_first_ctrl_c_during_the_save(self) -> None:
        self.assert_in_footer(*self.run_unsaved(self.ctrl_c))

    def test_a_ctrl_c_between_the_save_and_the_row(self) -> None:
        real = sy_heard_dir.Kept.record

        def record(*args: Any) -> object:
            result = real(*args)
            self.ctrl_c()
            return result

        with mock.patch.object(sy_heard_dir.Kept, "record", record):
            self.assert_in_footer(*self.run_unsaved(lambda: None))

    def test_a_ctrl_c_after_its_row_printed_does_not_say_it_again(self) -> None:
        def stop(*_args: object) -> str:
            raise KeyboardInterrupt

        with mock.patch.object(sy_summary, "progress_line", stop):
            with mock.patch.object(bh, "write_state_file", side_effect=DENIED):
                argv = ("--overwrite", "--progress-lines", *self.listing)
                code, out = self.words(SLOW, *argv)
        self.assertEqual((code, out.count("could not write")), (130, 1), out)

    def test_a_run_that_was_not_stopped_says_it_beneath_the_row(self) -> None:
        code, out = self.run_unsaved(lambda: None)
        self.assertEqual(code, 1)
        self.assertIn("    --by-hand-list: could not write", out)
