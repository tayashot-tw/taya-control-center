"""Atomic local snapshots with bounded Windows sharing-violation retries."""
import json
import os
from pathlib import Path
import tempfile
import time


def replace_file(source, target):
    for attempt in range(9):
        try:
            os.replace(source, target)
            return
        except OSError as exc:
            if not (isinstance(exc, PermissionError) or getattr(exc, 'winerror', None) in (5, 32, 33)) or attempt == 8:
                raise
            time.sleep(min(.01 * 2**attempt, .16))


def atomic_json(path, value):
    path = Path(path)
    # Serialize before touching disk. A corrupt/nonfinite snapshot never replaces a good one.
    raw = json.dumps(value, ensure_ascii=False, indent=2, default=str, allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + '.', suffix='.partial', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        replace_file(name, path)
    finally:
        try:
            Path(name).unlink(missing_ok=True)
        except OSError:
            pass
