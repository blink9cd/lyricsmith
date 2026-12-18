"""The CLI's mode handlers: what each ``--mode`` does once its options are checked.

``dock_kit.py`` keeps the parser and the checks between options; it builds a `Request`
and hands it to `run_mode` with the loaded manifest and the seams. Each handler prints
what a person running it by hand reads and returns the exit code. An error that means
the kit could not run (``OSError``, ``ValueError`` and the like) is left to rise to
``dock_kit.main``, which reports it and exits 2.

Entry point assumptions: imported with this folder and the kit's sibling libraries on
``sys.path`` (``dock_kit`` puts them there). Touches the state folder, and for the Quick
Action modes the home's ``Library/Services``. install-quick-action draws the manifest's
menu icon, if it names one, and gives the bundle the app's icon (``dk_quick_action_icon``),
both through signed_app, imported only then, and ends by asking macOS to refresh its
Services cache.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

import run_lock

import dk_app_open
import dk_drain
import dk_expand
import dk_history
import dk_notify
import dk_quick_action
import dk_quick_action_icon
import dk_quick_action_setup
import dk_roles
import dk_running
import dk_spool
import dk_status
import dk_stop
from dk_actions import StopSpec
from dk_manifest import Manifest

if TYPE_CHECKING:  # pragma: no cover - annotations only; signed_app is imported lazily
    from app_host import Host

    #: Makes the signed_app host the app modes run on, from the entry script.
    HostFactory = Callable[[Path], Host]

EXIT_DONE: Final = 0
EXIT_FAILED: Final = 1
EXIT_COULD_NOT_RUN: Final = 2
#: The modes that queue items.
ENQUEUEING: Final = frozenset({"enqueue", "enqueue-and-drain"})
#: The modes that name one job.
JOB_MODES: Final = frozenset({"stop", "remove"})
#: The mode that names one or more finished jobs, each by its own --job.
FORGET_MODE: Final = "forget"
#: The status formats: the legacy text report, or the status document.
FORMATS: Final = ("text", "json")
#: The modes that install or remove the Dock app, the only ones importing signed_app.
APP_MODES: Final = frozenset({"install-app", "uninstall-app"})
#: The signing setting install-app reads unless told otherwise: signed_app's and
#: swift_gate's own, outside every checkout. ``~/`` is the home the CLI runs for.
DEFAULT_SIGNING_CONFIG: Final = "~/.config/swift_gate/signing.toml"
_HOME_PREFIX: Final = "~/"


@dataclass(frozen=True)
class Request:
    """One checked command line: the mode and the options that go with it."""

    mode: str
    items: Sequence[Path] | None
    action: str
    job: str | None
    rows: int
    format: str
    #: install-app's ``--python`` values, each ``<role>=<path>``.
    pythons: Sequence[str] = ()
    #: install-app's ``--signing-config``, ``~/`` standing for the home.
    signing_config: str = DEFAULT_SIGNING_CONFIG
    #: enqueue-and-drain's ``--via-app``: open the installed app on the first job queued.
    via_app: bool = False
    #: forget's job ids, one per ``--job``.
    jobs: Sequence[str] = ()


@dataclass(frozen=True)
class Context:
    """What every handler may need beside the request."""

    manifest: Manifest
    state: Path
    entry: Path
    home: Path
    seams: dk_drain.Seams
    #: Stop's seams.
    stop_seams: dk_stop.StopSeams
    #: Where the report goes: the stdout the CLI owns, handed over rather than named.
    out: TextIO
    #: The app modes' host maker; None makes this process's real one.
    app_host: HostFactory | None = None


def run_mode(request: Request, context: Context) -> int:
    """Run *request*'s mode; the exit code."""
    return _HANDLERS[request.mode](request, context)


def install_path_env() -> str | None:
    """The installing shell's ``PATH``, which both installs record; None if unset or empty.

    Finder gives a Quick Action, and the Dock an app, a minimal ``PATH``, so a job could
    not find the tools the shell finds; each install records this one. Only ``PATH``,
    never another variable, so no exported credential is written out.
    """
    return os.environ.get("PATH") or None


