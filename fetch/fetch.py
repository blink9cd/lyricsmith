"""lyricsmith fetch: read-only single-track lyrics lookup returning JSON on stdout.

Queries lyricsmith's provider chain (LRCLIB, plus NetEase unless ``--no-netease`` is
given) for one track without touching any audio files or writing sidecars. Prints one
JSON object:
``{"kind": "timed"|"untimed"|"none"|"error", "source": str|null, "text": str|null}``.

Entry point assumptions: run as a script, or imported for `main` by `lyricsmith.py`.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

_PROJECT_DIR = Path(__file__).resolve().parents[1]
_READER_DIR = str(_PROJECT_DIR / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(entry for entry in sys.path if entry != _READER_DIR)]
import lyricsmith_project  # noqa: E402 - import follows the sys.path bootstrap above

lyricsmith_project.add_shared_libraries(exit_on_failure=__name__ == "__main__")

_ALBUM_SRC = str(_PROJECT_DIR / "album" / "src")
sys.path[:] = [_ALBUM_SRC, *(entry for entry in sys.path if entry != _ALBUM_SRC)]

import help_formatter  # noqa: E402 - follows sys.path bootstrap
import lyrics_fetch  # noqa: E402 - follows sys.path bootstrap
import lyrics_lrc  # noqa: E402 - follows sys.path bootstrap
import lyrics_model  # noqa: E402 - follows sys.path bootstrap
import lyrics_table  # noqa: E402 - follows sys.path bootstrap
import stdio_utf8  # noqa: E402 - follows sys.path bootstrap

EXIT_OK: Final = 0
EXIT_NOT_FOUND: Final = 1
EXIT_ERROR: Final = 2
EXIT_PROVIDER_ERROR: Final = 3
DEFAULT_TIMEOUT_S: Final = 15.0
#: Maximum accepted per-provider network deadline in seconds (5 minutes).
MAX_TIMEOUT_S: Final = 300.0
#: Maximum accepted track duration in seconds (24 hours).
MAX_DURATION_S: Final = 86400.0

FetchFn = Callable[[lyrics_model.TrackQuery, float, bool], lyrics_model.FetchResult]


def _build_providers(
    timeout_s: float, *, include_netease: bool
) -> lyrics_model.ProviderTable:
    """Build the read-only provider table (LRCLIB, plus NetEase unless opted out)."""
    settings = lyrics_table.ProviderSettings(netease=include_netease)
    return lyrics_table.build_provider_table(
        None, deadline_s=timeout_s, settings=settings
    )


def _default_fetch(
    query: lyrics_model.TrackQuery, timeout_s: float, include_netease: bool
) -> lyrics_model.FetchResult:  # pragma: no cover - real network seam
    """Query the default provider chain (LRCLIB, plus NetEase when enabled)."""
    providers = _build_providers(timeout_s, include_netease=include_netease)
    return lyrics_fetch.fetch_lyrics(
        query,
        lyrics_model.SidecarState(None),
        providers,
        deadline_s=timeout_s,
        duration_s=query.duration_s,
    )


def _is_valid_positive_bound(value: float, upper: float) -> bool:
    """Return True when *value* is finite and within ``(0, upper]``."""
    return math.isfinite(value) and 0 < value <= upper


def _parser(prog: str | None) -> argparse.ArgumentParser:
    """Build the named-options CLI parser for `lyricsmith fetch`."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description="Read-only single-track lyrics lookup returning JSON on stdout.",
        epilog=(
            "Prerequisites: Python >= 3.12 and network access to lyrics providers. "
            "Exit codes: 0 lyrics found · 1 no lyrics found · 2 invalid arguments · "
            "3 all providers failed. See fetch.md."
        ),
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.add_argument(
        "--artist", required=True, help="Track artist name to search for."
    )
    parser.add_argument("--title", required=True, help="Track title to search for.")
    parser.add_argument(
        "--album", default="", help="Optional album name to refine matching."
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="Optional track duration in seconds (> 0, <= 86400).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help="Per-provider network deadline in seconds (> 0, <= 300).",
    )
    parser.add_argument(
        "--no-netease",
        action="store_true",
        help="Skip NetEase and query LRCLIB only.",
    )
    return parser


def _result_payload(result: lyrics_model.FetchResult) -> tuple[dict[str, object], int]:
    """Turn a `FetchResult` into `(json_payload, exit_code)`."""
    if isinstance(result.lyrics, lyrics_model.SyncedLyrics):
        return (
            {
                "kind": "timed",
                "source": result.source,
                "text": lyrics_lrc.format_lrc(result.lyrics.lines),
            },
            EXIT_OK,
        )
    if isinstance(result.lyrics, lyrics_model.PlainLyrics):
        return (
            {
                "kind": "untimed",
                "source": result.source,
                "text": result.lyrics.plain_text(),
            },
            EXIT_OK,
        )
    if result.every_provider_failed:
        return ({"kind": "error", "source": None, "text": None}, EXIT_PROVIDER_ERROR)
    return ({"kind": "none", "source": None, "text": None}, EXIT_NOT_FOUND)


def main(
    argv: Sequence[str] | None = None,
    *,
    prog: str | None = None,
    fetcher: FetchFn | None = None,
) -> int:
    """Run `lyricsmith fetch` and return its exit code (0, 1, 2, or 3)."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = _parser(prog).parse_args(argv)
    artist = args.artist.strip()
    title = args.title.strip()
    if not artist or not title:
        print("ERROR: --artist and --title must be non-empty", file=sys.stderr)
        return EXIT_ERROR
    if not _is_valid_positive_bound(args.timeout, MAX_TIMEOUT_S):
        print(
            f"ERROR: --timeout must be finite and in (0, {MAX_TIMEOUT_S:g}]",
            file=sys.stderr,
        )
        return EXIT_ERROR
    if args.duration is not None and not _is_valid_positive_bound(
        args.duration, MAX_DURATION_S
    ):
        print(
            f"ERROR: --duration must be finite and in (0, {MAX_DURATION_S:g}]",
            file=sys.stderr,
        )
        return EXIT_ERROR

    query = lyrics_model.TrackQuery(
        artist=artist,
        title=title,
        album=args.album.strip(),
        duration_s=args.duration,
    )
    run_fetch = _default_fetch if fetcher is None else fetcher
    payload, code = _result_payload(run_fetch(query, args.timeout, not args.no_netease))
    if code == EXIT_PROVIDER_ERROR:
        print("ERROR: all lyrics providers failed", file=sys.stderr)
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return code


if __name__ == "__main__":  # pragma: no cover - direct CLI entry point
    raise SystemExit(main())
