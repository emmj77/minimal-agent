"""Model client: one OpenAI-compatible chat call, resolved by ROLE.

A role (orchestrator, worker) maps to a provider+model in ma_config.yaml, with an
optional fallback. The provider gives the base_url; the key is pulled from
secrets.yaml by name. Nothing here is hardcoded — no URL, no key, no model name.
"""
import json
import urllib.request

from . import config


def _spec_from(prov_name, model, temperature, timeout):
    prov = config.section("providers").get(prov_name) or {}
    return {
        "base_url": str(prov.get("base_url", "")).rstrip("/"),
        "key": str(config.secret(prov.get("secret", ""), "") or ""),
        "model": model,
        "temperature": temperature,
        "timeout": timeout,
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


def chat(messages, tools=None, tool_choice=None, role="orchestrator"):
    """One chat completion for a role. Falls back once if the primary fails."""
    spec = _resolve(role)
    try:
        return _post(spec, messages, tools, tool_choice)
    except Exception as primary_err:
        fb = _fallback(role)
        if not fb or not fb.get("base_url"):
            raise
        try:
            return _post(fb, messages, tools, tool_choice)
        except Exception:
            raise primary_err