def _install_quick_action(_request: Request, context: Context) -> int:
    """Install the Quick Action, baking in this interpreter, the entry and PATH.

    It carries the manifest's menu image when one is named and can be drawn, and the
    app's icon as its Finder icon when it can be set, prints how to switch it on and
    that Finder needs a relaunch to show the image, and ends by refreshing the Services
    cache, so the menu shows the change without a log out.
    """
    entry_argv = [sys.executable, str(context.entry.resolve())]
    bundle = dk_quick_action.install(
        context.manifest,
        entry_argv,
        context.home,
        path_env=install_path_env(),
        menu_image=dk_quick_action_setup.menu_image(
            context.manifest, context.entry, context.app_host
        ),
    )
    dk_quick_action_icon.give_app_icon(
        context.manifest,
        bundle,
        entry=context.entry,
        run=context.seams.notify,
        host_factory=context.app_host,
    )
    print(f"installed {bundle}", file=context.out)
    print(dk_quick_action.enable_hint(context.manifest), file=context.out)
    print(dk_quick_action.RELAUNCH_FINDER_HINT, file=context.out)
    dk_quick_action_setup.refresh_services(context.seams.notify)
    return EXIT_DONE


def _uninstall_quick_action(_request: Request, context: Context) -> int:
    """Remove the Quick Action, only if the kit made it."""
    removed = dk_quick_action.uninstall(context.manifest, context.home)
    line = "removed the Quick Action" if removed else "nothing installed"
    print(line, file=context.out)
    return EXIT_DONE


def _queue_and_run(request: Request, context: Context) -> int:
    """enqueue, drain, and enqueue-and-drain: queue, run, or both in turn.

    With ``--via-app`` the installed app is opened on the first job queued, between the
    two; whether that works changes nothing else, since the job is queued already.
    """
    refused, jobs = 0, list[dk_spool.Job]()
    if request.mode in ENQUEUEING:
        refused, jobs = _enqueue(context, request.items or (), request.action)
    if request.via_app and jobs:
        dk_app_open.show_in_app(
            context.manifest, context.state, jobs[0].job_id, context.seams.notify
        )
    failed = 0
    if request.mode != "enqueue":
        failed = _drain(context)
    return EXIT_FAILED if refused or failed else EXIT_DONE


def _enqueue(
    context: Context, items: Sequence[Path], action: str
) -> tuple[int, list[dk_spool.Job]]:
    """Queue each item the tool takes, report and notify each it does not.

    A dropped folder is expanded first when the manifest says so (`dk_expand`). Answers
    the number refused and the jobs queued.
    """
    accepted: list[Path] = []
    refused = 0
    for item in items:
        reason = _enqueue_refusal(context.manifest, item)
        if reason is None:
            reason = _expand_into(context, item, accepted)
        if reason is None:
            continue
        refused += 1
        print(f"refused {item}: {reason}", file=sys.stderr)
        # Dropped from Finder, stderr goes nowhere a person sees, so each refusal is
        # also a notification, titled like a run's by the item's name.
        dk_notify.notify(item.name, f"refused: {reason}", context.seams.notify)
    jobs = dk_spool.enqueue(
        context.state, accepted, context.seams.clock_ns, action=action
    )
    line = f"queued {_count(len(accepted), 'item')}"
    print(f"{line}, refused {refused}" if refused else line, file=context.out)
    return refused, jobs


def _expand_into(context: Context, item: Path, accepted: list[Path]) -> str | None:
    """Add what *item* queues to *accepted*; why it is refused, or None.

    A folder holding no matching file queues nothing and says so, on stderr and in a
    notification, without being refused.
    """
    accepts = context.manifest.accepts
    try:
        expanded = dk_expand.expand_items(accepts, [item])
    except dk_expand.ExpandLimitError as error:
        return str(error)
    except OSError as error:
        return f"it cannot be read: {error.strerror}"
    accepted.extend(expanded.items)
    for folder in expanded.empty:
        print(dk_expand.empty_line(accepts, folder), file=sys.stderr)
        dk_notify.notify(folder.name, dk_expand.EMPTY_NOTICE, context.seams.notify)
    return None


