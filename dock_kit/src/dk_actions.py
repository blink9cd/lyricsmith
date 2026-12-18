"""A dock manifest's named actions: what the kit can run on an item, and how to stop it.

A manifest names its actions in an `actions` object (`run`, always, and any others such
as `undo` or `sync`), each with a button label, a command, a time limit, a summary rule,
and optionally a progress rule, a stop rule, a confirmation, an offer rule (with the
`reason` a grayed button gives when it fails), the SF Symbol its window button shows, and
its own `record` and `tracks` rules (`dk_view_spec`'s shapes) for an action whose run keeps
a record of its own; the manifest's top-level ones stay every other action's. Three keys
tie one action to others, and `dk_action_offers` checks them once every action is parsed:
`offered_on` (the actions on whose rows its button is offered, `run` alone when left
out), `offer_when.because` (a grayed button's reason per cause), and `pictures`
(`dk_view_spec`'s images, each with another action's button under it). A legacy single-command
manifest instead holds the top-level `command`,
`timeout_seconds`, `summary` and `undo`; `parse_actions` reads those as a `run` action
and an `undo` action, so both shapes yield the same mapping and a caller never asks
which one it read.

Command templates hold their placeholders each as a whole argv part: `{item}` exactly
once (the dropped file or folder), and at most one interpreter part, `{python}` (the
interpreter the caller names, the role ``""``) or `{python:<role>}` (the interpreter the
caller names for that role, such as a tool's separate environment). `{settings}`, at most
once and only in a manifest that declares settings (`dk_settings_spec`), stands for the
set values' argv parts. A part starting `./` or `../` is resolved against the manifest's
own folder. Any other part, `{pythonista}` included, passes unchanged. Filling a command
into argv is `dk_argv`'s.

Entry point assumptions: imported with this folder on ``sys.path``; pure, with no file
system or environment access.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from dk_action_offers import (
    RUN as RUN,
    OfferBecause,
    check_links,
    offer_threshold,
    parse_because,
    parse_offered_on,
)
from dk_manifest_fields import (
    ManifestError,
    SummarySpec,
    check_keys,
    check_template,
    compile_pattern,
    json_object,
    nonempty_string,
    one_line,
    parse_summary,
    positive_seconds,
    string_list,
    template_fields,
)
from dk_settings_spec import check_settings_part
from dk_view_spec import (
    PictureSpec,
    RecordSpec,
    TracksSpec,
    parse_pictures,
    parse_record,
    parse_tracks,
)

#: The action that reverses a run, when the tool has one.
UNDO: Final = "undo"
#: The role `{python}` stands for: the interpreter the kit was installed with.
PYTHON_ROLE_DEFAULT: Final = ""
#: The placeholder standing for the dropped item, exactly once per command.
ITEM_PLACEHOLDER: Final = "{item}"
#: The placeholder standing for the caller's interpreter, at most once per command.
PYTHON_PLACEHOLDER: Final = "{python}"
#: Command parts with these prefixes resolve against the manifest's folder.
RELATIVE_PREFIXES: Final = ("./", "../")
#: The labels a legacy single-command manifest's two commands get as actions.
PHASE_ONE_RUN_LABEL: Final = "Run"
PHASE_ONE_UNDO_LABEL: Final = "Undo"
#: How long a stopped action is given to finish before it is killed, unless it says.
DEFAULT_GRACE_SECONDS: Final = 30.0
#: The one field a confirmation may name: the item's own name, never its path.
CONFIRM_FIELD: Final = "item_name"
#: The longest SF Symbol name an action's `symbol` may give.
MAX_SYMBOL: Final = 64

#: The rule for an action's name and an interpreter role: short, lowercase, URL-safe.
_NAME_RULE: Final = "[a-z][a-z0-9-]{0,31}"
#: The rule anchored as a full match, so a job file's action is held to it as well.
ACTION_NAME_PATTERN: Final = re.compile(rf"\A{_NAME_RULE}\Z")
#: Any mention of an interpreter placeholder inside a part.
_PYTHON_MENTION: Final = re.compile(r"\{python(?::[^{}]*)?\}")
#: An SF Symbol name: lowercase letters, digits and dots, and no slash, so no path part.
_SYMBOL_PATTERN: Final = re.compile(r"\A[a-z0-9.]+\Z")
#: Its first character: a letter or digit, so `.`, `..` and any hidden name are refused.
_SYMBOL_START: Final = re.compile(r"\A[a-z0-9]")
#: A part that is one interpreter placeholder and nothing else.
_PYTHON_PART: Final = re.compile(r"\{python(?::(?P<role>[^{}]*))?\}")
_PHASE_ONE_REQUIRED: Final = frozenset({"command", "timeout_seconds", "summary"})
#: The legacy optional key: `null` reads as left out, so it never clashes with `actions`.
_PHASE_ONE_OPTIONAL: Final = frozenset({"undo"})
_PHASE_ONE_KEYS: Final = _PHASE_ONE_REQUIRED | _PHASE_ONE_OPTIONAL
_ACTION_REQUIRED: Final = frozenset({"label", "command", "timeout_seconds", "summary"})
_ACTION_OPTIONAL: Final = frozenset(
    {
        "progress",
        "stop",
        "confirm",
        "offer_when",
        "record",
        "tracks",
        "symbol",
        "offered_on",
        "pictures",
    }
)
#: The optional keys `_action` reads directly, in the order it unpacks them.
_OPTIONAL_PARTS: Final = (
    "progress",
    "confirm",
    "offer_when",
    "record",
    "tracks",
    "symbol",
    "pictures",
)
_PROGRESS_KEYS: Final = frozenset({"pattern", "template"})
_STOP_KEYS: Final = frozenset({"signal", "grace_seconds"})
_OFFER_KEYS: Final = frozenset({"field", "above"})
_OFFER_OPTIONAL: Final = frozenset({"reason", "because"})


class StopSignal(StrEnum):
    """The signal a stopped action's process group is sent first."""

    #: Ctrl-C's signal: for a tool that finishes a write before stopping.
    SIGINT = "SIGINT"
    #: The default.
    SIGTERM = "SIGTERM"


