"""Board — the live system picture for the Info tab: GPU, RAM, network, system.

Ma measures its own machine (it does not read LA's board). Every section is a list of rows
{title, verdict, ok, kind, ratio, tone}, the same shape LA's applet renders, so the panel can
draw both strips and the info page from one vocabulary.

  gpu_section()      per-GPU used/total MiB + utilisation (nvidia-smi)
  ram_section()      host RAM used/total + disk free
  network_section()  tailscale state + IP, default route / interfaces
  system_section()   git head/dirty, agent.db counts, doctor faults, uptime
"""
import os
import shutil
import subprocess

from . import config


def _run(cmd, timeout=4):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def _row(title, verdict, ok, kind="state", ratio=None, tone=None):
    return {"title": title, "verdict": str(verdict), "ok": bool(ok),
            "kind": kind, "ratio": ratio, "tone": tone}


# etat pour calculer le debit (delta entre deux lectures /proc/net/dev)
_NET_PREV = {"at": 0.0, "iface": {}, }


def _net_rates(ifaces):
    """Return {iface: (rx_bps, tx_bps)} since the previous call, using /proc/net/dev.
    First call returns zeros (no baseline). Tracks only the requested interfaces."""
    import time as _t
    now = _t.time()
    counters = {}
    try:
        with open("/proc/net/dev") as fh:
            for ln in fh:
                if ":" not in ln:
                    continue
                name, rest = ln.split(":", 1)
                name = name.strip()
                if name not in ifaces:
                    continue
                nums = rest.split()
                # rx bytes = field 0, tx bytes = field 8
                counters[name] = (int(nums[0]), int(nums[8]))
    except Exception:
        return {}
    rates = {}
    dt = now - _NET_PREV["at"]
    for name, (rx, tx) in counters.items():
        prx, ptx = _NET_PREV["iface"].get(name, (rx, tx))
        if dt > 0 and _NET_PREV["at"] > 0:
            rates[name] = (max(0, (rx - prx)) / dt, max(0, (tx - ptx)) / dt)
        else:
            rates[name] = (0.0, 0.0)
    _NET_PREV["at"] = now
    _NET_PREV["iface"] = counters
    return rates


def _fmt_rate(bps):
    """Human bytes/s: 0 B/s, 12.3 Ko/s, 1.4 Mo/s..."""
    b = float(bps)
    for unit in ("o/s", "Ko/s", "Mo/s", "Go/s"):
        if b < 1024.0 or unit == "Go/s":
            return ("%.0f %s" % (b, unit)) if unit == "o/s" else ("%.1f %s" % (b, unit))
        b /= 1024.0
    return "%.1f Go/s" % b


# etat pour ollama cloud (cache long : limite 10 req/min cote ollama)
_OLLAMA_CACHE = {"at": 0.0, "data": None}


def _ollama_fetch():
    """Balance + 24h usage from the Ollama Cloud API, using MA's own key
    (config.secret('ollama_cloud')). Cached 120s: the API allows 10 req/min and
    this is display data — polling every 5s would get rate-limited."""
    import time as _t
    now = _t.time()
    if now - _OLLAMA_CACHE["at"] < 120 and _OLLAMA_CACHE["data"] is not None:
        return _OLLAMA_CACHE["data"]
    from . import config
    key = config.secret("ollama_cloud")
    if not key:
        return None
    import urllib.request, json
    out = {"balance": None, "usage": None}
    try:
        req = urllib.request.Request("https://ollama.com/api/balance",
                                     headers={"Authorization": "Bearer " + str(key)})
        out["balance"] = json.load(urllib.request.urlopen(req, timeout=10))
    except Exception:
        pass
    try:
        req = urllib.request.Request("https://ollama.com/api/usage?range=24h",
                                     headers={"Authorization": "Bearer " + str(key)})
        out["usage"] = json.load(urllib.request.urlopen(req, timeout=10))
    except Exception:
        pass
    _OLLAMA_CACHE["at"] = now
    _OLLAMA_CACHE["data"] = out
    return out


