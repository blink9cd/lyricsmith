"""Tests for ak_sweep_ledger: atomic JSONL ledger I/O and generic field readers.

Every file is created inside a temporary directory per test; no test touches real user
state folders or files outside its own temporary root.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
import sys
import tempfile
import unittest
from enum import StrEnum
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parent / "src")]

import ak_files  # noqa: E402 - import follows the sys.path bootstrap above
import ak_layout  # noqa: E402 - import follows the sys.path bootstrap above
import ak_sweep_ledger  # noqa: E402 - import follows the sys.path bootstrap above

#: Sample tool layout for ledger path-compatibility checks.
_SAMPLE_LAYOUT = ak_layout.ToolLayout(
    tool_name="sample_tool",
    run_folder_name=".sample_tool",
    is_track_name=lambda name: name.lower().endswith(".mp3"),
)

#: Sample tool layout for a second consumer tool.
_OTHER_LAYOUT = ak_layout.ToolLayout(
    tool_name="other_tool",
    run_folder_name=".other_tool",
    is_track_name=lambda name: name.lower().endswith(".flac"),
)


class _SampleStatus(StrEnum):
    """Sample StrEnum for `ak_sweep_ledger.member` tests."""

    OK = "ok"
    FAIL = "fail"


class TestLedgerPath(unittest.TestCase):
    """Behavior of `ak_sweep_ledger.ledger_path`."""

    def test_matches_sha256_path_format(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp) / "music"
            library.mkdir()
            state = Path(tmp) / "xdg_state"
            environ = {"XDG_STATE_HOME": str(state)}

            expected_digest = hashlib.sha256(
                os.fsencode(os.path.realpath(library))
            ).hexdigest()[:16]
            expected = (
                state / "sample_tool" / "sweep" / f"ledger-{expected_digest}.jsonl"
            )
            self.assertEqual(
                ak_sweep_ledger.ledger_path(library, _SAMPLE_LAYOUT, environ),
                expected,
            )

    def test_symlink_and_different_tool_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp) / "music"
            library.mkdir()
            alias = Path(tmp) / "music-link"
            alias.symlink_to(library)
            environ = {"HOME": tmp}

            by_real = ak_sweep_ledger.ledger_path(library, _OTHER_LAYOUT, environ)
            by_link = ak_sweep_ledger.ledger_path(alias, _OTHER_LAYOUT, environ)
            self.assertEqual(by_real, by_link)
            self.assertEqual(
                by_real.parent,
                Path(tmp) / ".local" / "state" / "other_tool" / "sweep",
            )

    def test_ledger_path_handles_symlink_loop_without_runtime_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            loop = Path(tmp) / "loop"
            os.symlink(loop, loop)
            path = ak_sweep_ledger.ledger_path(loop, _SAMPLE_LAYOUT, {"HOME": tmp})
            self.assertEqual(path.parent.name, "sweep")


class TestReadUnlinkedAndLedgerBytes(unittest.TestCase):
    """Behavior of `read_unlinked` and `ledger_bytes`."""

    def test_read_unlinked_reads_regular_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "ledger.jsonl"
            target.write_bytes(b"abc\n")
            self.assertEqual(ak_sweep_ledger.read_unlinked(target, 10), b"abc\n")

    def test_read_unlinked_refuses_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real.jsonl"
            real.write_bytes(b"abc\n")
            link = Path(tmp) / "link.jsonl"
            link.symlink_to(real)
            with self.assertRaisesRegex(
                ak_files.NotRegularFileError, "link.jsonl is a symbolic link"
            ):
                ak_sweep_ledger.read_unlinked(link, 10)

    def test_read_unlinked_converts_eloop_on_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real.jsonl"
            real.write_bytes(b"abc\n")
            link = Path(tmp) / "link.jsonl"
            link.symlink_to(real)
            with mock.patch.object(
                ak_sweep_ledger,
                "read_regular",
                side_effect=OSError(errno.ELOOP, "Too many levels of symbolic links"),
            ):
                with self.assertRaisesRegex(
                    ak_files.NotRegularFileError, "link.jsonl is a symbolic link"
                ):
                    ak_sweep_ledger.read_unlinked(link, 10)

    def test_read_unlinked_preserves_eloop_when_not_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "regular.jsonl"
            target.write_bytes(b"abc\n")
            with mock.patch.object(
                ak_sweep_ledger,
                "read_regular",
                side_effect=OSError(errno.ELOOP, "Too many levels of symbolic links"),
            ):
                with self.assertRaises(OSError) as ctx:
                    ak_sweep_ledger.read_unlinked(target, 10)
            self.assertNotIsInstance(ctx.exception, ak_files.NotRegularFileError)
            self.assertEqual(ctx.exception.errno, errno.ELOOP)

    def test_ledger_bytes_missing_and_not_a_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "none.jsonl"
            self.assertEqual(ak_sweep_ledger.ledger_bytes(missing), b"")

            blocker = Path(tmp) / "file"
            blocker.write_bytes(b"x")
            self.assertEqual(
                ak_sweep_ledger.ledger_bytes(blocker / "ledger.jsonl"), b""
            )

    def test_ledger_bytes_refuses_file_over_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "big.jsonl"
            target.write_bytes(b"0123456789")
            with mock.patch.object(ak_sweep_ledger, "MAX_LEDGER_BYTES", 5):
                with self.assertRaisesRegex(
                    ak_sweep_ledger.LedgerTooLargeError,
                    "big.jsonl is more than 5 bytes",
                ):
                    ak_sweep_ledger.ledger_bytes(target)


class TestAppendAndReadJsonl(unittest.TestCase):
    """Behavior of `append_line`, `append_line_unless_last`, and `read_jsonl`."""

    def test_append_line_creates_folders_and_appends_with_newline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "state" / "ledger.jsonl"
            ak_sweep_ledger.append_line(ledger, '{"a": 1}')
            self.assertEqual(ledger.read_bytes(), b'{"a": 1}\n')
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(ledger.parent.stat().st_mode), 0o700)
                self.assertEqual(stat.S_IMODE(ledger.stat().st_mode) & 0o077, 0)

            # Write a file without a trailing newline, then append another line.
            ledger.write_bytes(b'{"a": 1}')
            ak_sweep_ledger.append_line(ledger, '{"a": 2}')
            self.assertEqual(ledger.read_bytes(), b'{"a": 1}\n{"a": 2}\n')

    def test_append_line_unless_last_deduplicates_only_matching_last_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.jsonl"
            ak_sweep_ledger.append_line_unless_last(ledger, '{"a": 1}')
            ak_sweep_ledger.append_line_unless_last(ledger, '{"a": 1}')
            self.assertEqual(ledger.read_bytes(), b'{"a": 1}\n')

            ak_sweep_ledger.append_line_unless_last(ledger, '{"a": 2}')
            self.assertEqual(ledger.read_bytes(), b'{"a": 1}\n{"a": 2}\n')

    def test_read_jsonl_missing_valid_blank_bad_utf8_and_parse_errors(self) -> None:
        def parse_obj(line: str) -> dict[str, object]:
            try:
                doc = json.loads(line)
            except ValueError as error:
                raise ak_sweep_ledger.LedgerLineError("not JSON") from error
            if not isinstance(doc, dict):
                raise ak_sweep_ledger.LedgerLineError("not object")
            return doc

        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.jsonl"
            self.assertEqual(ak_sweep_ledger.read_jsonl(missing, parse_obj), ((), ()))

            ledger = Path(tmp) / "ledger.jsonl"
            ledger.write_bytes(b'{"k": 1}\n   \n\xff\xfe\nnot-json\n[1, 2]\n{"k": 2}\n')
            records, problems = ak_sweep_ledger.read_jsonl(ledger, parse_obj)
            self.assertEqual(records, ({"k": 1}, {"k": 2}))
            self.assertEqual(
                problems,
                (
                    "line 3: not UTF-8",
                    "line 4: not JSON",
                    "line 5: not object",
                ),
            )


class TestFieldReaders(unittest.TestCase):
    """Behavior of `field`, `optional`, `member`, and `count`."""

    def test_field_valid_and_rejects_wrong_type_or_bool_for_int(self) -> None:
        doc: dict[str, object] = {"name": "a", "num": 3, "flag": True}
        self.assertEqual(ak_sweep_ledger.field(doc, "name", str), "a")
        self.assertEqual(ak_sweep_ledger.field(doc, "num", int), 3)
        self.assertIs(ak_sweep_ledger.field(doc, "flag", bool), True)

        with self.assertRaisesRegex(
            ak_sweep_ledger.LedgerLineError, "missing is not str"
        ):
            ak_sweep_ledger.field(doc, "missing", str)
        with self.assertRaisesRegex(ak_sweep_ledger.LedgerLineError, "flag is not int"):
            ak_sweep_ledger.field(doc, "flag", int)
        with self.assertRaisesRegex(ak_sweep_ledger.LedgerLineError, "name is not int"):
            ak_sweep_ledger.field(doc, "name", int)

    def test_optional_handles_absent_none_valid_and_invalid(self) -> None:
        doc: dict[str, object] = {"present": "x", "empty": None, "bad": 5}
        self.assertIsNone(ak_sweep_ledger.optional(doc, "absent", str))
        self.assertIsNone(ak_sweep_ledger.optional(doc, "empty", str))
        self.assertEqual(ak_sweep_ledger.optional(doc, "present", str), "x")
        with self.assertRaisesRegex(ak_sweep_ledger.LedgerLineError, "bad is not str"):
            ak_sweep_ledger.optional(doc, "bad", str)

    def test_member_valid_and_unknown(self) -> None:
        self.assertIs(ak_sweep_ledger.member("ok", _SampleStatus), _SampleStatus.OK)
        with self.assertRaisesRegex(
            ak_sweep_ledger.LedgerLineError, "unknown value 'nope'"
        ):
            ak_sweep_ledger.member("nope", _SampleStatus)

    def test_count_valid_and_rejects_negative_or_bool(self) -> None:
        doc: dict[str, object] = {"zero": 0, "five": 5, "neg": -1, "flag": False}
        self.assertEqual(ak_sweep_ledger.count(doc, "zero"), 0)
        self.assertEqual(ak_sweep_ledger.count(doc, "five"), 5)
        with self.assertRaisesRegex(ak_sweep_ledger.LedgerLineError, "neg is below 0"):
            ak_sweep_ledger.count(doc, "neg")
        with self.assertRaisesRegex(ak_sweep_ledger.LedgerLineError, "flag is not int"):
            ak_sweep_ledger.count(doc, "flag")

    def test_append_line_unless_last_checks_line_boundary_and_rejects_newline(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.jsonl"
            ak_sweep_ledger.append_line(ledger, "prefix-tail")
            with mock.patch.object(
                ak_sweep_ledger, "ledger_bytes", wraps=ak_sweep_ledger.ledger_bytes
            ) as spy:
                ak_sweep_ledger.append_line_unless_last(ledger, "tail")
            self.assertEqual(spy.call_count, 1)
            self.assertEqual(ledger.read_bytes(), b"prefix-tail\ntail\n")
            ak_sweep_ledger.append_line_unless_last(ledger, "tail")
            self.assertEqual(ledger.read_bytes(), b"prefix-tail\ntail\n")
            with self.assertRaises(ValueError):
                ak_sweep_ledger.append_line(ledger, "a\nb")
            with self.assertRaises(ValueError):
                ak_sweep_ledger.append_line_unless_last(ledger, "a\nb")

    def test_field_float_rejects_non_finite_values(self) -> None:
        doc: dict[str, object] = {
            "ok": 1.5,
            "nan": float("nan"),
            "inf": float("inf"),
            "ninf": float("-inf"),
        }
        self.assertEqual(ak_sweep_ledger.field(doc, "ok", float), 1.5)
        for key in ("nan", "inf", "ninf"):
            with self.subTest(key=key):
                with self.assertRaises(ak_sweep_ledger.LedgerLineError):
                    ak_sweep_ledger.field(doc, key, float)


if __name__ == "__main__":  # pragma: no cover - direct unittest invocation
    unittest.main()