@dataclass(frozen=True)
class StopSpec:
    """How an action is stopped: its first signal, and the grace before a kill."""

    signal: StopSignal = StopSignal.SIGTERM
    grace_seconds: float = DEFAULT_GRACE_SECONDS


@dataclass(frozen=True)
class ProgressSpec:
    """How a running action's stdout lines become its progress text; the last match wins."""

    pattern: re.Pattern[str]
    template: str


@dataclass(frozen=True)
class ProgressReading:
    """One progress line as its rule reads it: the filled template, and its groups.

    *values* holds every named group of the rule's pattern, an unmatched one as empty
    text, so the app can read a count (``done`` and ``total``) without parsing *text*.
    """

    text: str
    values: Mapping[str, str]


@dataclass(frozen=True)
class Action:
    """One named thing the kit can run on an item."""

    name: str
    label: str
    command: tuple[str, ...]
    timeout_seconds: float
    summary: SummarySpec
    progress: ProgressSpec | None
    stop: StopSpec
    confirm: str | None
    offer_when: tuple[str, int] | None
    #: Where this action's own run record is, when it keeps one the top-level `record`
    #: does not find; None takes the manifest's (`Manifest.record_for`).
    record: RecordSpec | None = None
    #: How this action's own record is read; None takes the manifest's `tracks`.
    tracks: TracksSpec | None = None
    #: The SF Symbol on the action's button in the window; None takes the app's default.
    symbol: str | None = None
    #: What the window's grayed button says on hover when `offer_when` fails; None takes
    #: the app's default.
    offer_reason: str | None = None
    #: The actions on whose finished rows this action's button is offered.
    offered_on: tuple[str, ...] = (RUN,)
    #: A failed `offer_when`'s reason per cause, the first that holds winning.
    offer_because: tuple[OfferBecause, ...] = ()
    #: The images shown beside the item's cover on this action's rows.
    pictures: tuple[PictureSpec, ...] = ()


#: A summary rule that never matches, so a run renders as `finished` or `failed`.
NO_SUMMARY: Final = SummarySpec(re.compile("(?!)"), "", MappingProxyType({}))


# fuzz-target
def parse_actions(fields: Mapping[str, object]) -> Mapping[str, Action]:
    """The actions a manifest's top-level *fields* name, in their order, `run` first.

    Either `actions` or the legacy top-level command keys, never both. Raises
    ManifestError on any rule an action breaks.
    """
    if fields.get("actions") is not None:
        clash = sorted(
            key
            for key in _PHASE_ONE_KEYS & fields.keys()
            if key not in _PHASE_ONE_OPTIONAL or fields[key] is not None
        )
        if clash:
            raise ManifestError(
                f"the manifest holds both actions and {', '.join(clash)}; use one or the other"
            )
        return _named_actions(fields["actions"])
    return _phase_one_actions(fields)


