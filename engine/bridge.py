"""The bridge: is the app a skill drives open, and does the server inside it answer?

Autonomous port of LA's tool_engine_cli_bridge.bridge_call, wired only to engine.config.
A machine that answers over HTTP (krita) or a socket (blender addon, others) is reached
by name:op; every network fault comes back as ok=False, never an exception.
"""
import json
import re
import socket
import time

from . import config


def _setting(name, key, fallback=None):
    """_setting("krita", "port"): one field of machine.<name>, or the fallback."""
    machine = config.get("machine", name)
    if isinstance(machine, dict):
        value = machine.get(key)
        return fallback if value in (None, "") else value
    return fallback


def bridge_port(name):
    """bridge_port("blender"): the port that bridge listens on, or None."""
    value = _setting(name, "port")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def bridge_alive(port, host="127.0.0.1", wait=0.35):
    """bridge_alive(9876): does something answer there, right now?"""
    try:
        with socket.create_connection((host, int(port)), timeout=wait):
            return True
    except (OSError, ValueError, TypeError):
        return False


def bridge_state(name):
    """bridge_state("krita"): {'name','state'(up/closed/stale/unknown),'why'} — one line."""
    key = str(name or "").strip().lower()
    if not key:
        return {"name": "", "state": "unknown", "why": "no bridge is declared"}
    port = bridge_port(key)
    if not port:
        return {"name": key, "state": "unknown", "why": "no port is declared for %s" % key}
    if bridge_alive(port):
        return {"name": key, "state": "up", "why": "answers on port %s" % port}
    return {"name": key, "state": "closed",
            "why": "nothing answers on port %s — %s is not open" % (port, key)}


def _answer(ok, result, why):
    """The three-field shape every transport returns."""
    return {"ok": bool(ok), "result": result, "why": why}


def bridge_call(name, op, args=None, timeout=None, label=""):
    """bridge_call("blender", "mesh.dissolve_faces", {}): one op over the bridge.

    Returns {'ok': bool, 'result': str, 'why': str}; a network fault is ok=False, never raised.
    """
    name = str(name or "").strip().lower()
    op = str(op)
    port = bridge_port(name)
    if not port:
        return _answer(False, "", "fault: machine.%s.port is empty" % name)
    way = str(_setting(name, "transport", "socket") or "socket").strip().lower()
    if way == "http":                         # krita: one verb per request, same shape back
        return _bridge_http(name, port, op, args, timeout)
    if name == "blender":                     # the addon speaks {type, params}
        return _bridge_blender(port, op, dict(args or {}), timeout)
    return _bridge_socket(name, port, op, args, timeout)


def _bridge_http(name, port, op, args, timeout):
    """_bridge_http(...): http bridges answer {action, params} with one json body."""
    import urllib.error
    import urllib.request
    where = "http://127.0.0.1:%s/command" % port
    body = json.dumps({"action": op, "params": dict(args or {})}).encode()
    ask = urllib.request.Request(where, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(ask, timeout=float(timeout or 60)) as back:
            got = json.loads(back.read().decode() or "{}")
    except urllib.error.HTTPError as fault:   # the bridge answered: its body says why
        try:
            got = json.loads(fault.read().decode() or "{}")
        except (ValueError, OSError):
            got = {"status": "error", "error": "http %s" % fault.code}
    except (urllib.error.URLError, OSError, ValueError) as fault:
        return _answer(False, "", "fault: %s does not answer on %s (%s)" % (name, port, fault))
    if str(got.get("status") or "") != "ok":
        return _answer(False, "", "fault: %s" % (got.get("error") or got.get("status") or "refused"))
    rest = {key: value for key, value in got.items() if key != "status"}
    return _answer(True, json.dumps(rest, ensure_ascii=False), "")


def _bridge_socket(name, port, op, args, timeout):
    """_bridge_socket(...): generic machine — send {op, args}\\n, read one json line, need ok."""
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=float(timeout or 30)) as door:
            door.sendall((json.dumps({"op": op, "args": dict(args or {})}) + "\n").encode())
            answer = door.makefile("r", encoding="utf-8").readline().strip()
    except (OSError, ValueError) as fault:
        return _answer(False, "", "fault: %s does not answer on %s (%s)" % (name, port, fault))
    try:
        got = json.loads(answer or "{}")
    except ValueError:
        return _answer(False, "", "fault: the bridge answered something that is not json")
    if not got.get("ok"):
        return _answer(False, "", "fault: %s" % (got.get("why") or "refused"))
    result = got.get("result")
    return _answer(True, result if isinstance(result, str) else json.dumps(result), "")


