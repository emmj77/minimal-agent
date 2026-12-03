"""Single config loader. Nothing in the codebase hardcodes a path or a setting:
every value comes from ma_config.yaml, looked up here.

Secrets (API keys) live apart, in secrets.yaml (chmod 600, gitignored), reached
through secret(). The config only names which secret a provider uses — it never
holds a key itself. That keeps ma_config safe to version.

Location bootstrap: the config lives at <project>/ma_config.yaml by default; the
MA_CONFIG env var can point elsewhere. Secrets: <project>/secrets.yaml, MA_SECRETS
override. These are the ONLY paths the code computes.
"""
import os

import yaml

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CACHE = None
_SECRETS = None


def _load():
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    path = os.environ.get("MA_CONFIG", os.path.join(_ROOT, "ma_config.yaml"))
    with open(path, "r", encoding="utf-8") as fh:
        _CACHE = yaml.safe_load(fh) or {}
    return _CACHE


def _load_secrets():
    global _SECRETS
    if _SECRETS is not None:
        return _SECRETS
    path = os.environ.get("MA_SECRETS", os.path.join(_ROOT, "secrets.yaml"))
    try:
        with open(path, "r", encoding="utf-8") as fh:
            _SECRETS = yaml.safe_load(fh) or {}
    except FileNotFoundError:
        _SECRETS = {}
    return _SECRETS


def get(section, key, default=None):
    """Read config[section][key] with a default."""
    return (_load().get(section) or {}).get(key, default)


def top(key, default=None):
    """Read a top-level scalar config key (not inside a section)."""
    return _load().get(key, default)


def root():
    """Project root (the dir containing ma_config.yaml / the package)."""
    return _ROOT


def abspath(value, default):
    """Resolve a possibly-relative path from config against the project root."""
    p = value or default
    return p if os.path.isabs(p) else os.path.join(_ROOT, p)


def section(name):
    """Read a whole section as a dict."""
    return _load().get(name) or {}


def secret(name, default=None):
    """Read one API key from secrets.yaml by name."""
    return _load_secrets().get(name, default)


def reload():
    """Drop both caches (tests / config edits)."""
    global _CACHE, _SECRETS
    _CACHE = None
    _SECRETS = None
