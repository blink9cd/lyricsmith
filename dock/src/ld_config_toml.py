"""TOML section updater and ``config.toml`` setting writer for lyricsmith Dock.

Updates ``[no_lyrics]`` genres and ``[tag_refresh]`` keys in ``config.toml`` while
preserving comments, array-of-tables headers, multiline strings/arrays, and sibling
sections, validating rendered TOML with ``tomllib`` before writing atomically at ``0600``.

Entry point assumptions: importable alone after ``lyricsmith_project.add_shared_libraries``.
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Final, TextIO

_READER_DIR = str(Path(__file__).resolve().parents[2] / "lyricsmith_project")
sys.path[:] = [_READER_DIR, *(entry for entry in sys.path if entry != _READER_DIR)]

import lyricsmith_project  # noqa: E402 - import follows the sys.path bootstrap above

lyricsmith_project.add_shared_libraries()

import atomic_write  # noqa: E402 - shared library
import ld_record  # noqa: E402 - sibling module
import ld_tag_refresh  # noqa: E402 - sibling module

#: File permission enforced on ``config.toml`` (private read/write).
PRIVATE_FILE_MODE: Final = 0o600
#: Directory permission enforced on ``config.toml``'s parent folder.
PRIVATE_DIR_MODE: Final = 0o700
#: Section header matcher for TOML ``[table]`` and ``[[array_of_tables]]`` headers.
_SECTION_HEADER: Final = re.compile(
    r"^\s*(?:\[\[([^\[\]]+)\]\]|\[([^\[\]]+)\])\s*(?:#.*)?$"
)
#: Key assignment matcher inside a TOML table (bare or single-line quoted key).
_KEY_ASSIGN: Final = re.compile(
    r"""^\s*(?:"([^"\\]+)"|'([^']+)'|([A-Za-z0-9_-]+))\s*="""
)
#: Named TOML basic-string escapes for special ASCII characters.
_SIMPLE_ESCAPES: Final[dict[str, str]] = {
    "\\": "\\\\",
    '"': '\\"',
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\f": "\\f",
    "\r": "\\r",
}

TomlValue = bool | str | list[str] | None
_ScanState = tuple[str | None, int]


def ensure_private_parent(parent: Path, mode: int = PRIVATE_DIR_MODE) -> None:
    """Create *parent* if missing and enforce *mode* on POSIX without following links."""
    parent.mkdir(mode=mode, parents=True, exist_ok=True)
    if sys.platform != "win32":  # pragma: only-on posix
        flags = (
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        )
        fd = os.open(str(parent), flags)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid():
                raise OSError(f"{parent} is not owned by the current user")
            os.fchmod(fd, mode)
        finally:
            os.close(fd)


def _quote_toml_string(value: str) -> str:
    """Return *value* encoded as a basic double-quoted TOML string."""
    parts: list[str] = []
    for ch in value:
        if ch in _SIMPLE_ESCAPES:
            parts.append(_SIMPLE_ESCAPES[ch])
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            parts.append(f"\\u{ord(ch):04x}")
        else:
            parts.append(ch)
    return '"' + "".join(parts) + '"'


def _format_toml_value(value: bool | str | list[str]) -> str:
    """Format a validated scalar or string list as a TOML literal."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        items = ", ".join(_quote_toml_string(entry) for entry in value)
        return f"[{items}]"
    return _quote_toml_string(value)


def _advance_toml_state(line: str, state: _ScanState) -> _ScanState:
    """Advance ``(multiline_delim, bracket_depth)`` across one TOML *line*."""
    delim, depth = state
    idx = 0
    length = len(line)
    while idx < length:
        if delim is not None:
            if delim in ('"', '"""') and line[idx] == "\\":
                idx += 2
                continue
            if line.startswith(delim, idx):
                idx += len(delim)
                if len(delim) == 3:
                    # TOML allows up to 2 literal quotes right before closing """ or '''.
                    quote = delim[0]
                    extra = 0
                    while idx < length and extra < 2 and line[idx] == quote:
                        idx += 1
                        extra += 1
                delim = None
                continue
            idx += 1
            continue
        ch = line[idx]
        if ch == "#":
            break
        if line.startswith('"""', idx) or line.startswith("'''", idx):
            delim = line[idx : idx + 3]
            idx += 3
            continue
        if ch in ('"', "'"):
            delim = ch
            idx += 1
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth = max(0, depth - 1)
        idx += 1
    if delim in ('"', "'"):
        delim = None
    return delim, depth


def _header_matches(raw_header: str, section: str) -> bool:
    """Return True when TOML table header *raw_header* names top-level *section*."""
    try:
        parsed = tomllib.loads(f"[{raw_header}]\n")
    except tomllib.TOMLDecodeError:
        return False
    return len(parsed) == 1 and section in parsed and parsed[section] == {}