def _enqueue_refusal(manifest: Manifest, item: Path) -> str | None:
    """Why *item* is not queued, or None; an item that cannot be read is refused too."""
    try:
        return dk_drain.refusal_reason(manifest, item)
    except OSError as error:
        # One unreadable item must not stop the rest of the drop from being queued.
        return f"it cannot be read: {error.strerror}"


def _drain(context: Context) -> int:
    """Drain the queue, printing each item's summary; the number that failed.

    A stopped queue still prints the items run before it stopped, then re-raises.
    """
    roles, note = _installed_roles(context.state)
    try:
        records = dk_drain.drain_records(
            context.manifest,
            context.state,
            sys.executable,
            context.seams,
            roles=roles,
            roles_note=note,
        )
    except dk_drain.DrainStopped as stopped:
        _print_ran(stopped.records, context.out)
        raise
    return _print_ran(records, context.out)


def _installed_roles(state: Path) -> tuple[dict[str, str], str | None]:
    """The interpreter roles install-app recorded, and why there are none, if not read.

    A roles file that does not read is reported and left out rather than stopping the
    queue: a job needing a role then fails alone, as a missing interpreter whose summary
    names the file, and is recorded and announced like any other failure.
    """
    try:
        return dk_roles.read_roles(state), None
    except dk_roles.RolesError as error:
        print(f"ignored {dk_roles.ROLES_FILE}: {error}", file=sys.stderr)
        return {}, f"{dk_roles.ROLES_FILE} unreadable"


def _print_ran(records: Sequence[dk_history.Record], out: TextIO) -> int:
    """Print each record's item and summary, then a count; the number that failed."""
    for record in records:
        print(f"{Path(record.item).name}: {record.summary}", file=out)
    failed = sum(1 for record in records if record.exit_code != 0)
    line = f"ran {_count(len(records), 'item')}"
    print(f"{line}, {failed} failed" if failed else line, file=out)
    return failed


def _status(request: Request, context: Context) -> int:
    """Print the status in the requested format."""
    if request.format == "json":
        document = dk_status.status_document(
            context.manifest, context.state, request.rows
        )
        # ASCII, so a reader decoding the pipe in any encoding reads the same document.
        print(json.dumps(document, ensure_ascii=True), file=context.out)
        return EXIT_DONE
    return _status_text(context.state, request.rows, context.out)


def _status_text(state: Path, rows: int, out: TextIO) -> int:
    """Print the pending count, whether a drainer runs, and the newest history rows."""
    print(f"pending: {len(dk_spool.pending_names(state))}", file=out)
    running = run_lock.is_held(dk_drain.lock_path(state), private=True)
    print(f"drainer: {'running' if running else 'not running'}", file=out)
    view = dk_history.read_history(state, rows)
    if not view.records:
        print("history: none yet", file=out)
    for record in reversed(view.records):
        name = Path(record.item).name
        row = f"{record.ended}  {name}  exit {record.exit_code}  {record.summary}"
        print(row, file=out)
    if view.skipped:
        noun = "line was" if view.skipped == 1 else "lines were"
        print(f"{view.skipped} history {noun} not a record", file=out)
    return EXIT_DONE


def _remove(request: Request, context: Context) -> int:
    """Remove a waiting job, without the drain lock: 0 removed, 1 not waiting.

    A malformed id raises ValueError before anything is touched. The unlink and a
    drainer's claim settle the race between them (`dk_spool.remove_waiting`), so no
    drainer is ever turned away from the lock by a remove. Nothing is made for a fresh
    home.
    """
    job_id = request.job or ""
    if not dk_spool.remove_waiting(context.state, job_id):
        print(f"{job_id}: not waiting (already started or gone)", file=sys.stderr)
        return EXIT_FAILED
    print(f"removed {job_id}", file=context.out)
    return EXIT_DONE