# ---------------------------------------------------------------- blender
# The addon (blender_mcp_addon.py) speaks {type, params} and answers {status, result}.
# A catalogue op is not one of its verbs: it becomes an execute_code whose order is
# BUILT here, never written by the model. Blender checks the arguments.
_BLENDER_NATIVE = frozenset({
    "ping", "get_scene_info", "get_world_state_snapshot", "get_addon_info", "get_object_info",
    "list_scene_items", "get_viewport_screenshot", "pick_viewport_object", "execute_code",
    "describe_node_type", "bpy_api_lookup", "drain_human_activity", "export_scene",
})
_BLENDER_OP = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")

_BLENDER_ORDER = '''import bpy, json
args = json.loads(%r)
rna = bpy.ops.%s.get_rna_type()
props = {p.identifier: p for p in rna.properties if p.identifier != "rna_type"}
unknown = sorted(k for k in args if k not in props)
kw = {}
for k, v in args.items():
    if k not in props:
        continue
    kind = props[k].type
    if kind == "BOOLEAN":
        v = str(v).strip().lower() in ("1", "true", "oui", "yes", "on")
    elif kind == "INT":
        v = int(v)
    elif kind == "FLOAT":
        v = float(v)
    else:
        v = str(v)
    kw[k] = v
ret = bpy.ops.%s(**kw)
print(json.dumps({"op": %r, "sent": kw, "unknown": unknown, "return": sorted(ret)}, ensure_ascii=False))
'''


def _blender_plain(value):
    """_blender_plain("true"): the addon expects real types, the model writes text."""
    if not isinstance(value, str):
        return value
    word = value.strip()
    if word.lower() in ("true", "false"):
        return word.lower() == "true"
    if re.match(r"^-?\d+$", word):
        return int(word)
    if re.match(r"^-?\d+\.\d+$", word):
        return float(word)
    return value


def _blender_order(op, args):
    """_blender_order("object.shade_smooth", {...}): the code blender will run, one op, checked args."""
    return _BLENDER_ORDER % (json.dumps(args or {}, ensure_ascii=False), op, op, op)


def _bridge_read(door, limit=8_000_000):
    """_bridge_read(door): the addon writes json and keeps the socket open — read until it parses."""
    buffer = b""
    while len(buffer) < limit:
        try:
            chunk = door.recv(65536)
        except OSError:
            break
        if not chunk:
            break
        buffer += chunk
        try:
            return json.loads(buffer.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
    try:
        return json.loads(buffer.decode("utf-8", "replace"))
    except ValueError:
        return None


def _bridge_blender(port, op, args, timeout):
    """_bridge_blender(...): one verb of the addon, or one catalogue op turned into a checked call."""
    if op in _BLENDER_NATIVE:
        ask = {"type": op, "params": {key: _blender_plain(value) for key, value in args.items()}}
    elif _BLENDER_OP.match(op):
        ask = {"type": "execute_code", "params": {"code": _blender_order(op, args)}}
    else:
        return _answer(False, "", "refusal: %s is not an op name" % op)
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=float(timeout or 30)) as door:
            door.settimeout(float(timeout or 30))
            door.sendall(json.dumps(ask, ensure_ascii=False).encode("utf-8"))
            got = _bridge_read(door)
    except (OSError, ValueError) as fault:
        return _answer(False, "", "fault: blender does not answer on %s (%s)" % (port, fault))
    if not isinstance(got, dict):
        return _answer(False, "", "fault: the addon answered something that is not json")
    status = str(got.get("status") or "").strip().lower()
    if status not in ("success", "ok"):
        return _answer(False, "", "fault: %s" % (got.get("message") or got.get("error") or status or "refused"))
    result = got.get("result")
    if isinstance(result, dict) and "executed" in result:      # execute_code: its stdout is the result
        result = result.get("result")
    return _answer(True, result if isinstance(result, str) else json.dumps(result, ensure_ascii=False), "")
