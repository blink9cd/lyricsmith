"""Link-safe recursive directory deletion: re-exported from `ak_delete`."""

from __future__ import annotations

import sys

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
import ak_delete
from ak_delete import DeleteFolder as DeleteFolder
from ak_delete import Lstat as Lstat
from ak_delete import StatLike as StatLike
from ak_delete import TreeChangedError as TreeChangedError
from ak_delete import chosen_delete as chosen_delete
from ak_delete import delete_tree as delete_tree
from ak_delete import is_folder as is_folder
from ak_delete import is_link as is_link
from ak_delete import same_folder as same_folder

sys.modules[__name__] = ak_delete
