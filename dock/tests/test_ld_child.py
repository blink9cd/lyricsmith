"""Unit tests for ``ld_child`` capture buffers, stream pumping, and child budgets."""

from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path

_DOCK_DIR = Path(__file__).resolve().parents[1]
if str(_DOCK_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR / "src"))

import ld_child  # noqa: E402 - sibling src/ inserted above


class _BrokenSink(io.StringIO):
    """A sink that raises ``OSError`` on write to exercise fallback draining."""

    def write(self, _s: str) -> int:
        raise OSError("broken pipe")


class CaptureBufferTest(unittest.TestCase):
    """Bounded head+tail capture with lock-protected snapshots and truncation marker."""

    def test_within_limit_preserves_all_lines_without_marker(self) -> None:
        buf = ld_child._CaptureBuffer(max_head=2, max_tail=2)
        for i in range(4):
            buf.append(f"line-{i}")
        self.assertEqual(buf.snapshot(), ["line-0", "line-1", "line-2", "line-3"])

    def test_exceeding_limit_inserts_truncation_marker_between_head_and_tail(
        self,
    ) -> None:
        buf = ld_child._CaptureBuffer(max_head=2, max_tail=2)
        for i in range(6):
            buf.append(f"line-{i}")
        self.assertEqual(
            buf.snapshot(),
            ["line-0", "line-1", ld_child.TRUNCATION_MARKER, "line-4", "line-5"],
        )


class PumpStreamTest(unittest.TestCase):
    """``_pump_stream`` echoes to sink, handles broken sinks, and closes pipe."""

    def test_pumps_lines_and_handles_broken_sink(self) -> None:
        pipe = io.StringIO("alpha\nbeta\ngamma\n")
        sink = io.StringIO()
        buf = ld_child._CaptureBuffer(max_head=1, max_tail=1)
        ld_child._pump_stream(pipe, sink, buf)
        self.assertTrue(pipe.closed)
        self.assertEqual(sink.getvalue(), "alpha\nbeta\ngamma\n")
        self.assertEqual(buf.snapshot(), ["alpha", ld_child.TRUNCATION_MARKER, "gamma"])

        pipe2 = io.StringIO("one\ntwo\n")
        buf2 = ld_child._CaptureBuffer(max_head=5, max_tail=5)
        ld_child._pump_stream(pipe2, _BrokenSink(), buf2)
        self.assertTrue(pipe2.closed)
        self.assertEqual(buf2.snapshot(), ["one", "two"])


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
