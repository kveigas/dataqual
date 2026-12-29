from __future__ import annotations

import os
import time
from pathlib import Path

RETRY_DELAYS = (0.02, 0.05, 0.1, 0.2, 0.4, 0.8)


def replace_path(source: Path, target: Path) -> None:
    """Rename atomically, waiting out short-lived locks.

    On Windows a virus scanner or indexer can hold a newly written file open for a moment,
    and renaming it or its folder then fails with PermissionError. A lasting permission
    problem is still raised after the last attempt.
    """
    for delay in RETRY_DELAYS:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(delay)
    os.replace(source, target)
