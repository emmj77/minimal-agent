"""Doctor — Ma's self-diagnosis. No side effects: it only measures and reports faults.

Each check returns {id, title, ok, detail, warn}. `warn` faults are informational (a server
that is down is not a harness fault). `run()` returns the full list plus the hard-fault count,
mirroring LA's 'doctor : N faute'. Callable from the CLI (python -m engine.doctor) and
from the panel's Info tab.
"""
import os
import shutil
import sqlite3
import subprocess

from . import config


def _home(p):
    return os.path.expanduser(p) if isinstance(p, str) and p.startswith("~") else p


def _check(id, title, ok, detail="", warn=False):
    return {"id": id, "title": title, "ok": bool(ok), "detail": detail, "warn": bool(warn)}


def _config_ok():
    try:
        # force a full load; raises on YAML error
        config.get("shell", "interpreter", None)
        return _check("config", "config", True, "ma_config.yaml loaded")
    except Exception as e:
        return _check("config", "config", False, "config load failed: %s" % e)


def _agentdb():
    try:
        from . import agentdb
        c = agentdb.conn()
        skills = c.execute("SELECT count(*) FROM skills").fetchone()[0]
        projects = c.execute("SELECT count(*) FROM projects").fetchone()[0]
        templates = c.execute("SELECT count(*) FROM templates").fetchone()[0]
        ok = skills > 0 and templates >= 3
        return _check("agent.db", "agent.db",
                      ok, "%d skills · %d projets · %d templates" % (skills, projects, templates))
    except Exception as e:
        return _check("agent.db", "agent.db", False, "agent.db error: %s" % e)


def _tooldb():
    p = config.abspath(config.get("tools", "db_path", "state/tool.db"), "state/tool.db")
    if not os.path.exists(p):
        return _check("tool.db", "tool.db", False, "state/tool.db absent")
    try:
        c = sqlite3.connect(p)
        n = c.execute("SELECT count(*) FROM tools").fetchone()[0]
        c.close()
        return _check("tool.db", "tool.db", n > 0, "%d tools" % n)
    except Exception as e:
        return _check("tool.db", "tool.db", False, "tool.db error: %s" % e)


def _landrun():
    tool = str(config.get("sandbox", "tool", "landrun"))
    # chercher dans le PATH ET dans les emplacements fixes : le service systemd (webapi)
    # n'a pas ~/.local/bin dans son PATH, mais le binaire y est — le doctor doit donner
    # le meme verdict quel que soit son lanceur (shell, service, CLI).
    cands = [shutil.which(tool)]
    base = tool
    if not os.path.isabs(base):
        cands += [os.path.expanduser("~/.local/bin/" + base),
                  os.path.expanduser("~/bin/" + base),
                  "/usr/local/bin/" + base, "/usr/bin/" + base]
    path = next((p for p in cands if p and os.path.exists(p)), None)
    if not path:
        return _check("landrun", "landrun", False, "%s introuvable (PATH + emplacements fixes)" % tool)
    return _check("landrun", "landrun", os.access(path, os.X_OK), path)


def _guard():
    on = config.get("guard", "enabled", False)
    rmt = config.get("guard", "rm_to_trash", False)
    return _check("guard", "guard", on and rmt,
                  "enabled=%s rm→trash=%s" % (on, rmt))


def _secrets():
    """No real key material in ma_config.yaml: every credentials entry is a `secret:` name."""
    bad = []
    secrets = config.section("secrets") or {}
    for name, val in (secrets.items() if isinstance(secrets, dict) else []):
        s = str(val)
        if s.startswith(("sk-", "ghp_", "AIza", "xai-", "gsk_")) and len(s) > 20:
            bad.append(name)
    return _check("secrets", "secrets", not bad,
                  "ok (names only)" if not bad else "clés en clair: %s" % ", ".join(bad))


def _disk():
    du = shutil.disk_usage(os.path.expanduser("~"))
    free_gb = round(du.free / 1e9, 1)
    return _check("disk", "disque", free_gb > 2.0, "%s Go libres" % free_gb,
                  warn=free_gb <= 2.0)


def _servers():
    """Warn-only: are the core local model servers reachable?"""
    from . import stats
    lst = config.get("servers", "liste", []) or []
    down = []
    for s in lst:
        if not s.get("port"):
            continue
        if not stats.port_up(s["port"]):
            down.append(s.get("name", str(s["port"])))
    ok = not down
    return _check("servers", "serveurs", ok,
                  "tous up" if ok else "down: %s" % ", ".join(down), warn=True)


