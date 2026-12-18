"""``sweep --mode repeat-survey``'s options: required, refused, bounded, and in the help.

The survey needs ``--hearing-log`` and ``--out``, refuses every option it does not take,
and its own ``--multiple`` is refused by every other mode; a multiple under one, or one
that is not a finite number, is a usage error. Every name here is invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent)]

import sweep  # noqa: E402, F401 - import follows the sys.path bootstrap above
import hear_fixtures as hf  # noqa: E402 - import follows the sys.path bootstrap above
import repeat_fixtures as rf  # noqa: E402 - import follows the sys.path bootstrap above
import sweep_hear_report as hr  # noqa: E402 - import follows the sys.path bootstrap
import sweep_more_modes as mm  # noqa: E402 - import follows the sys.path bootstrap


class OptionsTest(rf.RepeatCase):
    """Each option the survey needs, refuses or bounds."""

    def setUp(self) -> None:
        """An empty hearing log: the options are judged before any record is read."""
        super().setUp()
        hf.log(self.log)

    def test_an_empty_log_writes_an_empty_list(self) -> None:
        result = self.survey()
        self.assertEqual(result.code, 0, result.stderr)
        self.assertEqual(self.out.read_bytes(), b"")
        self.assertIn("records read: 0", result.stdout.splitlines())

    def test_the_survey_needs_a_log_and_an_out(self) -> None:
        for missing, argv in (
            ("--hearing-log", ("--out", str(self.out))),
            ("--out", ("--hearing-log", str(self.log))),
        ):
            with self.subTest(missing=missing):
                result = self.main("--mode", "repeat-survey", *argv)
                self.assertEqual(result.code, 2)
                self.assertIn(
                    f"{missing} is required with --mode repeat-survey", result.stderr
                )

    def test_a_multiple_under_one_or_not_a_number_is_refused(self) -> None:
        for value in ("0.99", "0", "-2", "nan", "inf", "many"):
            with self.subTest(value=value):
                result = self.survey("--multiple", value)
                self.assertEqual(result.code, 2)
                self.assertIn("--multiple", result.stderr)
                self.assertFalse(self.out.exists())

    def test_every_other_option_is_refused_by_the_survey(self) -> None:
        for argv in (
            ("--seed", "1"),
            ("--strata", str(self.tmp / "strata.tsv")),
            ("--compare-model", hf.LARGE),
            ("--withheld",),
            ("--lang", "fra"),
            ("--offline",),
            ("--limit", "2"),
            ("--heard-dir", str(self.tmp)),
            ("--tracks-from", str(self.tmp / "t.txt")),
            ("--apply",),
            ("--pause-seconds", "1"),
        ):
            with self.subTest(option=argv[0]):
                result = self.survey(*argv)
                self.assertEqual(result.code, 2)
                self.assertIn(
                    f"{argv[0]} cannot be used with --mode repeat-survey",
                    result.stderr,
                )

    def test_the_multiple_is_refused_by_every_other_mode(self) -> None:
        for mode in ("survey", "run", "draw", "hear-report", "genius-check", "paste"):
            with self.subTest(mode=mode):
                result = self.main("--mode", mode, "--multiple", "2")
                self.assertEqual(result.code, 2)
                self.assertIn(
                    f"--multiple cannot be used with --mode {mode}", result.stderr
                )

    def test_the_hearing_log_and_model_stay_the_reports_too(self) -> None:
        for mode in ("survey", "draw", "genius-check"):
            with self.subTest(mode=mode):
                result = self.main("--mode", mode, "--model", hf.LARGE)
                self.assertEqual(result.code, 2)
                self.assertIn(
                    f"--model cannot be used with --mode {mode}", result.stderr
                )

    def test_a_chosen_model_is_the_one_read(self) -> None:
        result = self.survey("--model", hf.LARGE)
        self.assertEqual(result.code, 0, result.stderr)
        self.assertIn(f"model: {hf.LARGE}", result.stdout.splitlines())

    def test_the_default_model_is_the_reports(self) -> None:
        self.assertEqual(mm.MODEL["default"], hr.DEFAULT_MODEL)
        self.assertIn(f"model: {hr.DEFAULT_MODEL}", self.survey().stdout.splitlines())

    def test_the_help_names_the_mode_and_its_options(self) -> None:
        result = self.main("--help")
        self.assertEqual(result.code, 0)
        for text in ("repeat-survey:", "--multiple", "Repeat-survey ", "1.6"):
            with self.subTest(text=text):
                self.assertIn(text, result.stdout)
