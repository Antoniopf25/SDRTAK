"""
Known devices: the user's own phones, cars, routers, drones...

`<output>/known_devices.json` maps an entity key (see utils/entities.py) to the
name the user gave it. Known devices raise no alerts and can be hidden.
"""

import os
from datetime import datetime

from . import jsonstore

FILENAME = "known_devices.json"
MAX_NAME = 60


def path_for(output_dir):
    return os.path.join(output_dir, FILENAME)


def load(output_dir):
    """{entity key: {"name", "added"}}"""
    return {k: v for k, v in jsonstore.read(path_for(output_dir), {}).items()
            if isinstance(v, dict)}


def add(output_dir, key, name):
    """Add or rename a device."""
    if not isinstance(key, str) or ":" not in key or len(key) > 200:
        raise ValueError("bad device key")
    name = " ".join(str(name or "").split())[:MAX_NAME] or key.split(":", 1)[1]

    def change(data):
        added = (data.get(key) or {}).get("added")
        data[key] = {"name": name, "added": added or
                     datetime.now().isoformat(timespec="seconds")}
        return data
    return jsonstore.update(path_for(output_dir), change, {})[key]


def remove(output_dir, key):
    def change(data):
        data.pop(key, None)
        return data
    jsonstore.update(path_for(output_dir), change, {})
