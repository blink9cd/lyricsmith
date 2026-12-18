"""The argparse types of the sweep's options: a count, a number of seconds, a path.

Delegates `positive_int`, `seconds`, and `absolute_path` to `ak_sweep_base`. Nothing
here reads a file or prints; only `absolute_path` reads the working directory and HOME.
"""

from __future__ import annotations

import sweep_located  # noqa: F401 - puts album and the libraries on sys.path
from ak_sweep_base import absolute_path as absolute_path
from ak_sweep_base import positive_int as positive_int
from ak_sweep_base import seconds as seconds
