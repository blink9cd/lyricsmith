"""dock_kit: run a command-line tool from a Finder Quick Action or the Dock app.

The kit knows no tool. A tool ships one JSON manifest (read by `dk_manifest` under
``src/``) naming what it accepts, the actions it runs per item, and how its stdout becomes
a one-line summary; the kit does the rest. See ``dock_kit.md``.

Importing this module puts ``src/`` on ``sys.path``. Its `main` is the CLI a tool's own
entry script calls, naming its manifest and itself: the kit has no manifest of its own,
so it is never run directly. This file holds the parser, the checks between options and
the dispatch; each mode's work is in ``src/dk_cli_modes.py``.

Entry point assumptions: imported with this folder and the sibling ``run_lock``,
``bounded_run``, ``atomic_write``, ``stdio_utf8`` and ``help_formatter`` libraries on
``sys.path``; the client's entry script puts them there (``samples/example_entry.py``).
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

#: The kit's modules' folder, beside this file.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC_DIR))

# The imports below follow the sys.path bootstrap above.
import help_formatter  # noqa: E402
import stdio_utf8  # noqa: E402

import dk_cli_modes  # noqa: E402
import dk_drain  # noqa: E402
import dk_notify  # noqa: E402
import dk_quick_action  # noqa: E402
import dk_spool  # noqa: E402
import dk_stop  # noqa: E402
from dk_actions import RUN  # noqa: E402
from dk_cli_modes import (  # noqa: E402
    DEFAULT_SIGNING_CONFIG,
    ENQUEUEING,
    FORGET_MODE,
    FORMATS,
    JOB_MODES,
)
from dk_manifest import Manifest, load_manifest  # noqa: E402

if TYPE_CHECKING:  # pragma: no cover - annotations only; signed_app is imported lazily
    from dk_cli_modes import HostFactory

#: Every --mode, in the order --help lists them.
MODES: Final = (
    "enqueue",
    "drain",
    "enqueue-and-drain",
    "status",
    "stop",
    "remove",
    FORGET_MODE,
    "install-quick-action",
    "uninstall-quick-action",
    "install-app",
    "uninstall-app",
)
#: The one mode --via-app goes with: the Quick Action's.
VIA_APP_MODE: Final = "enqueue-and-drain"
#: The one mode --python and --signing-config go with.
INSTALL_APP: Final = "install-app"
#: How many history rows --mode status shows unless --rows says otherwise.
DEFAULT_ROWS: Final = 5
EXIT_COULD_NOT_RUN: Final = dk_cli_modes.EXIT_COULD_NOT_RUN
#: Where the parser records which options were typed, as opposed to left at a default.
_GIVEN: Final = "given_options"

_EPILOG: Final = """\
modes:
  enqueue                 queue each --items path the tool takes, for --action;
                          refuse the rest
  drain                   run every queued item, one at a time, oldest first
  enqueue-and-drain       both, in turn (what the Quick Action and the app run);
                          with --via-app, the installed Dock app is opened on the
                          first job queued, before the drain
  status                  pending count, whether a drainer runs, newest history
                          rows; --format json prints the status document instead
  stop                    stop the running job --job by its action's stop rule
  remove                  take the waiting job --job out of the queue
  forget                  remove each finished run --job (repeat it) from the history;
                          an id it does not hold is ignored; prints the count removed
  install-quick-action    install the Finder Quick Action under ~/Library/Services,
                          baking in this interpreter, the entry and this shell's PATH
  uninstall-quick-action  remove it, only if the kit made it
  install-app             build, sign and install the manifest's Dock app into
                          ~/Applications, baking in this interpreter (or --python
                          =<path>) and the entry; refused from a linked worktree
  uninstall-app           remove the Dock app, only if the kit made it; the queue,
                          history and recorded roles stay

exit codes: 0 done; 1 an item failed or was refused, a stop was refused, the job
to remove was not waiting, or an app build, sign or install step failed; 2 could
not run, a malformed --job, a history lock held too long, or a refused app install
included.

