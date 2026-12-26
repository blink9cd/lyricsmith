"""Schema-1 ``dock-record:`` JSON record builder for global lyricsmith Dock actions.

Produces single-line ASCII JSON records conforming to ``dock_kit``'s
``dk_global_record`` validation rules: bounded length, bounded item count (500 rows),
bounded encoded size (512 KiB), no forbidden control/format/surrogate characters, and
only allowlisted inline action kinds (``open-settings``, ``reset-settings``,
``run-global``, ``open-secret``, and POSIX-rooted ``reveal``).

Entry point assumptions: pure helper module; requires ``dock_kit`` (or its ``src/``)
only at validation time by callers, never at import time.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Final, Literal

#: Stdout line prefix carrying a single-line schema-1 global-action JSON record.
RECORD_PREFIX: Final = "dock-record: "
#: The single record schema version understood by ``dock_kit``.
SCHEMA_VERSION: Final = 1
#: Maximum encoded UTF-8 byte size for the JSON payload (512 KiB).
MAX_BYTES: Final = 512 * 1024
#: Maximum number of per-item rows allowed in one record.
MAX_ITEMS: Final = 500

MAX_TITLE_CHARS: Final = 120
MAX_SUMMARY_CHARS: Final = 400
MAX_ITEM_NAME_CHARS: Final = 200
MAX_BADGE_CHARS: Final = 32
MAX_DETAIL_CHARS: Final = 1000
MAX_ACTION_LABEL_CHARS: Final = 60
MAX_SETTINGS_TARGET_CHARS: Final = 64

Status = Literal["ok", "warn", "fail", "info"]
ActionDict = dict[str, str]
ItemDict = dict[str, object]

_VALID_STATUSES: Final = frozenset({"ok", "warn", "fail", "info"})
_REFUSED_ONE_LINE: Final = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs"})
_REFUSED_MULTI_LINE: Final = frozenset({"Cc", "Cf", "Cs"})
_GLOBAL_ACTION_NAME: Final = re.compile(r"\A[a-z][a-z0-9-]{0,31}\Z")
_SECRET_ID_NAME: Final = re.compile(r"\A[a-z][a-z0-9_]{0,39}\Z")


def clean_text(text: str, limit: int, *, allow_newline: bool = False) -> str:
    """Replace forbidden Unicode characters with spaces and truncate to *limit* chars."""
    refused = _REFUSED_MULTI_LINE if allow_newline else _REFUSED_ONE_LINE
    if allow_newline:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    else:
        text = text.replace("\r", " ").replace("\n", " ")
    cleaned = "".join(
        ch
        if (allow_newline and ch == "\n") or unicodedata.category(ch) not in refused
        else " "
        for ch in text
    )
    if len(cleaned) <= limit:
        return cleaned
    if limit <= 1:  # pragma: no cover - every caller passes a positive field cap
        return cleaned[:limit]
    return cleaned[: limit - 1] + "."


def open_settings(label: str, key: str | None = None) -> ActionDict:
    """Build an ``open-settings`` inline action, optionally focusing setting *key*."""
    action: ActionDict = {
        "label": clean_text(label, MAX_ACTION_LABEL_CHARS),
        "kind": "open-settings",
    }
    if key is not None:
        cleaned = clean_text(key, MAX_SETTINGS_TARGET_CHARS).strip()
        if cleaned:
            action["target"] = cleaned
    return action


def reset_settings(label: str) -> ActionDict:
    """Build a ``reset-settings`` inline action (no target allowed)."""
    return {
        "label": clean_text(label, MAX_ACTION_LABEL_CHARS),
        "kind": "reset-settings",
    }


def run_global(label: str, target: str) -> ActionDict:
    """Build a ``run-global`` inline action for declared global action *target*."""
    if _GLOBAL_ACTION_NAME.match(target) is None:
        raise ValueError(f"invalid global action target: {target!r}")
    return {
        "label": clean_text(label, MAX_ACTION_LABEL_CHARS),
        "kind": "run-global",
        "target": target,
    }


def open_secret(label: str, secret_id: str) -> ActionDict:
    """Build an ``open-secret`` inline action for declared secret *secret_id*."""
    if _SECRET_ID_NAME.match(secret_id) is None:
        raise ValueError(f"invalid secret id target: {secret_id!r}")
    return {
        "label": clean_text(label, MAX_ACTION_LABEL_CHARS),
        "kind": "open-secret",
        "target": secret_id,
    }


def reveal(label: str, path: str) -> ActionDict | None:
    """Build a ``reveal`` inline action for POSIX absolute *path*, else ``None``."""
    if (
        not path.startswith("/")
        or len(path) > MAX_DETAIL_CHARS
        or any(unicodedata.category(ch) in _REFUSED_ONE_LINE for ch in path)
    ):
        return None
    return {
        "label": clean_text(label, MAX_ACTION_LABEL_CHARS),
        "kind": "reveal",
        "target": path,
    }


def make_item(
    name: str,
    status: Status,
    *,
    badge: str | None = None,
    detail: str = "",
    action: Mapping[str, str] | None = None,
) -> ItemDict:
    """Build one validated schema-1 record row."""
    if status not in _VALID_STATUSES:
        raise ValueError(f"invalid record status: {status!r}")
    safe_name = clean_text(name, MAX_ITEM_NAME_CHARS).strip() or "item"
    item: ItemDict = {"name": safe_name, "status": status}
    if badge is not None:
        safe_badge = clean_text(badge, MAX_BADGE_CHARS).strip()
        if safe_badge:
            item["badge"] = safe_badge
    if detail:
        item["detail"] = clean_text(detail, MAX_DETAIL_CHARS, allow_newline=True)
    if action is not None:
        item["action"] = dict(action)
    return item


def _encode(document: Mapping[str, object]) -> bytes:
    """Serialize *document* as compact single-line ASCII JSON bytes."""
    return json.dumps(
        document, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")


def format_record(
    title: str,
    summary: str,
    items: Sequence[ItemDict],
    *,
    max_items: int = MAX_ITEMS,
    max_bytes: int = MAX_BYTES,
) -> str:
    """Return one ``dock-record: <json>`` line capped to *max_items* and *max_bytes*."""
    rows = list(items)
    omitted = 0
    if len(rows) > max_items:
        keep = max(0, max_items - 1)
        omitted = len(rows) - keep
        rows = rows[:keep]
        rows.append(
            make_item(
                "More items omitted",
                "info",
                badge=f"+{omitted}",
                detail=f"{omitted} more items omitted to stay within display limits.",
            )
        )

    document: dict[str, object] = {"schema": SCHEMA_VERSION, "items": rows}
    safe_title = clean_text(title, MAX_TITLE_CHARS).strip()
    if safe_title:
        document["title"] = safe_title
    safe_summary = clean_text(summary, MAX_SUMMARY_CHARS).strip()
    if safe_summary:
        document["summary"] = safe_summary

    encoded = _encode(document)
    while len(encoded) > max_bytes and len(rows) > 1:
        dropped = 1
        rows.pop()
        if omitted:
            rows.pop()
            omitted += dropped
        else:
            omitted = dropped
        rows.append(
            make_item(
                "More items omitted",
                "info",
                badge=f"+{omitted}",
                detail=f"{omitted} more items omitted to stay within display limits.",
            )
        )
        document["items"] = rows
        encoded = _encode(document)
    return RECORD_PREFIX + encoded.decode("ascii")
