"""Tests for `ak_manifest_fields` and `ak_exit`.

Covers strict JSON field validation, numeric/path guards, exit-code constants,
report-write error wrapping, stream quieting, and `report_exit` precedence rules.
"""

from __future__ import annotations

import io
import math
import os
import sys
import tempfile
import unittest
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_errors  # noqa: E402 - import follows the sys.path bootstrap above
import ak_exit  # noqa: E402 - import follows the sys.path bootstrap above
import ak_manifest_fields as mf  # noqa: E402 - import follows the sys.path bootstrap above


class _SampleKind(StrEnum):
    """Minimal StrEnum for `member` reader tests."""

    ALPHA = "alpha"
    BETA = "beta"


@dataclass(frozen=True)
class _FakeReport:
    """In-memory `FinishedReport` stand-in."""

    record_error: str | None = None
    interrupted: bool = False
    has_errors: bool = False


class ManifestFieldsTest(unittest.TestCase):
    """`Fields` and scalar/path readers accept valid JSON and refuse malformed input."""

    def test_malformed_builds_manifest_schema_error(self) -> None:
        err = mf.malformed("run.id", "a string")
        self.assertIsInstance(err, ak_errors.ManifestSchemaError)
        self.assertEqual(str(err), "malformed manifest: run.id is not a string")

    def test_fields_init_requires_dict(self) -> None:
        bad_values: tuple[object, ...] = ([], "text", 42, None)
        for bad in bad_values:
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(
                    ak_errors.ManifestSchemaError, "root is not an object"
                ):
                    mf.Fields(bad, "root")

    def test_fields_at_has_and_value(self) -> None:
        fields = mf.Fields({"a": 1, "b": None}, "entry")
        self.assertEqual(fields.at("a"), "entry.a")
        self.assertTrue(fields.has("a"))
        self.assertFalse(fields.has("missing"))
        self.assertEqual(fields.value("a"), 1)
        with self.assertRaisesRegex(
            ak_errors.ManifestSchemaError, "entry.missing is not present"
        ):
            fields.value("missing")

    def test_fields_text_number_and_flag(self) -> None:
        fields = mf.Fields({"s": "ok", "n": 7, "b": True, "bad_b": 1}, "row")
        self.assertEqual(fields.text("s"), "ok")
        self.assertEqual(fields.number("n"), 7)
        self.assertTrue(fields.flag("b"))
        with self.assertRaisesRegex(
            ak_errors.ManifestSchemaError, "row.n is not a string"
        ):
            fields.text("n")
        with self.assertRaisesRegex(
            ak_errors.ManifestSchemaError, "row.b is not an integer"
        ):
            fields.number("b")
        with self.assertRaisesRegex(
            ak_errors.ManifestSchemaError, "row.bad_b is not true or false"
        ):
            fields.flag("bad_b")

    def test_fields_optional_and_later(self) -> None:
        fields = mf.Fields({"present": "hi", "empty": None}, "item")
        self.assertEqual(fields.optional("present", mf.text_value), "hi")
        self.assertIsNone(fields.optional("empty", mf.text_value))
        with self.assertRaisesRegex(
            ak_errors.ManifestSchemaError, "item.absent is not present"
        ):
            fields.optional("absent", mf.text_value)
        self.assertEqual(fields.later("present", mf.text_value), "hi")
        self.assertIsNone(fields.later("empty", mf.text_value))
        self.assertIsNone(fields.later("absent", mf.text_value))

    def test_fields_each_reads_list_and_refuses_non_list(self) -> None:
        fields = mf.Fields(
            {"nums": [1, 2, 3], "bad_list": "nope", "bad_el": [1, "x"]}, "m"
        )
        self.assertEqual(fields.each("nums", mf.number_value), (1, 2, 3))
        with self.assertRaisesRegex(
            ak_errors.ManifestSchemaError, "m.bad_list is not a list"
        ):
            fields.each("bad_list", mf.number_value)
        with self.assertRaisesRegex(
            ak_errors.ManifestSchemaError, r"m\.bad_el\[1\] is not an integer"
        ):
            fields.each("bad_el", mf.number_value)

    def test_real_value_accepts_finite_numbers_and_refuses_rest(self) -> None:
        self.assertEqual(mf.real_value(3, "x"), 3.0)
        self.assertEqual(mf.real_value(1.5, "x"), 1.5)
        for bad in (True, False, "1.5", None):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(
                    ak_errors.ManifestSchemaError, "x is not a number"
                ):
                    mf.real_value(bad, "x")
        for non_finite in (math.nan, math.inf, -math.inf, 10**400):
            with self.subTest(non_finite=non_finite):
                with self.assertRaisesRegex(
                    ak_errors.ManifestSchemaError, "x is not a finite number"
                ):
                    mf.real_value(non_finite, "x")

    def test_member_reads_strenum_and_refuses_unknown(self) -> None:
        read = mf.member(_SampleKind)
        self.assertIs(read("alpha", "k"), _SampleKind.ALPHA)
        with self.assertRaisesRegex(
            ak_errors.ManifestSchemaError, "k is not a _SampleKind"
        ):
            read("gamma", "k")
        with self.assertRaisesRegex(ak_errors.ManifestSchemaError, "k is not a string"):
            read(123, "k")

    def test_relative_path_and_file_name(self) -> None:
        self.assertEqual(mf.relative_path("01.mp3", "p"), "01.mp3")
        self.assertEqual(mf.relative_path("disc1/01.mp3", "p"), "disc1/01.mp3")
        for bad in (
            "/abs.mp3",
            "../up.mp3",
            "a/../b.mp3",
            "",
            ".",
            "./a.mp3",
            "a//b",
            "a\x00b",
        ):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(
                    ak_errors.ManifestSchemaError, "relative path inside its folder"
                ):
                    mf.relative_path(bad, "p")
        self.assertEqual(mf.file_name("01.mp3", "f"), "01.mp3")
        with self.assertRaisesRegex(
            ak_errors.ManifestSchemaError, "f is not a plain file name"
        ):
            mf.file_name("disc1/01.mp3", "f")


