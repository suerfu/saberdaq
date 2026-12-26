"""Viewer settings kept between sessions: ~/.config/saberdaq/viewer.json

The GUI stores recent files, the live address, browser folders, module settings, display
options and the window geometry in a plain JSON dictionary. Errors are never fatal: a
missing or broken file reads as {} and a failed save is silently ignored, so settings are a
convenience only.
"""

import json
import os

PATH = os.path.join(os.path.expanduser("~"), ".config", "saberdaq", "viewer.json")


def load(path=None):
    """Returns the saved settings as a dict ({} if the file is missing or not valid JSON)."""
    try:
        with open(path or PATH) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(data, path=None):
    """Writes the settings dict as JSON; errors are ignored.

    The data is first written to a temporary file and then renamed over the old one, so an
    interrupted save never leaves a half-written settings file.
    """
    path = path or PATH
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)
    except OSError:
        pass
