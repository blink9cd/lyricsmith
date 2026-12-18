"""Typed JSON manifest field readers: re-exported from `ak_manifest_fields`."""

from __future__ import annotations

import sys

import lyrics_located  # noqa: F401 - puts the shared libraries on sys.path
import ak_manifest_fields
from ak_manifest_fields import Fields as Fields
from ak_manifest_fields import file_name as file_name
from ak_manifest_fields import malformed as malformed
from ak_manifest_fields import member as member
from ak_manifest_fields import number_value as number_value
from ak_manifest_fields import real_value as real_value
from ak_manifest_fields import relative_path as relative_path
from ak_manifest_fields import text_value as text_value

sys.modules[__name__] = ak_manifest_fields