def _section_bounds(lines: list[str], section: str) -> tuple[int, int] | None:
    """Return ``(start_idx, end_idx)`` of ``[section]`` body lines, or ``None``."""
    start: int | None = None
    state: _ScanState = (None, 0)
    for idx, line in enumerate(lines):
        if state == (None, 0):
            match = _SECTION_HEADER.match(line)
            if match:
                array_header, table_header = match.group(1), match.group(2)
                if start is not None:
                    return start, idx
                if array_header is None and _header_matches(table_header, section):
                    start = idx + 1
                continue
        state = _advance_toml_state(line, state)
    if start is not None:
        return start, len(lines)
    return None


def _reject_uneditable_section(text: str, section: str) -> None:
    """Raise ``TOMLDecodeError`` if *section* exists without a standard ``[section]`` header."""
    if not text.strip():
        return
    existing = tomllib.loads(text)
    if section in existing:
        raise tomllib.TOMLDecodeError(
            f"cannot edit [{section}] defined with dotted or inline TOML syntax",
            text,
            0,
        )


def update_toml_section(
    text: str, section: str, updates: Mapping[str, TomlValue]
) -> str:
    """Update *updates* inside ``[section]`` of TOML *text*, validating before return.

    Keys mapped to ``None`` are removed from ``[section]``; sibling sections,
    array-of-tables headers, multiline values, and comments are kept intact.
    Raises ``tomllib.TOMLDecodeError`` if the result is not valid TOML.
    """
    lines = text.splitlines()
    bounds = _section_bounds(lines, section)
    if bounds is None:
        _reject_uneditable_section(text, section)
        rendered = [
            f"{key} = {_format_toml_value(value)}"
            for key, value in updates.items()
            if value is not None
        ]
        if rendered:
            if lines and lines[-1].strip():
                lines.append("")
            lines.append(f"[{section}]")
            lines.extend(rendered)
    else:
        start, end = bounds
        kept: list[str] = []
        written: set[str] = set()
        state: _ScanState = (None, 0)
        skipping = False
        for line in lines[start:end]:
            if skipping:
                state = _advance_toml_state(line, state)
                if state == (None, 0):
                    skipping = False
                continue
            if state == (None, 0):
                assign = _KEY_ASSIGN.match(line)
                key = (
                    (assign.group(1) or assign.group(2) or assign.group(3))
                    if assign
                    else None
                )
                if key is not None and key in updates:
                    written.add(key)
                    value = updates[key]
                    if value is not None:
                        kept.append(f"{key} = {_format_toml_value(value)}")
                    state = _advance_toml_state(line, state)
                    skipping = state != (None, 0)
                    continue
            kept.append(line)
            state = _advance_toml_state(line, state)
        for key, value in updates.items():
            if key not in written and value is not None:
                kept.append(f"{key} = {_format_toml_value(value)}")
        lines = [*lines[:start], *kept, *lines[end:]]
    result = "\n".join(lines) + ("\n" if lines else "")
    tomllib.loads(result)
    return result


def remove_toml_section(text: str, section: str) -> str:
    """Remove ``[section]`` and its body from TOML *text*, validating before return.

    Returns *text* unchanged when ``[section]`` is absent. Sibling sections,
    array-of-tables headers, multiline values, and comments are kept intact.
    Raises ``tomllib.TOMLDecodeError`` if the result is not valid TOML.
    """
    lines = text.splitlines()
    bounds = _section_bounds(lines, section)
    if bounds is None:
        _reject_uneditable_section(text, section)
        return text
    start, end = bounds
    kept_before = lines[: start - 1]
    if end == len(lines):
        while kept_before and not kept_before[-1].strip():
            kept_before.pop()
    result_lines = [*kept_before, *lines[end:]]
    result = "\n".join(result_lines) + ("\n" if result_lines else "")
    tomllib.loads(result)
    return result