def _git():
    root = config.root()
    # fichiers de travail normaux (le build avance version.txt, etc.) : un dirty qui ne touche
    # QUE ceux-ci n'est pas une faute — c'est le cycle normal build→commit.
    benign = {"android/version.txt"}
    try:
        r = subprocess.run(["git", "-C", root, "status", "--porcelain"],
                           capture_output=True, text=True, timeout=5)
        changed = [l[3:].strip() for l in r.stdout.splitlines() if l.strip()]
        real = [f for f in changed if f not in benign]
        head = subprocess.run(["git", "-C", root, "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, timeout=5).stdout.strip()
        if real:
            return _check("git", "git", True, "%s · dirty %d" % (head or "?", len(real)), warn=True)
        return _check("git", "git", True, "%s %s" % (head or "?", "clean" if not changed else "clean (build files)"))
    except Exception as e:
        return _check("git", "git", False, "git error: %s" % e, warn=True)


def _webapi():
    """The HTTP door the phone reaches: is :8771 accepting, and is it served by a
    PERSISTENT unit (systemd --user service), not a throwaway hermes scope?
    A webapi running inside a hermes-worker scope is killed at cleanup → update
    downloads fail after a while. This catches both the down case and the scope trap."""
    port = config.get("web", "port", 8771)
    try:
        from . import stats
        up = stats.port_up(port)
    except Exception:
        up = False
    if not up:
        return _check("webapi", "webapi", False,
                      "port %s down — l'app ne peut pas télécharger" % port)
    # trouver le PID qui écoute, puis son cgroup
    scope = ""
    try:
        r = subprocess.run(["ss", "-ltnpH"], capture_output=True, text=True, timeout=4)
        for line in r.stdout.splitlines():
            if ":%s " % port in line or ":%s\t" % port in line:
                import re
                m = re.search(r"pid=(\d+)", line)
                if m:
                    with open("/proc/%s/cgroup" % m.group(1)) as fh:
                        cg = fh.read()
                    import re as _re
                    sc = _re.search(r"[^/]+\.(service|scope)", cg)
                    scope = sc.group(0) if sc else ""
                    break
    except Exception:
        pass
    if scope.endswith(".scope") and "hermes" in scope:
        return _check("webapi", "webapi", False,
                      "tourne dans un scope jetable (%s) — mourra au cleanup" % scope)
    return _check("webapi", "webapi", True, "port %s up (%s)" % (port, scope or "?"),
                  warn=not scope.endswith(".service"))


def _apk():
    """The APK the phone downloads: exists, signed with a real key (not debug),
    and served identical to what was built (integrity)."""
    apk = str(config.abspath(str(config.get("web", "apk", "android/app/build/outputs/apk/debug/app-debug.apk")),
                         "android/app/build/outputs/apk/debug/app-debug.apk"))
    if not os.path.exists(apk):
        return _check("apk", "apk", False, "APK absente (%s)" % os.path.basename(apk), warn=True)
    # signature : apksigner si dispo, sinon on lit le META-INF (v1) / APK Signing Block (v2+)
    signed = False
    signer = ""
    try:
        cands = []
        sdk = os.path.expanduser("~/Applications/android-sdk/build-tools")
        if os.path.isdir(sdk):
            for d in sorted(os.listdir(sdk)):
                p = os.path.join(sdk, d, "apksigner")
                if os.path.exists(p):
                    cands.append(p)
        if cands:
            r = subprocess.run([cands[-1], "verify", "--print-certs", apk],
                               capture_output=True, text=True, timeout=15)
            out = r.stdout + r.stderr
            signed = r.returncode == 0 and "CN=" in out
            import re
            m = re.search(r"certificate DN: (.+)", out)
            signer = m.group(1) if m else ""
            # debug key has CN=Android Debug
            if signed and "Android Debug" in signer:
                return _check("apk", "apk", False,
                              "signée en DEBUG (source inconnue) : %s" % signer)
    except Exception:
        pass
    if not signed:
        return _check("apk", "apk", False, "signature non vérifiable", warn=True)
    return _check("apk", "apk", True, "signée : %s" % signer)


def _webapi_serves_apk():
    """If the webapi is up, does /apk serve byte-identical to the built APK?"""
    port = config.get("web", "port", 8771)
    apk = str(config.abspath(str(config.get("web", "apk", "android/app/build/outputs/apk/debug/app-debug.apk")),
                         "android/app/build/outputs/apk/debug/app-debug.apk"))
    try:
        from . import stats
        if not stats.port_up(port):
            return _check("apk_serve", "apk servi", False, "webapi down, /apk injoignable", warn=True)
    except Exception:
        return _check("apk_serve", "apk servi", False, "stats indispo", warn=True)
    if not os.path.exists(apk):
        return _check("apk_serve", "apk servi", False, "APK source absente", warn=True)
    try:
        import hashlib
        import urllib.request
        want = hashlib.sha256(open(apk, "rb").read()).hexdigest()
        with urllib.request.urlopen("http://127.0.0.1:%s/apk" % port, timeout=8) as resp:
            got = hashlib.sha256(resp.read()).hexdigest()
        ok = want == got
        return _check("apk_serve", "apk servi", ok,
                      "identique" if ok else "différent de la source (APK servi obsolète)")
    except Exception as e:
        return _check("apk_serve", "apk servi", False, "erreur: %s" % e, warn=True)


def run():
    checks = [_config_ok(), _agentdb(), _tooldb(), _landrun(), _guard(),
              _secrets(), _disk(), _servers(), _apk(), _git(),
              _webapi(), _webapi_serves_apk()]
    faults = [c for c in checks if not c["ok"] and not c["warn"]]
    warns = [c for c in checks if not c["ok"] and c["warn"]]
    return {"checks": checks, "faults": len(faults), "warns": len(warns),
            "ok": len(faults) == 0}


if __name__ == "__main__":
    r = run()
    for c in r["checks"]:
        mark = "OK " if c["ok"] else ("!! " if not c["warn"] else "~  ")
        print("%s %-12s %s" % (mark, c["title"], c["detail"]))
    print("\n%d faute%s, %d avertissement%s"
          % (r["faults"], "" if r["faults"] == 1 else "s",
             r["warns"], "" if r["warns"] == 1 else "s"))