class ExitCodesAndStreamsTest(unittest.TestCase):
    """Exit constants, `report_writes`, `last_notice`, and stream quieting."""

    def test_exit_code_constants(self) -> None:
        self.assertEqual(ak_exit.EXIT_OK, 0)
        self.assertEqual(ak_exit.EXIT_TRACK_ERRORS, 1)
        self.assertEqual(ak_exit.EXIT_CANNOT_RUN, 2)
        self.assertEqual(ak_exit.EXIT_RECORD_NOT_WRITTEN, 3)
        self.assertEqual(ak_exit.EXIT_INTERRUPTED, 130)

    def test_report_not_written_formats_cause(self) -> None:
        cause = OSError("broken pipe")
        err = ak_exit.report_not_written(cause)
        self.assertIsInstance(err, ak_exit.ReportNotWrittenError)
        self.assertIn(ak_exit.REPORT_NOT_WRITTEN, str(err))
        self.assertIn("broken pipe", str(err))

    def test_report_writes_succeeds_and_wraps_body_or_flush_oserror(self) -> None:
        out = io.StringIO()
        err = io.StringIO()
        with (
            mock.patch.object(sys, "stdout", out),
            mock.patch.object(sys, "stderr", err),
        ):
            with ak_exit.report_writes():
                out.write("hello\n")
        self.assertEqual(out.getvalue(), "hello\n")

        with (
            mock.patch.object(sys, "stdout", None),
            mock.patch.object(sys, "stderr", err),
        ):
            with ak_exit.report_writes():
                pass

        with self.assertRaises(ak_exit.ReportNotWrittenError) as body_ctx:
            with ak_exit.report_writes():
                raise BrokenPipeError("gone")
        self.assertIsInstance(body_ctx.exception.__cause__, BrokenPipeError)

        class _FailingFlush(io.StringIO):
            def flush(self) -> None:
                raise OSError("flush failed")

        with (
            mock.patch.object(sys, "stdout", _FailingFlush()),
            mock.patch.object(sys, "stderr", io.StringIO()),
        ):
            with self.assertRaises(ak_exit.ReportNotWrittenError) as flush_ctx:
                with ak_exit.report_writes():
                    pass
        self.assertIn("flush failed", str(flush_ctx.exception))

    def test_lost_report_exit_and_last_notice(self) -> None:
        seen: list[str] = []
        err = ak_exit.report_not_written(OSError("pipe closed"))
        with (
            mock.patch.object(sys, "stdout", io.StringIO()),
            mock.patch.object(sys, "stderr", io.StringIO()),
        ):
            code = ak_exit.lost_report_exit(err, "tool", seen.append)
        self.assertEqual(code, ak_exit.EXIT_RECORD_NOT_WRITTEN)
        self.assertEqual(seen, [f"tool: {err}"])

        def _broken_notice(_line: str) -> None:
            raise OSError("stderr gone")

        with mock.patch.object(ak_exit, "quiet_failed_streams") as quiet:
            ak_exit.last_notice("ignored", _broken_notice)
        quiet.assert_called_once_with()

    def test_quiet_failed_streams_and_to_null_device(self) -> None:
        class _BrokenStream(io.StringIO):
            def flush(self) -> None:
                raise OSError("cannot flush")

        broken = _BrokenStream()
        healthy = io.StringIO()
        with (
            mock.patch.object(sys, "stdout", broken),
            mock.patch.object(sys, "stderr", healthy),
            mock.patch.object(ak_exit, "to_null_device") as to_null,
        ):
            ak_exit.quiet_failed_streams()
        to_null.assert_called_once_with(broken)

        # StringIO has no fileno: to_null_device returns quietly.
        ak_exit.to_null_device(io.StringIO())

        # Real file descriptor is redirected to os.devnull without raising.
        with tempfile.TemporaryFile("w+", encoding="utf-8") as handle:
            ak_exit.to_null_device(handle)
            handle.write("dropped\n")
            handle.flush()
            self.assertEqual(os.fstat(handle.fileno()).st_size, 0)


