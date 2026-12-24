"""The header line that labels a ``.lrc`` as made by a machine, and its reader.

The transcribe and sync tools write it, and every tool reads it here; `lyrics_sidecar`
re-exports both names, so the rest of the tool takes them from there. Pure: no I/O.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from lyrics_lrc import holds_timed_line
from lyrics_source import Source

#: The header lines that label a ``.lrc`` as made by a machine, and the source each names.
#: Every place that treats a machine-made file apart reads this table, so a new label
#: needs only its row here.
MACHINE_LABELS: Mapping[str, Source] = MappingProxyType(
    {
        "[by:machine transcript]": Source.MACHINE_TRANSCRIPT,
        "[by:machine timed]": Source.MACHINE_TIMED,
    }
)


# fuzz-target
def machine_label(text: str) -> Source | None:
    """The source a ``.lrc``'s header labels it with, else None.

    The header is every line before the first one `parse_lrc` reads a stamp from. A
    header line labels the file when, stripped at both ends, it is a key of
    `MACHINE_LABELS`. The transcribe tool ends its header with its own stamp pattern,
    so on hand-edited input the two tools can disagree; on every file transcribe
    writes they agree, which a test pins against that tool's bundled sample. The sync
    tool has no reader of its own: it takes its by-line from this function, through
    `plan_sidecars`. A text with no stamped line has no header, so no label.
    """
    header: list[str] = []
    for line in text.splitlines():
        if holds_timed_line(line):
            return next(
                (MACHINE_LABELS[h] for h in header if h in MACHINE_LABELS), None
            )
        header.append(line.strip())
    return None
