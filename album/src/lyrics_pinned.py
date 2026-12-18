"""One name held to one file while a step writes it: re-exported from `ak_pinned`.

Aliasing this module to `ak_pinned` ensures callers and tests share the same pin context
variable and error type. Nothing here prints.
"""

from __future__ import annotations

import sys

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
import ak_pinned
from ak_pinned import _PIN as _PIN
from ak_pinned import FileIdentity as FileIdentity
from ak_pinned import PinnedFileError as PinnedFileError
from ak_pinned import pinned as pinned
from ak_pinned import refuse_unless_pinned as refuse_unless_pinned

sys.modules[__name__] = ak_pinned
