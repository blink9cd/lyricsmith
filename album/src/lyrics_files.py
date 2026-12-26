"""Atomic, confirmed file and link primitives: re-exported from `ak_files`.

Aliasing this module to `ak_files` keeps module-level test seams (such as `FOLDERS_SYNC`,
`LINKS_READ_EXTENDED`, `_NO_FOLLOW`, `write_confirmed`, `replace_atomically`, and
`refuse_unless_pinned`) unified between lyricsmith and album_kit. Does not import mutagen.
"""

from __future__ import annotations

import os as os
import sys

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
import ak_files
from ak_files import FOLDERS_SYNC as FOLDERS_SYNC
from ak_files import LINK_REFUSED as LINK_REFUSED
from ak_files import LINKS_READ_EXTENDED as LINKS_READ_EXTENDED
from ak_files import NAME_MAX as NAME_MAX
from ak_files import RECORD_ERRORS as RECORD_ERRORS
from ak_files import _NO_FOLLOW as _NO_FOLLOW
from ak_files import _look as _look
from ak_files import _refuse_unless_regular as _refuse_unless_regular
from ak_files import NotRegularFileError as NotRegularFileError
from ak_files import OpenMode as OpenMode
from ak_files import OutsideRunFolderError as OutsideRunFolderError
from ak_files import SwappedFileError as SwappedFileError
from ak_files import fit_name as fit_name
from ak_files import inside_run_folder as inside_run_folder
from ak_files import is_link_entry as is_link_entry
from ak_files import open_regular as open_regular
from ak_files import plain_target as plain_target
from ak_files import read_flags as read_flags
from ak_files import read_link as read_link
from ak_files import read_regular as read_regular
from ak_files import read_regular_with_mode as read_regular_with_mode
from ak_files import refuse_unless_pinned as refuse_unless_pinned
from ak_files import replace_atomically as replace_atomically
from ak_files import replace_with_link as replace_with_link
from ak_files import stat_regular as stat_regular
from ak_files import sync_folder as sync_folder
from ak_files import truncate_utf8 as truncate_utf8
from ak_files import write_confirmed as write_confirmed

sys.modules[__name__] = ak_files
