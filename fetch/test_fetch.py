"""Tests for `lyricsmith fetch`."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch  # noqa: E402
import lyrics_model  # noqa: E402


class FetchCliTest(unittest.TestCase):
    def test_timed_lyrics_prints_lrc_json_and_exits_0(self) -> None:
        synced = lyrics_model.SyncedLyrics(
            lines=(lyrics_model.SyncedLine(ms=1500, text="Hello world"),)
        )
        result = lyrics_model.FetchResult(
            lyrics=synced,
            source=lyrics_model.Source.LRCLIB,
            query=lyrics_model.TrackQuery("Band", "Song"),
            attempts=(),
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fetch.main(
                [
                    "--artist",
                    "Band",
                    "--title",
                    "Song",
                    "--album",
                    "LP",
                    "--duration",
                    "210",
                ],
                fetcher=lambda _q, _t, _n: result,
            )
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["kind"], "timed")
        self.assertEqual(data["source"], "Lrclib")
        self.assertIn("[00:01.500]Hello world", data["text"])

    def test_plain_lyrics_prints_untimed_json_and_exits_0(self) -> None:
        plain = lyrics_model.PlainLyrics(text="Line one\nLine two")
        result = lyrics_model.FetchResult(
            lyrics=plain,
            source=lyrics_model.Source.GENIUS,
            query=lyrics_model.TrackQuery("Band", "Song"),
            attempts=(),
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fetch.main(
                ["--artist", "Band", "--title", "Song"],
                fetcher=lambda _q, _t, _n: result,
            )
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["kind"], "untimed")
        self.assertEqual(data["text"], "Line one\nLine two")

    def test_missing_lyrics_prints_none_and_exits_1(self) -> None:
        result = lyrics_model.FetchResult(
            lyrics=None,
            source=None,
            query=lyrics_model.TrackQuery("Band", "Song"),
            attempts=(
                lyrics_model.ProviderAttempt(
                    key=lyrics_model.ProviderKey(
                        lyrics_model.Source.LRCLIB, lyrics_model.LyricsKind.SYNCED
                    ),
                    query_stripped=False,
                    outcome=lyrics_model.AttemptOutcome.EMPTY,
                    detail="not found",
                ),
            ),
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fetch.main(
                ["--artist", "Band", "--title", "Song"],
                fetcher=lambda _q, _t, _n: result,
            )
        self.assertEqual(code, 1)
        self.assertEqual(
            json.loads(out.getvalue()),
            {"kind": "none", "source": None, "text": None},
        )

    def test_all_providers_failed_prints_error_and_exits_3(self) -> None:
        result = lyrics_model.FetchResult(
            lyrics=None,
            source=None,
            query=lyrics_model.TrackQuery("Band", "Song"),
            attempts=(
                lyrics_model.ProviderAttempt(
                    key=lyrics_model.ProviderKey(
                        lyrics_model.Source.LRCLIB, lyrics_model.LyricsKind.SYNCED
                    ),
                    query_stripped=False,
                    outcome=lyrics_model.AttemptOutcome.TIMEOUT,
                    detail="timed out",
                ),
                lyrics_model.ProviderAttempt(
                    key=lyrics_model.ProviderKey(
                        lyrics_model.Source.NETEASE, lyrics_model.LyricsKind.SYNCED
                    ),
                    query_stripped=False,
                    outcome=lyrics_model.AttemptOutcome.ERROR,
                    detail="503",
                ),
            ),
        )
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = fetch.main(
                ["--artist", "Band", "--title", "Song"],
                fetcher=lambda _q, _t, _n: result,
            )
        self.assertEqual(code, fetch.EXIT_PROVIDER_ERROR)
        self.assertEqual(code, 3)
        self.assertEqual(
            json.loads(out.getvalue()),
            {"kind": "error", "source": None, "text": None},
        )
        self.assertIn("ERROR:", err.getvalue())

    def test_no_netease_opt_out_wires_through_cli_and_provider_table(self) -> None:
        seen_netease: list[bool] = []
        empty = lyrics_model.FetchResult(
            lyrics=None,
            source=None,
            query=lyrics_model.TrackQuery("Band", "Song"),
            attempts=(),
        )

        def record(
            _q: lyrics_model.TrackQuery, _t: float, include_netease: bool
        ) -> lyrics_model.FetchResult:
            seen_netease.append(include_netease)
            return empty

        with contextlib.redirect_stdout(io.StringIO()):
            fetch.main(["--artist", "Band", "--title", "Song"], fetcher=record)
            fetch.main(
                ["--artist", "Band", "--title", "Song", "--no-netease"], fetcher=record
            )
        self.assertEqual(seen_netease, [True, False])

        with_netease = {
            key.source for key in fetch._build_providers(15.0, include_netease=True)
        }
        without_netease = {
            key.source for key in fetch._build_providers(15.0, include_netease=False)
        }
        self.assertIn(lyrics_model.Source.LRCLIB, with_netease)
        self.assertIn(lyrics_model.Source.NETEASE, with_netease)
        self.assertIn(lyrics_model.Source.LRCLIB, without_netease)
        self.assertNotIn(lyrics_model.Source.NETEASE, without_netease)

    def test_exact_upper_bounds_are_accepted(self) -> None:
        seen: list[tuple[float | None, float]] = []
        empty = lyrics_model.FetchResult(
            lyrics=None,
            source=None,
            query=lyrics_model.TrackQuery("Band", "Song"),
            attempts=(),
        )

        def record(
            query: lyrics_model.TrackQuery, timeout_s: float, _include_netease: bool
        ) -> lyrics_model.FetchResult:
            seen.append((query.duration_s, timeout_s))
            return empty

        with contextlib.redirect_stdout(io.StringIO()):
            code = fetch.main(
                [
                    "--artist",
                    "Band",
                    "--title",
                    "Song",
                    "--timeout",
                    "300",
                    "--duration",
                    "86400",
                ],
                fetcher=record,
            )
        self.assertEqual(code, 1)
        self.assertEqual(seen, [(86400.0, 300.0)])

    def test_invalid_arguments_exit_2(self) -> None:
        err = io.StringIO()

        def forbid_fetch(
            _q: lyrics_model.TrackQuery, _t: float, _n: bool
        ) -> lyrics_model.FetchResult:
            raise AssertionError("invalid arguments must not invoke fetcher")

        bad_invocations = [
            ["--artist", " ", "--title", "Song"],
            ["--artist", "Band", "--title", "Song", "--timeout", "0"],
            ["--artist", "Band", "--title", "Song", "--timeout=-0.0"],
            ["--artist", "Band", "--title", "Song", "--timeout=-1"],
            ["--artist", "Band", "--title", "Song", "--timeout", "nan"],
            ["--artist", "Band", "--title", "Song", "--timeout", "inf"],
            ["--artist", "Band", "--title", "Song", "--timeout=-inf"],
            ["--artist", "Band", "--title", "Song", "--timeout", "300.1"],
            ["--artist", "Band", "--title", "Song", "--timeout", "100000"],
            ["--artist", "Band", "--title", "Song", "--duration", "0"],
            ["--artist", "Band", "--title", "Song", "--duration=-0.0"],
            ["--artist", "Band", "--title", "Song", "--duration=-1"],
            ["--artist", "Band", "--title", "Song", "--duration", "nan"],
            ["--artist", "Band", "--title", "Song", "--duration", "inf"],
            ["--artist", "Band", "--title", "Song", "--duration=-inf"],
            ["--artist", "Band", "--title", "Song", "--duration", "86400.1"],
            ["--artist", "Band", "--title", "Song", "--duration", "1000000"],
        ]
        with contextlib.redirect_stderr(err):
            for argv in bad_invocations:
                with self.subTest(argv=argv):
                    self.assertEqual(fetch.main(argv, fetcher=forbid_fetch), 2)


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
