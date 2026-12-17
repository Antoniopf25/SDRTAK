"""
Small JSON settings files in the output directory.

Written by the dashboard's request threads and read by anything else, so
writes are serialized and go through a temp file plus rename: a reader never
sees half a file.
"""

import json
import os
import threading
import time

_LOCK = threading.Lock()


def read(path: str, default: dict) -> dict:
    """The stored object, or `default` if the file is missing or broken."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return default
    return data if isinstance(data, dict) else default


def update(path: str, change, default: dict) -> dict:
    """Read, pass to `change(data) -> data`, write back. Returns what was written."""
    with _LOCK:
        data = change(read(path, default))
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True, ensure_ascii=False)
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                # Windows refuses while another process has the file open
                if attempt == 4:
                    os.remove(tmp)
                    raise
                time.sleep(0.05)
        return data
