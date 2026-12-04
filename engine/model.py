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
        "provider": prov_name,
        "base_url": str(prov.get("base_url", "")).rstrip("/"),
        "key": str(config.secret(prov.get("secret", ""), "") or ""),
        "model": model,
        "temperature": temperature,
        "timeout": timeout,
        "effort": effort,
    }


def _resolve(role):
    r = config.section("roles").get(role) or {}
    prov = config.get("roles", role + ".provider") or r.get("provider")
    mod = config.get("roles", role + ".model") or r.get("model")
    eff = config.get("roles", role + ".effort") or None
    return _spec_from(prov, mod, r.get("temperature", 0.2), r.get("timeout", 120), eff)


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
        payload = json.load(resp)
    msg = payload["choices"][0]["message"]
    # some providers expose the chain of thought as `reasoning` or `reasoning_content`
    reasoning = msg.get("reasoning") or msg.get("reasoning_content") or ""
    if reasoning:
        msg = dict(msg)
        msg["_reasoning"] = reasoning            # internal key, not sent back to any API
    return msg, payload.get("usage") or {}


def _attempts(role, model, effort):
    """Ordered list of provider specs to try for a role, with safe fallbacks."""
    attempts = []
    if model:
        curated_spec = _spec_for(model)
        if curated_spec:
            if effort:
                curated_spec["effort"] = effort
            attempts.append(curated_spec)
        else:                               # unknown id: try it on the role's provider
            s = dict(_resolve(role))
            s["model"] = model
            if effort:
                s["effort"] = effort
            attempts.append(s)
        attempts.append(_resolve(role))     # role's own model as a safety net
    else:
        s = _resolve(role)
        if effort:
            s["effort"] = effort
        attempts.append(s)
    fb = _fallback(role)
    if fb and fb.get("base_url"):
        attempts.append(fb)
    r = config.section("roles").get(role) or {}
    fb2 = r.get("fallback2")
    if fb2 and fb2.get("base_url", True):
        attempts.append(_spec_from(fb2.get("provider"), fb2.get("model"),
                                    r.get("temperature", 0.2), r.get("timeout", 120)))
    return attempts


def chat(messages, tools=None, tool_choice=None, role="orchestrator", model=None, effort=None):
    """One chat completion for a role.

    `model`/`effort` override the role defaults (the orchestrator dictates them per worker
    task). A dictated `model` is resolved to its OWN provider (from the curated list), so
    a gemini/xiaomi/local model goes to the right endpoint. If it fails, retry with the
    role's own model before giving up — a bad model id never crashes the worker."""
    first_err = None
    for spec in _attempts(role, model, effort):
        try:
            msg, usage = _post(spec, messages, tools, tool_choice)
            _count_tokens(usage, spec, role)
            return msg
        except Exception as err:
            if first_err is None:
                first_err = err
    raise first_err


def chat_stream(messages, tools=None, tool_choice=None, role="orchestrator",
                model=None, effort=None):
    """Stream a chat completion token-by-token. Yields ('text', chunk) for each content
    delta, then ('reasoning', chunk) is NOT yielded live (kept simple) — instead ends with
    ('done', full_message_dict). Falls back to a normal call if the stream errors.

    Uses http.client so we read the SSE body incrementally (urllib buffers whole bodies)."""
    import http.client
    from urllib.parse import urlparse
    first_err = None
    for spec in _attempts(role, model, effort):
        try:
            url = spec["base_url"] + "/chat/completions"
            u = urlparse(url)
            body = {"model": spec["model"], "messages": messages,
                    "temperature": spec["temperature"], "stream": True,
                    "stream_options": {"include_usage": True}}
            if spec.get("effort") in EFFORTS:
                body["reasoning_effort"] = spec["effort"]
            if tools:
                body["tools"] = tools
                body["tool_choice"] = tool_choice or "auto"
            data = json.dumps(body).encode()
            headers = {"Content-Type": "application/json"}
            if spec["key"]:
                headers["Authorization"] = "Bearer " + spec["key"]
            conn_cls = (http.client.HTTPSConnection if u.scheme == "https"
                        else http.client.HTTPConnection)
            path = u.path + ("?" + u.query if u.query else "")
            conn = conn_cls(u.netloc, timeout=spec["timeout"])
            conn.request("POST", path, body=data, headers=headers)
            resp = conn.getresponse()
            if resp.status != 200:
                raise RuntimeError("stream HTTP %s" % resp.status)
            full = ""
            reason = ""
            usage = None           # providers that include usage in the stream fill this
            tool_acc = {}          # index -> {id, type, function:{name, arguments}}
            for raw in resp:
                line = raw.decode("utf-8", "ignore").strip()
                if not line or not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    j = json.loads(payload)
                    if j.get("usage"):
                        usage = j["usage"]
                    delta = j["choices"][0].get("delta") or {}
                except Exception:
                    continue
                # some providers stream the chain-of-thought as reasoning/_content
                rc = delta.get("reasoning") or delta.get("reasoning_content")
                if rc:
                    reason += rc
                chunk = delta.get("content")
                if chunk:
                    full += chunk
                    yield ("text", chunk)
                for tc in (delta.get("tool_calls") or []):
                    idx = tc.get("index", 0)
                    slot = tool_acc.setdefault(idx, {"id": "", "type": "function",
                                                     "function": {"name": "", "arguments": ""}})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["function"]["arguments"] += fn["arguments"]
            conn.close()
            done = {"role": "assistant", "content": full}
            if reason:
                done["_reasoning"] = reason
            if tool_acc:
                done["tool_calls"] = [tool_acc[i] for i in sorted(tool_acc)]
            # tokens: use the provider's usage if streamed, else estimate (~4 chars/token)
            if usage:
                _count_tokens(usage, spec, role)
            else:
                pchars = sum(len(str(m.get("content", ""))) for m in messages)
                from . import ui as _ui
                _ui.add_tokens(pchars // 4, len(full) // 4)
            yield ("done", done)
            return
        except Exception as err:
            if first_err is None:
                first_err = err
            continue
    # every provider failed to stream -> raise so caller can fall back to chat()
    raise first_err


def _count_tokens(usage, spec=None, role=None):
    """Accumulate token usage into the shared UI state and log the REAL tokens
    (response.usage, solution n°3) into agent.db. Best-effort, never fatal.

    ollama-cloud caches identical prompt prefixes AUTOMATICALLY (no cache_control needed):
    a repeated prefix returns `prompt_tokens_details.cached_tokens > 0` and those tokens are
    ~10x cheaper. We read that field so the counter reflects what is really billed, instead
    of showing the full (inflated) prompt size."""
    if not usage:
        return
    pt = int(usage.get("prompt_tokens", 0) or 0)
    ct = int(usage.get("completion_tokens", 0) or 0)
    tt = int(usage.get("total_tokens", 0) or (pt + ct))
    cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0)
    try:
        from . import ui
        ui.add_tokens(pt, ct, cached=cached)
    except Exception:
        pass
    try:
        from . import agentdb
        agentdb.usage_add(role, (spec or {}).get("provider", ""),
                          (spec or {}).get("model", ""), pt, ct, tt, cached=cached)
    except Exception:
        pass


def curated():
    """The curated list of models (from ma_config `models`): [{id, provider, tags}]."""
    return list(config.section("models") or [])


def _spec_for(model_id):
    """Resolve a provider spec for a curated model id (for direct calls)."""
    for m in curated():
        if m.get("id") == model_id:
            prov = config.section("providers").get(m.get("provider")) or {}
            return _spec_from(m.get("provider"), model_id,
                              prov.get("temperature", 0.2), prov.get("timeout", 120))
    return None

