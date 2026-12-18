"""The tool's exit codes, and how a run, a strip or an undo turns its report into one.

Re-exports generic exit codes and helpers from `ak_exit` while keeping lyricsmith's
paste/expansion-specific exit codes (`EXIT_PASTE_*`). Nothing here prints.
"""

from __future__ import annotations

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
from ak_exit import EXIT_CANNOT_RUN as EXIT_CANNOT_RUN
from ak_exit import EXIT_INTERRUPTED as EXIT_INTERRUPTED
from ak_exit import EXIT_OK as EXIT_OK
from ak_exit import EXIT_RECORD_NOT_WRITTEN as EXIT_RECORD_NOT_WRITTEN
from ak_exit import EXIT_TRACK_ERRORS as EXIT_TRACK_ERRORS
from ak_exit import REPORT_NOT_WRITTEN as REPORT_NOT_WRITTEN
from ak_exit import FinishedReport as FinishedReport
from ak_exit import ReportNotWrittenError as ReportNotWrittenError
from ak_exit import _standard_streams as _standard_streams
from ak_exit import last_notice as last_notice
from ak_exit import lost_report_exit as lost_report_exit
from ak_exit import quiet_failed_streams as quiet_failed_streams
from ak_exit import report_exit as report_exit
from ak_exit import report_not_written as report_not_written
from ak_exit import report_writes as report_writes
from ak_exit import to_null_device as to_null_device

#: A paste or an expansion only (`lyrics_paste_mode`, `lyrics_expand_mode`): the track
#: refused by its guards, nothing written.
EXIT_PASTE_REFUSED = 4
#: A paste or an expansion only: its run was made, but its one track errored.
EXIT_PASTE_ERROR = 5
#: A paste only: not written, the paste not sung or not lyrics to write. A code of its
#: own, so no crash or other failure (exit 1 among them) is ever read as not sung.
EXIT_PASTE_NOT_SUNG = 6