def _phase_one_actions(fields: Mapping[str, object]) -> Mapping[str, Action]:
    """The legacy top-level `command`, `timeout_seconds`, `summary`, and `undo` as actions."""
    missing = sorted(_PHASE_ONE_REQUIRED - fields.keys())
    if missing:
        raise ManifestError(
            f"the manifest is missing key(s): {', '.join(missing)} (or give actions)"
        )
    command = parse_command(fields["command"], "command")
    timeout = positive_seconds(fields["timeout_seconds"], "timeout_seconds")
    summary = parse_summary(fields["summary"], "summary")
    actions = {RUN: _plain_action(RUN, PHASE_ONE_RUN_LABEL, command, timeout, summary)}
    undo = fields.get("undo")
    if undo is not None:
        undo_command = parse_command(undo, "undo")
        actions[UNDO] = _plain_action(
            UNDO, PHASE_ONE_UNDO_LABEL, undo_command, timeout, NO_SUMMARY
        )
    return MappingProxyType(actions)


def _plain_action(
    name: str,
    label: str,
    command: tuple[str, ...],
    timeout: float,
    summary: SummarySpec,
) -> Action:
    """An action with no progress, confirmation or offer, stopped the default way."""
    return Action(
        name, label, command, timeout, summary, None, _default_stop(timeout), None, None
    )


def _default_stop(timeout: float) -> StopSpec:
    """The default stop, its grace cut to *timeout* so it never outlasts the action."""
    return StopSpec(grace_seconds=min(DEFAULT_GRACE_SECONDS, timeout))


def _named_actions(value: object) -> Mapping[str, Action]:
    """*value*, the `actions` object, as validated actions: `run`, then the JSON's order."""
    table = json_object(value, "actions")
    if RUN not in table:
        raise ManifestError("actions must hold run")
    for name in table:
        if ACTION_NAME_PATTERN.match(name) is None:
            raise ManifestError(
                f"actions: not an action name: {name!r}; a name matches {_NAME_RULE}"
            )
    # The app's buttons follow this order, so `run` leads wherever the JSON puts it.
    order = [RUN, *(name for name in table if name != RUN)]
    actions = {name: _action(name, table[name], table.keys()) for name in order}
    check_links(actions)
    return MappingProxyType(actions)


def _action(name: str, value: object, declared: Collection[str]) -> Action:
    """*value* as the action *name*, its `offered_on` naming only *declared* actions."""
    label = f"actions.{name}"
    fields = json_object(value, label)
    check_keys(fields, _ACTION_REQUIRED, _ACTION_OPTIONAL, label)
    timeout = positive_seconds(fields["timeout_seconds"], f"{label}.timeout_seconds")
    summary = parse_summary(fields["summary"], f"{label}.summary")
    progress, confirm, offer, record, tracks, symbol, pictures = (
        fields.get(key) for key in _OPTIONAL_PARTS
    )
    return Action(
        name=name,
        label=nonempty_string(fields["label"], f"{label}.label"),
        command=parse_command(fields["command"], f"{label}.command"),
        timeout_seconds=timeout,
        summary=summary,
        progress=None if progress is None else _progress(progress, f"{label}.progress"),
        stop=_stop(fields.get("stop"), timeout, f"{label}.stop"),
        confirm=None if confirm is None else _confirm(confirm, f"{label}.confirm"),
        offer_when=(
            None if offer is None else _offer_when(offer, f"{label}.offer_when")
        ),
        record=None if record is None else parse_record(record, f"{label}.record"),
        tracks=None if tracks is None else parse_tracks(tracks, f"{label}.tracks"),
        symbol=None if symbol is None else _symbol(symbol, f"{label}.symbol"),
        offer_reason=(
            None
            if offer is None
            else _offer_reason(offer, f"{label}.offer_when.reason")
        ),
        offered_on=parse_offered_on(
            fields.get("offered_on"), declared, f"{label}.offered_on"
        ),
        offer_because=(
            ()
            if offer is None
            else _offer_because(offer, f"{label}.offer_when.because")
        ),
        pictures=(
            () if pictures is None else parse_pictures(pictures, f"{label}.pictures")
        ),
    )


def parse_command(value: object, label: str) -> tuple[str, ...]:
    """*value* as an argv template holding its placeholders as whole parts."""
    parts = string_list(value, label)
    for part in parts:
        if ITEM_PLACEHOLDER in part and part != ITEM_PLACEHOLDER:
            raise ManifestError(
                f"{label}: {ITEM_PLACEHOLDER} must be a whole argv part, not {part!r}"
            )
    if parts.count(ITEM_PLACEHOLDER) != 1:
        raise ManifestError(f"{label} must hold {ITEM_PLACEHOLDER} exactly once")
    if sum(_is_python_part(part, label) for part in parts) > 1:
        raise ManifestError(f"{label} must hold {PYTHON_PLACEHOLDER} at most once")
    check_settings_part(parts, label)
    return parts