def _fmt_reset(iso):
    """ISO reset time -> 'dans 1h12 (04/12 06:00Z)', so time-left is obvious."""
    import datetime
    try:
        t = datetime.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except Exception:
        return str(iso)
    now = datetime.datetime.now(datetime.timezone.utc)
    s = int((t - now).total_seconds())
    if s <= 0:
        rel = "imminent"
    elif s < 3600:
        rel = "dans %dmin" % max(1, s // 60)
    elif s < 86400:
        rel = "dans %dh%02d" % (s // 3600, (s % 3600) // 60)
    else:
        rel = "dans %dj%02dh" % (s // 86400, (s % 86400) // 3600)
    return "%s (%sZ)" % (rel, t.strftime("%d/%m %H:%M"))


def ollama_section():
    rows = []
    data = _ollama_fetch()
    if not data:
        rows.append(_row("ollama", "clé absente", False))
        return {"name": "OLLAMA CLOUD", "icon": "🌊", "rows": rows}
    bal = data.get("balance") or {}
    inc = bal.get("included") or {}
    if "session" in inc:
        s = inc["session"]
        pct = s.get("remaining_percent", 0)
        rows.append(_row("session", "%d%% restant · reset %s" % (round(pct), _fmt_reset(s.get("resets_at", ""))),
                         pct > 10, kind="bar", ratio=pct / 100.0))
        w = inc.get("weekly") or {}
        if w:
            wpct = w.get("remaining_percent", 0)
            rows.append(_row("semaine", "%d%% restant · reset %s" % (round(wpct), _fmt_reset(w.get("resets_at", ""))),
                             wpct > 10, kind="bar", ratio=wpct / 100.0))
    elif "balance_usd" in inc:
        left = inc.get("balance_usd", 0)
        allow = inc.get("allowance_usd", 0)
        rows.append(_row("crédits", "$%.2f / $%.2f" % (left, allow), left > 0,
                         kind="bar", ratio=(left / allow) if allow else 0))
    purch = bal.get("purchased") or {}
    if purch.get("balance_usd"):
        rows.append(_row("acheté", "$%.2f" % purch["balance_usd"], True))
    usage = data.get("usage") or {}
    tot = (usage.get("totals") or {}).get("request_count")
    if tot is not None:
        rows.append(_row("requêtes 24h", "%s" % f"{tot:,}".replace(",", " "), True))
    return {"name": "OLLAMA CLOUD", "icon": "🌊", "rows": rows}


# cache partage pour les soldes providers (limites API : 120s suffit pour de l'info)
_CREDIT_CACHE = {}


def _cache_json(key, ttl, fetch):
    import time as _t
    now = _t.time()
    c = _CREDIT_CACHE.get(key)
    if c and now - c["at"] < ttl:
        return c["data"]
    try:
        data = fetch()
    except Exception:
        data = None
    _CREDIT_CACHE[key] = {"at": now, "data": data}
    return data


def _fetch_json(url, headers, timeout=10):
    import urllib.request, json
    req = urllib.request.Request(url, headers=headers)
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def _fmt_big(n):
    """158848 -> '158,8 K', 4100000000 -> '4,10 Md'."""
    n = float(n)
    for div, suf in ((1e9, "Md"), (1e6, "M"), (1e3, "K")):
        if n >= div:
            return ("%.2f %s" % (n / div, suf)).replace(".", ",")
    return "%.0f" % n


def _provider_base(name, fallback):
    from . import config
    return (config.section("providers").get(name) or {}).get("base_url") or fallback


def deepseek_section():
    from . import config
    key = config.secret("deepseek")
    rows = []
    if not key:
        rows.append(_row("deepseek", "clé absente", False))
        return {"name": "DEEPSEEK", "icon": "🐋", "rows": rows}
    base = _provider_base("deepseek", "https://api.deepseek.com/v1")
    host = base.rsplit("/v1", 1)[0]

    def fetch():
        return _fetch_json(host + "/user/balance", {"Authorization": "Bearer " + str(key)})
    d = _cache_json("deepseek", 120, fetch)
    if not d:
        rows.append(_row("deepseek", "indisponible", False))
        return {"name": "DEEPSEEK", "icon": "🐋", "rows": rows}
    infos = d.get("balance_infos") or [{}]
    b = infos[0]
    left = b.get("total_balance", "?")
    cur = b.get("currency", "")
    avail = d.get("is_available", False)
    rows.append(_row("solde", "%s %s" % (left, cur), avail))
    if not avail:
        rows.append(_row("état", "non crédité", False))
    return {"name": "DEEPSEEK", "icon": "🐋", "rows": rows}


def xiaomi_section():
    from . import config
    key = config.secret("xiaomi_tokenplan")
    rows = []
    if not key:
        rows.append(_row("xiaomi", "clé absente", False))
        return {"name": "XIAOMI TOKEN PLAN", "icon": "🟠", "rows": rows}
    base = _provider_base("xiaomi-tokenplan", "https://token-plan-sgp.xiaomimimo.com/v1")

    def fetch():
        return _fetch_json(base.rstrip("/") + "/platform/token_plan", {"Authorization": "Bearer " + str(key)})
    d = _cache_json("xiaomi", 120, fetch)
    if not d:
        rows.append(_row("xiaomi", "indisponible", False))
        return {"name": "XIAOMI TOKEN PLAN", "icon": "🟠", "rows": rows}
    plan = d.get("plan_code", "?")
    q = d.get("quota") or {}
    total = q.get("total_credits", 0)
    used = q.get("used_credits", 0)
    rem = q.get("remaining_credits", 0)
    pct = (rem / total * 100.0) if total else 0
    rows.append(_row("%s" % plan, "%d%% restant" % round(pct), pct > 10,
                     kind="bar", ratio=pct / 100.0))
    rows.append(_row("crédits", "%s / %s utilisés" % (_fmt_big(used), _fmt_big(total)), True))
    per = d.get("period") or {}
    if per.get("end_at"):
        rows.append(_row("échéance", per["end_at"][:10], True))
    return {"name": "XIAOMI TOKEN PLAN", "icon": "🟠", "rows": rows}


def gpu_section():
    rows = []
    out = _run(["nvidia-smi", "--query-gpu=index,name,memory.used,memory.total,utilization.gpu",
                "--format=csv,noheader,nounits"])
    for ln in out.splitlines():
        parts = [p.strip() for p in ln.split(",")]
        if len(parts) < 5:
            continue
        idx, name, used, total, util = parts[:5]
        try:
            used_i, total_i, util_i = int(used), int(total), int(util)
        except ValueError:
            continue
        ratio = (used_i / total_i) if total_i else None
        rows.append(_row("%s %s" % (idx, name),
                         "%d/%d MiB · %d%%" % (used_i, total_i, util_i),
                         True, "ratio", ratio, "share"))
    if not rows:
        rows.append(_row("gpu", "nvidia-smi indisponible", False))
    return {"name": "GPU", "icon": "🧠", "rows": rows}


def ram_section():
    mem_total = mem_avail = None
    try:
        for ln in open("/proc/meminfo"):
            if ln.startswith("MemTotal:"):
                mem_total = int(ln.split()[1]) // 1024
            elif ln.startswith("MemAvailable:"):
                mem_avail = int(ln.split()[1]) // 1024
    except OSError:
        pass
    rows = []
    if mem_total:
        used = mem_total - (mem_avail or 0)
        rows.append(_row("ram", "%d / %d Mo" % (used, mem_total), True,
                         "ratio", used / mem_total if mem_total else None, "share"))
    else:
        rows.append(_row("ram", "inconnu", False))
    try:
        du = shutil.disk_usage(os.path.expanduser("~"))
        used_gb = (du.total - du.free) / 1e9
        total_gb = du.total / 1e9
        rows.append(_row("disque", "%.0f / %.0f Go" % (used_gb, total_gb), True,
                         "ratio", (used_gb / total_gb) if total_gb else None, "share"))
    except OSError:
        pass
    return {"name": "RAM", "icon": "💾", "rows": rows}


def _tailscale():
    out = _run(["tailscale", "status", "--json"], timeout=6)
    if not out:
        return None
    import json
    try:
        d = json.loads(out)
    except Exception:
        return None
    state = d.get("BackendState", "down")
    ips = (d.get("Self") or {}).get("TailscaleIPs") or []
    ip = ips[0] if ips else "-"
    return state, ip


def network_section():
    rows = []
    ts = _tailscale()
    # interfaces a suivre pour le debit : l'interface tailscale + l'interface par defaut
    watch = []
    if ts:
        state, ip = ts
        rows.append(_row("tailscale", "%s · %s" % (state, ip), state == "Running"))
        watch.append("tailscale0")
    else:
        rows.append(_row("tailscale", "absent", False))
    # primary interface + ipv4
    out = _run(["sh", "-c", "ip -4 route get 1.1.1.1 2>/dev/null"])
    dev = ""
    if out:
        toks = out.split()
        src = ""
        if "dev" in toks:
            dev = toks[toks.index("dev") + 1]
            watch.append(dev)
        if "src" in toks:
            src = toks[toks.index("src") + 1]
        if dev:
            rows.append(_row("route", "%s · %s" % (dev, src or "-"), True))
    # debit en direct (delta /proc/net/dev) sur les interfaces surveillees
    if watch:
        rates = _net_rates(watch)
        parts = []
        for itf in watch:
            if itf in rates and (rates[itf][0] or rates[itf][1]):
                rx, tx = rates[itf]
                parts.append("%s ↓%s ↑%s" % (itf, _fmt_rate(rx), _fmt_rate(tx)))
        if parts:
            rows.append(_row("débit", " · ".join(parts), True))
        else:
            rows.append(_row("débit", "inactif", True))
    return {"name": "RÉSEAU", "icon": "🌐", "rows": rows}


def tokens_section():
    """Conso réelle de jetons (usage_log) : aujourd'hui, détail, par provider, cumul."""
    rows = []
    try:
        import datetime as _dt
        from . import agentdb
        c = agentdb.conn()
        day0 = _dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        calls, pt, ct, tt = c.execute(
            "SELECT COUNT(*), COALESCE(SUM(prompt_tokens),0),"
            " COALESCE(SUM(completion_tokens),0), COALESCE(SUM(total_tokens),0)"
            " FROM usage_log WHERE ts>=?", (day0,)).fetchone()
        rows.append(_row("aujourd'hui", "%s jetons · %d appels"
                         % (_fmt_big(tt), calls), True))
        rows.append(_row("entrée/sortie", "%s / %s" % (_fmt_big(pt), _fmt_big(ct)), True))
        for prov, n in c.execute(
                "SELECT provider, SUM(total_tokens) FROM usage_log WHERE ts>=?"
                " GROUP BY provider ORDER BY SUM(total_tokens) DESC LIMIT 3",
                (day0,)).fetchall():
            rows.append(_row(prov or "?", _fmt_big(n), True))
        acalls, att = c.execute(
            "SELECT COUNT(*), COALESCE(SUM(total_tokens),0) FROM usage_log").fetchone()
        rows.append(_row("cumul", "%s jetons · %d appels" % (_fmt_big(att), acalls), True))
    except Exception as e:
        rows.append(_row("usage", "erreur: %s" % e, False))
    return {"name": "TOKENS", "icon": "🔢", "rows": rows}


def system_section():
    rows = []
    root = config.root()
    head = _run(["git", "-C", root, "rev-parse", "--short", "HEAD"])
    dirty = _run(["git", "-C", root, "status", "--porcelain"])
    ndirty = len([l for l in dirty.splitlines() if l.strip()]) if dirty else 0
    if head:
        rows.append(_row("git", "%s · %s" % (head, ("%d dirty" % ndirty) if ndirty else "clean"),
                         ndirty == 0))
    try:
        from . import agentdb
        c = agentdb.conn()
        skills = c.execute("SELECT count(*) FROM skills").fetchone()[0]
        projects = c.execute("SELECT count(*) FROM projects").fetchone()[0]
        rows.append(_row("agent.db", "%d skills · %d projets" % (skills, projects), True))
    except Exception:
        rows.append(_row("agent.db", "erreur", False))
    try:
        from . import doctor
        dr = doctor.run()
        ok = dr["faults"] == 0
        rows.append(_row("doctor", "%d faute%s · %d avertis." %
                         (dr["faults"], "" if dr["faults"] == 1 else "s", dr["warns"]), ok))
    except Exception as e:
        rows.append(_row("doctor", "erreur: %s" % e, False))
    try:
        up = float(open("/proc/uptime").read().split()[0])
        h = int(up // 3600)
        rows.append(_row("uptime", "%dh %02dm" % (h, int((up % 3600) // 60)), True))
    except Exception:
        pass
    return {"name": "SYSTÈME", "icon": "📋", "rows": rows}


def sections():
    return [gpu_section(), ram_section(), ollama_section(), xiaomi_section(),
            deepseek_section(), tokens_section(), network_section(), system_section()]