def _stop(request: Request, context: Context) -> int:
    """Stop the running job by its action's stop rule: 0 with the result, 1 refused."""
    job_id = request.job or ""
    try:
        spec = _stop_spec(context.manifest, context.state, job_id)
        result = dk_stop.stop(context.state, job_id, spec, context.stop_seams)
    except dk_stop.StopRefused as refused:
        print(f"refused: {refused}", file=sys.stderr)
        return EXIT_FAILED
    print(result, file=context.out)
    return EXIT_DONE


def _stop_spec(manifest: Manifest, state: Path, job_id: str) -> StopSpec:
    """The stop rule of the action *job_id* runs; StopRefused when the manifest lacks it.

    When ``running.json`` names another job (or none) the default rule is returned, and
    `dk_stop.stop`'s own checks refuse it before anything is sent.
    """
    running = dk_running.read(state)
    if running is None or running.job_id != job_id:
        return StopSpec()
    action = manifest.actions.get(running.action)
    if action is None:
        # Its own stop rule is unknown, and a default signal could cut a write short.
        raise dk_stop.StopRefused(
            f"it runs {running.action}, which the manifest does not declare"
        )
    return action.stop


def _forget(request: Request, context: Context) -> int:
    """Remove the named finished runs from the history; 0, with the count removed.

    Every id is checked before the history is touched, so a malformed one raises
    ValueError (exit 2) and removes nothing. An id the history does not hold is ignored.
    """
    for job_id in request.jobs:
        if not dk_spool.JOB_ID_PATTERN.match(job_id):
            raise ValueError(f"not a job id: {job_id!r}")
    removed = dk_history.forget(context.state, request.jobs)
    print(f"forgot {removed}", file=context.out)
    return EXIT_DONE


def _install_app(request: Request, context: Context) -> int:
    """Build, sign and install the Dock app (``dk_app_install``).

    The installer is imported only here and in `_uninstall_app`, so no other mode
    imports signed_app.
    """
    try:
        import dk_app_install
    except ImportError as error:
        raise _missing_signed_app(error) from None
    host = (context.app_host or dk_app_install.real_host_for)(context.entry)
    signing = signing_config_path(request.signing_config, context.home)
    return dk_app_install.run_install(
        context.manifest,
        context.entry,
        request.pythons,
        signing,
        host,
        path_env=install_path_env(),
    )


def _uninstall_app(_request: Request, context: Context) -> int:
    """Remove the Dock app when it is the kit's own (``dk_app_install``)."""
    try:
        import dk_app_install
    except ImportError as error:
        raise _missing_signed_app(error) from None
    host = (context.app_host or dk_app_install.real_host_for)(context.entry)
    return dk_app_install.run_uninstall(context.manifest, host)


def _missing_signed_app(error: ImportError) -> OSError:
    """The could-not-run error for an app mode whose installer cannot be imported."""
    return OSError(f"the app modes need signed_app beside the kit ({error})")


def signing_config_path(text: str, home: Path) -> Path:
    """*text* as a path, a leading ``~/`` standing for *home*, the CLI's home."""
    if text.startswith(_HOME_PREFIX):
        return home / text.removeprefix(_HOME_PREFIX)
    return Path(text)


def _count(number: int, noun: str) -> str:
    """*number* and *noun*, plural unless the number is one."""
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


_HANDLERS: Final[dict[str, Callable[[Request, Context], int]]] = {
    "enqueue": _queue_and_run,
    "drain": _queue_and_run,
    "enqueue-and-drain": _queue_and_run,
    "status": _status,
    "stop": _stop,
    "remove": _remove,
    FORGET_MODE: _forget,
    "install-quick-action": _install_quick_action,
    "uninstall-quick-action": _uninstall_quick_action,
    "install-app": _install_app,
    "uninstall-app": _uninstall_app,
}
