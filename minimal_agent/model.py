"""Model client: one OpenAI-compatible chat call, resolved by ROLE.

A role (orchestrator, worker) maps to a provider+model in ma_config.yaml, with an
optional fallback. The provider gives the base_url; the key is pulled from
secrets.yaml by name. Nothing here is hardcoded — no URL, no key, no model name.

`effort` is the model's reasoning level (none|low|medium|high), sent as the standard
`reasoning_effort` field. A caller (orchestrator dictating a worker) can override the
model and effort per task.
"""
import json
import urllib.request

from . import config

EFFORTS = ("none", "low", "medium", "high")


def _spec_from(prov_name, model, temperature, timeout, effort=None):
    prov = config.section("providers").get(prov_name) or {}
    return {
        "base_url": str(prov.get("base_url", "")).rstrip("/"),
        "key": str(config.secret(prov.get("secret", ""), "") or ""),
        "model": model,
        "temperature": temperature,
        "timeout": timeout,
        "effort": effort,
    }


def _resolve(role):
    r = config.section("roles").get(role) or {}
    return _spec_from(r.get("provider"), r.get("model"),
                      r.get("temperature", 0.2), r.get("timeout", 120))


def _fallback(role):
    r = config.section("roles").get(role) or {}
    fb = r.get("fallback")
    if not fb:
        return None
    return _spec_from(fb.get("provider"), fb.get("model"),
                      r.get("temperature", 0.2), r.get("timeout", 120))


def _post(spec, messages, tools, tool_choice):
    body = {"model": spec["model"], "messages": messages,
            "temperature": spec["temperature"]}
    if spec.get("effort") in EFFORTS:
        body["reasoning_effort"] = spec["effort"]
    if tools:
        body["tools"] = tools
        body["tool_choice"] = tool_choice or "auto"
    data = json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    if spec["key"]:
        headers["Authorization"] = "Bearer " + spec["key"]
    req = urllib.request.Request(spec["base_url"] + "/chat/completions",
                                 data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=spec["timeout"]) as resp:
        return json.load(resp)["choices"][0]["message"]


def chat(messages, tools=None, tool_choice=None, role="orchestrator", model=None, effort=None):
    """One chat completion for a role.

    `model`/`effort` override the role defaults (the orchestrator dictates them per worker
    task). If a dictated model fails (e.g. unknown id -> 404), retry with the role's own
    model before giving up — a bad model name never crashes the worker."""
    base = _resolve(role)
    attempts = []
    if model or effort:
        s = dict(base)
        if model:
            s["model"] = model
        if effort:
            s["effort"] = effort
        attempts.append(s)
        attempts.append(dict(base))          # role's own model as a safety net
    else:
        attempts.append(dict(base))
    fb = _fallback(role)
    if fb and fb.get("base_url"):
        attempts.append(fb)

    first_err = None
    for spec in attempts:
        try:
            return _post(spec, messages, tools, tool_choice)
        except Exception as err:
            if first_err is None:
                first_err = err
    raise first_err


_AVAILABLE = None


def available(role="orchestrator"):
    """Model ids the role's provider exposes (cached). Falls back to configured role models."""
    global _AVAILABLE
    if _AVAILABLE is not None:
        return _AVAILABLE
    spec = _resolve(role)
    ids = []
    try:
        req = urllib.request.Request(spec["base_url"] + "/models",
                                     headers={"Authorization": "Bearer " + spec["key"]})
        with urllib.request.urlopen(req, timeout=15) as resp:
            ids = sorted(m["id"] for m in json.load(resp).get("data", []))
    except Exception:
        ids = []
    if not ids:                             # offline: at least the configured ones
        for r in config.section("roles").values():
            for k in ("model",):
                if r.get(k):
                    ids.append(r[k])
            if r.get("fallback", {}).get("model"):
                ids.append(r["fallback"]["model"])
        ids = sorted(set(ids))
    _AVAILABLE = ids
    return ids

