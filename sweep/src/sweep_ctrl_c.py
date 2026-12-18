"""Finishing a step through Ctrl-C: an action the sweep must not leave half done.

Delegates `finished_despite_ctrl_c` to `ak_sweep_base`. Nothing here prints.
"""

from __future__ import annotations

import sweep_located  # noqa: F401 - puts album and the libraries on sys.path
from ak_sweep_base import finished_despite_ctrl_c as finished_despite_ctrl_c