class ReportExitTest(unittest.TestCase):
    """`report_exit` maps report state + changed-list outcome to exit codes and notices."""

    def test_ok_and_track_errors(self) -> None:
        seen: list[str] = []
        self.assertEqual(
            ak_exit.report_exit(_FakeReport(), "tool", (None, False), seen.append),
            ak_exit.EXIT_OK,
        )
        self.assertEqual(seen, [])
        self.assertEqual(
            ak_exit.report_exit(
                _FakeReport(has_errors=True), "tool", (None, False), seen.append
            ),
            ak_exit.EXIT_TRACK_ERRORS,
        )
        self.assertEqual(seen, [])

    def test_record_error_and_interrupted(self) -> None:
        seen: list[str] = []
        code = ak_exit.report_exit(
            _FakeReport(record_error="disk full", interrupted=True, has_errors=True),
            "tool",
            (None, False),
            seen.append,
        )
        self.assertEqual(code, ak_exit.EXIT_RECORD_NOT_WRITTEN)
        self.assertEqual(seen, ["tool: disk full"])

        seen.clear()
        code = ak_exit.report_exit(
            _FakeReport(interrupted=True),
            "tool",
            (None, False),
            seen.append,
            recorded="the undone tracks",
        )
        self.assertEqual(code, ak_exit.EXIT_INTERRUPTED)
        self.assertEqual(
            seen, ["tool: interrupted; the manifest records the undone tracks"]
        )

    def test_list_error_and_late_interrupt(self) -> None:
        seen: list[str] = []
        code = ak_exit.report_exit(
            _FakeReport(has_errors=True),
            "tool",
            ("could not write --changed-list", True),
            seen.append,
        )
        self.assertEqual(code, ak_exit.EXIT_RECORD_NOT_WRITTEN)
        self.assertEqual(seen, ["tool: could not write --changed-list"])

        seen.clear()
        code = ak_exit.report_exit(_FakeReport(), "tool", (None, True), seen.append)
        self.assertEqual(code, ak_exit.EXIT_INTERRUPTED)
        self.assertEqual(seen, ["tool: interrupted"])

        seen.clear()
        code = ak_exit.report_exit(
            _FakeReport(interrupted=True), "tool", (None, True), seen.append
        )
        self.assertEqual(code, ak_exit.EXIT_INTERRUPTED)
        self.assertEqual(
            seen, ["tool: interrupted; the manifest records the tracks that finished"]
        )

    def test_record_error_outranks_late_interrupt(self) -> None:
        seen: list[str] = []
        code = ak_exit.report_exit(
            _FakeReport(record_error="disk full"),
            "tool",
            (None, True),
            seen.append,
        )
        self.assertEqual(code, ak_exit.EXIT_RECORD_NOT_WRITTEN)
        self.assertEqual(seen, ["tool: disk full", "tool: interrupted"])

    def test_relative_path_and_file_name_reject_backslashes_and_drives(self) -> None:
        for bad in (
            r"a\b.mp3",
            r"\root.mp3",
            "C:track.mp3",
            "C:/track.mp3",
            r"C:\track.mp3",
            r"\\server\share\a.mp3",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ak_errors.ManifestSchemaError):
                    mf.relative_path(bad, "track.path")
                with self.assertRaises(ak_errors.ManifestSchemaError):
                    mf.file_name(bad, "track.backup")


if __name__ == "__main__":  # pragma: no cover - direct test runner entry point
    unittest.main()