def run_apply_config_settings(
    *,
    no_lyrics_genres: str | None = None,
    auto_tag_refresh: bool | None = None,
    clear_auto_tag_refresh: bool = False,
    tag_refresh_script: str | None = None,
    environ: Mapping[str, str] | None = None,
    stream: TextIO | None = None,
) -> int:
    """Persist ``[no_lyrics]`` and ``[tag_refresh]`` Dock settings into ``config.toml``."""
    env = os.environ if environ is None else environ
    out = sys.stdout if stream is None else stream
    config_path = ld_tag_refresh.default_config_path(env)
    updated = 0
    failed = 0
    items: list[ld_record.ItemDict] = []
    try:
        loaded = ld_tag_refresh.read_regular_config(config_path)
        text = "" if loaded is None else loaded[0].decode("utf-8")
        existing_doc: Mapping[str, object] = tomllib.loads(text) if text.strip() else {}
        if no_lyrics_genres is not None:
            genres = [g.strip() for g in no_lyrics_genres.split(",") if g.strip()]
            if genres:
                updated_text = update_toml_section(
                    text, "no_lyrics", {"genres": genres}
                )
                if updated_text != text:
                    text = updated_text
                    updated += 1
                    badge = f"{len(genres)}"
                    detail = ", ".join(genres)
                else:
                    badge = "unchanged"
                    detail = f"already {', '.join(genres)}"
                items.append(
                    ld_record.make_item(
                        "[no_lyrics] genres",
                        "ok",
                        badge=badge,
                        detail=detail,
                    )
                )
            else:
                # Removing [no_lyrics] restores album's built-in list; genres = [] disables it.
                updated_text = remove_toml_section(text, "no_lyrics")
                if updated_text != text:
                    text = updated_text
                    updated += 1
                    detail = "removed [no_lyrics] (built-in list)"
                else:
                    detail = "already using built-in list"
                items.append(
                    ld_record.make_item(
                        "[no_lyrics] genres",
                        "ok",
                        badge="default",
                        detail=detail,
                    )
                )
        elif "no_lyrics" in existing_doc:
            items.append(
                ld_record.make_item(
                    "[no_lyrics] genres",
                    "info",
                    badge="kept",
                    detail=(
                        "still set in config.toml (blank in Dock Settings); "
                        "use Clear no-lyrics genres to restore built-in list"
                    ),
                    action=ld_record.run_global(
                        "Clear no-lyrics genres", "clear-no-lyrics-genres"
                    ),
                )
            )
        tr_updates: dict[str, TomlValue] = {}
        if clear_auto_tag_refresh:
            tr_updates["auto"] = None
        elif auto_tag_refresh is not None:
            tr_updates["auto"] = auto_tag_refresh
        if tag_refresh_script is not None:
            cleaned = tag_refresh_script.strip()
            tr_updates["script"] = cleaned if cleaned else None
        if tr_updates:
            updated_text = update_toml_section(text, "tag_refresh", tr_updates)
            if updated_text != text:
                text = updated_text
                updated += 1
                badge = "saved"
                detail = f"Updated keys: {', '.join(sorted(tr_updates))}"
            else:
                badge = "unchanged"
                detail = f"Already up to date: {', '.join(sorted(tr_updates))}"
            items.append(
                ld_record.make_item(
                    "[tag_refresh]",
                    "ok",
                    badge=badge,
                    detail=detail,
                )
            )
        tr_table = existing_doc.get("tag_refresh")
        if (
            not clear_auto_tag_refresh
            and auto_tag_refresh is None
            and isinstance(tr_table, Mapping)
            and tr_table.get("auto") is True
        ):
            items.append(
                ld_record.make_item(
                    "[tag_refresh] auto",
                    "info",
                    badge="kept",
                    detail=(
                        "still enabled in config.toml (unchecked in Dock Settings); "
                        "use Clear auto tag refresh to disable"
                    ),
                    action=ld_record.run_global(
                        "Clear auto tag refresh", "clear-auto-tag-refresh"
                    ),
                )
            )
        if (
            tag_refresh_script is None
            and isinstance(tr_table, Mapping)
            and tr_table.get("script")
        ):
            items.append(
                ld_record.make_item(
                    "[tag_refresh] script",
                    "info",
                    badge="kept",
                    detail=(
                        "still set in config.toml (blank in Dock Settings); "
                        "use Clear tag-refresh script to remove"
                    ),
                    action=ld_record.run_global(
                        "Clear tag-refresh script", "clear-tag-refresh-script"
                    ),
                )
            )
        if updated:
            ensure_private_parent(config_path.parent, PRIVATE_DIR_MODE)
            atomic_write.replace_bytes(
                config_path, text.encode("utf-8"), mode=PRIVATE_FILE_MODE
            )
    except (
        OSError,
        UnicodeDecodeError,
        UnicodeEncodeError,
        tomllib.TOMLDecodeError,
    ) as error:
        failed = 1
        updated = 0
        items = [
            ld_record.make_item(
                "config.toml",
                "fail",
                badge="error",
                detail=f"Could not update {config_path}: {type(error).__name__}",
                action=ld_record.run_global("Repair config", "repair-config"),
            )
        ]
    summary = f"config-settings: {updated} updated · {failed} failed"
    print(summary, file=out, flush=True)
    print(
        ld_record.format_record("Apply config settings", summary, items),
        file=out,
        flush=True,
    )
    return 1 if failed else 0


def resolve_setting_for_apply(
    cli_value: str | None,
    clear_flag: bool,
    stored: Mapping[str, object] | None,
    key: str,
) -> str | None:
    """Resolve one clearable string setting from CLI flags or ``tool-settings.json``."""
    if clear_flag:
        return ""
    if cli_value is not None:
        return cli_value
    if stored is None:
        return None
    value = stored.get(key)
    return value if isinstance(value, str) else None
