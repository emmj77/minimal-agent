"""Model client: one OpenAI-compatible chat call. All settings come from config."""
import json
import urllib.request

from . import config


def chat(messages, tools=None, tool_choice=None):
    """One chat completion. Returns the assistant message dict (role/content/tool_calls)."""
    base = str(config.get("model", "base_url", "")).rstrip("/")
    key = str(config.get("model", "api_key", "") or "")
    model = str(config.get("model", "model", "local"))
    temperature = config.get("model", "temperature", 0.2)
    timeout = config.get("model", "timeout", 120)

    body = {"model": model, "messages": messages, "temperature": temperature}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = tool_choice or "auto"
    data = json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(base + "/chat/completions", data=data,
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        out = json.load(resp)
    return out["choices"][0]["message"]
