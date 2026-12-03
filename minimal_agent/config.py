"""Single config loader. Nothing in the codebase hardcodes a path or a setting:
every value comes from ma_config.yaml, looked up here.

Location bootstrap: the config lives at <project>/ma_config.yaml by default; the
MA_CONFIG env var can point elsewhere. This is the ONLY path the code computes.
"""
import os

import yaml

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CACHE = None


def _load():
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    path = os.environ.get("MA_CONFIG", os.path.join(_ROOT, "ma_config.yaml"))
    with open(path, "r", encoding="utf-8") as fh:
        _CACHE = yaml.safe_load(fh) or {}
    return _CACHE


def get(section, key, default=None):
    """Read config[section][key] with a default."""
    return (_load().get(section) or {}).get(key, default)


def section(name):
    """Read a whole section as a dict."""
    return _load().get(name) or {}


def reload():
    """Drop the cache (tests / config edits)."""
    global _CACHE
    _CACHE = None