Prerequisites: macOS and Python 3.12 or later. Run through a tool's own entry script,
which names its manifest and puts the kit's sibling libraries on sys.path. State lives
in ~/Library/Application Support/<name>-dock. install-app also needs signed_app beside
the kit, Xcode's swift, and a codesign identity in the signing setting (plus Inkscape
only when no prebuilt AppIcon.icns sits beside the icon SVG, or when regenerating it),
and runs from the repository's main checkout. install-quick-action draws the app's icon (and
any menu icon) with signed_app, Inkscape, sips and iconutil, and sets it with osascript;
it installs without them, with a warning.
"""


class _StoreGiven(argparse.Action):
    """Store the value and note the option as typed, so a default is told from a choice."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[object] | None,
        option_string: str | None = None,
    ) -> None:
        """Set the value and add this option's name to the typed set."""
        setattr(namespace, self.dest, values)
        typed: frozenset[str] = getattr(namespace, _GIVEN, frozenset())
        setattr(namespace, _GIVEN, typed | {self.dest})


def build_parser(prog: str | None) -> argparse.ArgumentParser:
    """The CLI's parser, named *prog* (argv[0]'s name when None)."""
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Queue items for a tool and run its command on each, one at a time.",
        epilog=_EPILOG,
        formatter_class=help_formatter.RawNoneHidingFormatter,
    )
    parser.add_argument("--mode", required=True, choices=MODES, help="what to do")
    parser.add_argument(
        "--items",
        nargs="+",
        type=Path,
        help="the dropped files or folders; required by the enqueueing modes only",
    )
    parser.add_argument(
        "--via-app",
        action="store_true",
        help=(
            "enqueue-and-drain: with the Dock app installed, open it on the first job "
            "queued before draining (what the Quick Action runs)"
        ),
    )
    parser.add_argument(
        "--action",
        default=RUN,
        action=_StoreGiven,
        help="the manifest action the enqueueing modes queue the items for",
    )
    parser.add_argument(
        "--job",
        action="append",
        help=(
            "the job id stop and remove act on, once; forget takes it once per run; "
            "required by those three only"
        ),
    )
    parser.add_argument(
        "--rows",
        type=row_count,
        default=DEFAULT_ROWS,
        help="how many history rows --mode status shows",
    )
    parser.add_argument(
        "--format",
        choices=FORMATS,
        default=FORMATS[0],
        action=_StoreGiven,
        help="--mode status's output: the text report, or the JSON status document",
    )
    parser.add_argument(
        "--python",
        action="append",
        metavar="ROLE=PATH",
        help=(
            "install-app: the interpreter for a role the manifest's commands name, as "
            "<role>=<path>; =<path> names the one the app runs the entry with "
            "(this interpreter unless given); repeat once per role"
        ),
    )
    parser.add_argument(
        "--signing-config",
        default=DEFAULT_SIGNING_CONFIG,
        action=_StoreGiven,
        help="install-app: the signing setting naming the codesign identity",
    )
    return parser


def row_count(text: str) -> int:
    """--rows' value: a whole number, zero or more; argparse reports anything else."""
    try:
        rows = int(text)
    except ValueError:
        rows = -1
    if rows < 0:
        raise argparse.ArgumentTypeError(f"not a whole number of rows: {text!r}")
    return rows


