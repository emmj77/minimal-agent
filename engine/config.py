"""Single config loader. Nothing in the codebase hardcodes a path or a setting:
every value comes from ma_config.yaml, looked up here.

Secrets (API keys) live apart, in secrets.yaml (chmod 600, gitignored), reached
through secret(). The config only names which secret a provider uses — it never
holds a key itself. That keeps ma_config safe to version.

Location bootstrap: the config lives at <project>/ma_config.yaml by default; the
MA_CONFIG env var can point elsewhere. Secrets: <project>/secrets.yaml, MA_SECRETS
override. These are the ONLY paths the code computes.
"""
import json
import os

import yaml

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CACHE = None
_SECRETS = None
_OVR = None
_OVR_MTIME = None


def _load():
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    path = os.environ.get("MA_CONFIG", os.path.join(_ROOT, "ma_config.yaml"))
    with open(path, "r", encoding="utf-8") as fh:
        _CACHE = yaml.safe_load(fh) or {}
    return _CACHE


def _overrides():
    """Live overrides written by the applet (state/overrides.json). Reloaded when the
    file's mtime changes, so a UI change takes effect without restarting the daemon."""
    global _OVR, _OVR_MTIME
    path = os.path.join(_ROOT, "state", "overrides.json")
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return {}
    if _OVR is not None and mt == _OVR_MTIME:
        return _OVR
    try:
        with open(path, "r", encoding="utf-8") as fh:
            _OVR = json.load(fh) or {}
    except Exception:
        _OVR = {}
    _OVR_MTIME = mt
    return _OVR


def _load_secrets():
    """Read API keys from the single .env at <project>/.env (chmod 600, gitignored).
    Replaces the old secrets.yaml: every KEY=VALUE line becomes {KEY: VALUE}.
    MA_ENV overrides the path; a legacy secrets.yaml is merged as a fallback."""
    global _SECRETS
    if _SECRETS is not None:
        return _SECRETS
    sec = {}
    env_path = os.environ.get("MA_ENV", os.path.join(_ROOT, ".env"))
    try:
        with open(env_path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                sec[k.strip()] = v.strip()
    except FileNotFoundError:
        pass
    # fallback transitoire : ancien secrets.yaml s'il existe encore
    legacy = os.environ.get("MA_SECRETS", os.path.join(_ROOT, "secrets.yaml"))
    if os.path.exists(legacy):
        try:
            with open(legacy, "r", encoding="utf-8") as fh:
                for k, v in (yaml.safe_load(fh) or {}).items():
                    sec.setdefault(str(k).upper(), v)
        except Exception:
            pass
    _SECRETS = sec
    return _SECRETS


def get(section, key, default=None):
    """Read config[section][key], with a live override and a default. Supports dotted keys
    that descend nested maps (e.g. key 'orchestrator.effort' -> config[section]['orchestrator']['effort'])."""
    ovr = _overrides()
    k = "%s.%s" % (section, key)
    if k in ovr:
        return ovr[k]
    sec = _load().get(section) or {}
    if key in sec:                       # literal key wins
        return sec[key]
    node = sec                           # else walk the dotted path
    for part in str(key).split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return default
    return node


def top(key, default=None):
    """Read a top-level scalar config key (not inside a section), with override."""
    ovr = _overrides()
    if key in ovr:
        return ovr[key]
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
    """Read one API key from .env by name (case-insensitive: 'ollama_cloud' == 'OLLAMA_CLOUD')."""
    sec = _load_secrets()
    if name in sec:
        return sec[name]
    up = str(name).upper()
    if up in sec:
        return sec[up]
    return sec.get(str(name).lower(), default)
