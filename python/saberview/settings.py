"""Viewer settings kept between sessions: ~/.config/saberdaq/viewer.json"""

import json
import os

PATH = os.path.join(os.path.expanduser("~"), ".config", "saberdaq", "viewer.json")


def load(path=None):
    try:
        with open(path or PATH) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(data, path=None):
    path = path or PATH
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)
    except OSError:
        pass