def _is_python_part(part: str, label: str) -> bool:
    """Whether *part* is an interpreter placeholder; refused when it is a malformed one."""
    if _PYTHON_MENTION.search(part) is None:
        return False
    match = _PYTHON_PART.fullmatch(part)
    if match is None:
        raise ManifestError(
            f"{label}: {PYTHON_PLACEHOLDER} must be a whole argv part, not {part!r}"
        )
    role = match.group("role")
    if role is not None and ACTION_NAME_PATTERN.match(role) is None:
        raise ManifestError(
            f"{label}: not a role: {role!r}; a role matches {_NAME_RULE}"
        )
    return True


def python_role(part: str) -> str | None:
    """The role a validated command *part* stands for, or None when it is no interpreter."""
    match = _PYTHON_PART.fullmatch(part)
    if match is None:
        return None
    return match.group("role") or PYTHON_ROLE_DEFAULT


def _progress(value: object, label: str) -> ProgressSpec:
    """*value* as a ProgressSpec whose template names only its pattern's groups."""
    fields = json_object(value, label)
    check_keys(fields, _PROGRESS_KEYS, frozenset(), label)
    pattern = compile_pattern(fields["pattern"], f"{label}.pattern")
    groups = frozenset(pattern.groupindex)
    return ProgressSpec(
        pattern, check_template(fields["template"], groups, f"{label}.template")
    )


def _stop(value: object, timeout: float, label: str) -> StopSpec:
    """*value* as a StopSpec whose grace is no longer than the action's *timeout*."""
    if value is None:
        return _default_stop(timeout)
    fields = json_object(value, label)
    check_keys(fields, frozenset(), _STOP_KEYS, label)
    named = fields.get("signal")
    signal = StopSignal.SIGTERM if named is None else _signal(named, f"{label}.signal")
    given = fields.get("grace_seconds")
    if given is None:
        return StopSpec(signal, _default_stop(timeout).grace_seconds)
    grace = positive_seconds(given, f"{label}.grace_seconds")
    if grace > timeout:
        raise ManifestError(
            f"{label}.grace_seconds must be no more than timeout_seconds ({timeout:g})"
        )
    return StopSpec(signal, grace)


def _signal(value: object, label: str) -> StopSignal:
    """*value* as one of the stop signals the kit sends."""
    names = [signal.value for signal in StopSignal]
    if not isinstance(value, str) or value not in names:
        raise ManifestError(f"{label} must be one of {', '.join(names)}")
    return StopSignal(value)


def _confirm(value: object, label: str) -> str:
    """*value* as a confirmation whose only field is the item's name."""
    text = nonempty_string(value, label)
    for field, spec, conversion in template_fields(text, label):
        if field != CONFIRM_FIELD or spec or conversion:
            raise ManifestError(
                f"{label} names only {{{CONFIRM_FIELD}}}; write a literal brace doubled"
            )
    return text


def _offer_when(value: object, label: str) -> tuple[str, int]:
    """*value* as (field, above): a field name and a count, zero or more.

    Which summaries the field must belong to is checked once every action is parsed
    (`dk_action_offers.check_links`).
    """
    fields = json_object(value, label)
    check_keys(fields, _OFFER_KEYS, _OFFER_OPTIONAL, label)
    field = nonempty_string(fields["field"], f"{label}.field")
    return field, offer_threshold(fields["above"], f"{label}.above")


def _offer_reason(offer: object, label: str) -> str | None:
    """The `reason` of *offer*, an offer rule `_offer_when` has already accepted, or None.

    One line, as the window shows it on hover over the grayed button.
    """
    reason = json_object(offer, label).get("reason")
    return None if reason is None else one_line(reason, label)


def _offer_because(offer: object, label: str) -> tuple[OfferBecause, ...]:
    """The `because` causes of *offer*, an offer rule `_offer_when` has already accepted."""
    return parse_because(json_object(offer, label).get("because"), label)


def _symbol(value: object, label: str) -> str:
    """*value* as an SF Symbol name: at most MAX_SYMBOL of `[a-z0-9.]`, not led by a dot."""
    text = nonempty_string(value, label)
    if len(text) > MAX_SYMBOL:
        raise ManifestError(f"{label} is over {MAX_SYMBOL} characters")
    if _SYMBOL_PATTERN.match(text) is None:
        raise ManifestError(f"{label} may hold only lowercase letters, digits and dots")
    if _SYMBOL_START.match(text) is None:
        raise ManifestError(f"{label} must start with a letter or digit")
    return text


def python_roles(actions: Mapping[str, Action]) -> frozenset[str]:
    """Every interpreter role *actions* name: ``""`` for `{python}`, else the role."""
    return frozenset(
        role
        for action in actions.values()
        for role in map(python_role, action.command)
        if role is not None
    )