def check_options(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Refuse, as a usage error, an option given beside a mode it does not go with."""
    typed: frozenset[str] = getattr(args, _GIVEN, frozenset())
    queueing = args.mode in ENQUEUEING
    queue_modes = " or ".join(sorted(ENQUEUEING))
    if queueing != (args.items is not None):
        parser.error(f"--items goes with --mode {queue_modes} only")
    if args.via_app and args.mode != VIA_APP_MODE:
        parser.error(f"--via-app works only with --mode {VIA_APP_MODE}")
    if "action" in typed and not queueing:
        parser.error(f"--action goes with --mode {queue_modes} only")
    _check_jobs(parser, args)
    if "format" in typed and args.mode != "status":
        parser.error("--format goes with --mode status only")
    if args.python is not None and args.mode != INSTALL_APP:
        parser.error(f"--python goes with --mode {INSTALL_APP} only")
    if "signing_config" in typed and args.mode != INSTALL_APP:
        parser.error(f"--signing-config goes with --mode {INSTALL_APP} only")


def _check_jobs(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Refuse a --job missing where needed, given elsewhere, or repeated for one job."""
    taking = JOB_MODES | {FORGET_MODE}
    if args.mode in taking and args.job is None:
        parser.error(f"--job is required by --mode {args.mode}")
    if args.mode not in taking and args.job is not None:
        *first, last = sorted(taking)
        parser.error(f"--job goes with --mode {', '.join(first)}, or {last} only")
    if args.mode in JOB_MODES and len(args.job) > 1:
        parser.error(f"--mode {args.mode} takes one --job")


def real_seams() -> dk_drain.Seams:
    """The seams a real run uses: real processes, notifications and clocks."""
    return dk_drain.Seams(
        run_item=dk_drain.real_run_item,
        notify=dk_notify.real_run,
        clock_ns=time.time_ns,
        now_iso=dk_drain.utc_now_iso,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    prog: str | None = None,
    manifest: Path,
    entry: Path,
    home: Path | None = None,
    seams: dk_drain.Seams | None = None,
    stop_seams: dk_stop.StopSeams | None = None,
    app_host: HostFactory | None = None,
) -> int:
    """Run one --mode for the tool *manifest* describes; the exit code.

    *entry* is the client's entry file, baked into the Quick Action and the app. *home*,
    *seams*, *stop_seams* and *app_host* (which makes the app modes' signed_app host
    from the entry) default to the real home, seams and host; tests pass a temporary
    home and fakes.
    """
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    check_options(parser, args)
    try:
        loaded = load_manifest(manifest)
        if args.action not in loaded.actions:
            # A usage error, not a refused job: the name typed is one the tool lacks.
            parser.error(f"--action: the manifest declares no action {args.action}")
        return dk_cli_modes.run_mode(
            _request(args),
            _context(loaded, entry, home, seams, stop_seams, app_host),
        )
    except (
        OSError,
        ValueError,
        dk_quick_action.QuickActionError,
        dk_drain.DrainStopped,
    ) as error:
        print(f"could not run: {error}", file=sys.stderr)
        return EXIT_COULD_NOT_RUN


def _request(args: argparse.Namespace) -> dk_cli_modes.Request:
    """The parsed, checked options as a Request."""
    return dk_cli_modes.Request(
        mode=args.mode,
        items=args.items,
        action=args.action,
        job=args.job[0] if args.mode in JOB_MODES else None,
        rows=args.rows,
        format=args.format,
        pythons=tuple(args.python or ()),
        signing_config=args.signing_config,
        via_app=args.via_app,
        jobs=tuple(args.job or ()) if args.mode == FORGET_MODE else (),
    )


def _context(
    manifest: Manifest,
    entry: Path,
    home: Path | None,
    seams: dk_drain.Seams | None,
    stop_seams: dk_stop.StopSeams | None,
    app_host: HostFactory | None,
) -> dk_cli_modes.Context:
    """The handlers' context, each default filled with the real thing."""
    chosen_home = home or Path.home()
    return dk_cli_modes.Context(
        manifest=manifest,
        state=dk_spool.state_dir(manifest.name, chosen_home),
        entry=entry,
        home=chosen_home,
        seams=seams or real_seams(),
        stop_seams=stop_seams or dk_stop.real_seams(),
        # Read now, not at import: a caller (a test) may have redirected it.
        out=sys.stdout,
        app_host=app_host,
    )
