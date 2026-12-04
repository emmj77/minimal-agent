"""google_oauth — Google OAuth 2.0 (installed-app flow) in pure stdlib.

No google-api-python-client, no pip: this opens the browser, catches the
redirect on a throwaway localhost server, exchanges the code for tokens, and
refreshes them when they expire. One token file, chmod 600, covers every Google
service we ask scopes for (Gmail first, then Calendar/Drive).

Files:
  secrets/google_oauth.json   client_id + client_secret (the "installed" JSON)
  secrets/google_token.json   access + refresh token (never commit)
"""
import http.server
import json
import os
import secrets as _secrets
import socket
import threading
import time
import urllib.parse
import urllib.request

from . import config

SCOPES = {
    "gmail": "https://www.googleapis.com/auth/gmail.modify",
    "gmail_read": "https://www.googleapis.com/auth/gmail.readonly",
    "calendar": "https://www.googleapis.com/auth/calendar",
    "drive": "https://www.googleapis.com/auth/drive.readonly",
}

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def _client_path():
    return config.abspath("secrets/google_oauth.json", "secrets/google_oauth.json")


def _token_path():
    return config.abspath("secrets/google_token.json", "secrets/google_token.json")


def _client():
    # priorité : variables GOOGLE_* du .env unique ; sinon l'ancien JSON
    cid = config.secret("GOOGLE_CLIENT_ID")
    if cid:
        return {
            "client_id": cid,
            "client_secret": config.secret("GOOGLE_CLIENT_SECRET", ""),
            "auth_uri": config.secret("GOOGLE_AUTH_URI", "https://accounts.google.com/o/oauth2/auth"),
            "token_uri": config.secret("GOOGLE_TOKEN_URI", TOKEN_URL),
            "redirect_uris": [u for u in config.secret("GOOGLE_REDIRECT_URIS", "").split(",") if u],
        }
    with open(_client_path()) as fh:
        d = json.load(fh)
    return d.get("installed") or d.get("web") or d


def available():
    if config.secret("GOOGLE_CLIENT_ID"):
        return True
    return os.path.exists(_client_path())


def _load_token():
    # priorité : le .env unique
    if config.secret("GOOGLE_REFRESH_TOKEN"):
        try:
            exp = float(config.secret("GOOGLE_TOKEN_EXPIRES_AT", "") or 0)
        except (TypeError, ValueError):
            exp = 0.0
        return {
            "access_token": config.secret("GOOGLE_ACCESS_TOKEN", ""),
            "refresh_token": config.secret("GOOGLE_REFRESH_TOKEN", ""),
            "scope": config.secret("GOOGLE_TOKEN_SCOPE", ""),
            "token_type": config.secret("GOOGLE_TOKEN_TYPE", "Bearer"),
            "expires_at": exp,
        }
    try:
        with open(_token_path()) as fh:
            return json.load(fh)
    except Exception:
        return None


_ENV_KEYS = ("GOOGLE_ACCESS_TOKEN", "GOOGLE_REFRESH_TOKEN", "GOOGLE_TOKEN_SCOPE",
             "GOOGLE_TOKEN_TYPE", "GOOGLE_TOKEN_EXPIRES_AT", "GOOGLE_TOKEN_EXPIRES_IN",
             "GOOGLE_REFRESH_TOKEN_EXPIRES_IN")


def _save_token(tok):
    """Met à jour les lignes GOOGLE_* du .env unique (source de vérité). Repli JSON si absent."""
    env_path = os.environ.get("MA_ENV", config.abspath(".env", ".env"))
    if os.path.exists(env_path):
        vals = {
            "GOOGLE_ACCESS_TOKEN": tok.get("access_token", ""),
            "GOOGLE_REFRESH_TOKEN": tok.get("refresh_token", ""),
            "GOOGLE_TOKEN_SCOPE": tok.get("scope", ""),
            "GOOGLE_TOKEN_TYPE": tok.get("token_type", "Bearer"),
            "GOOGLE_TOKEN_EXPIRES_AT": tok.get("expires_at", ""),
            "GOOGLE_TOKEN_EXPIRES_IN": tok.get("expires_in", ""),
            "GOOGLE_REFRESH_TOKEN_EXPIRES_IN": tok.get("refresh_token_expires_in", ""),
        }
        lines = []
        with open(env_path) as fh:
            lines = fh.readlines()
        seen = set()
        out = []
        for ln in lines:
            k = ln.split("=", 1)[0].strip() if "=" in ln else None
            if k in vals:
                out.append("%s=%s\n" % (k, vals[k]))
                seen.add(k)
            else:
                out.append(ln)
        for k, v in vals.items():
            if k not in seen:
                out.append("%s=%s\n" % (k, v))
        tmp = env_path + ".tmp"
        with open(tmp, "w") as fh:
            fh.writelines(out)
        os.chmod(tmp, 0o600)
        os.replace(tmp, env_path)
        return
    # repli : ancien JSON
    p = _token_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(tok, fh)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def authorize(scope_names=("gmail",), open_browser=True):
    """Run the installed-app flow. Returns the token dict (also saved).

    Opens the consent page in the browser; the user consents; Google redirects to
    http://localhost:<port>/ with ?code=...; we exchange it for tokens.
    """
    c = _client()
    scopes = [SCOPES.get(s) or s for s in scope_names]
    port = _free_port()
    redirect_uri = "http://localhost:%d/" % port
    state = _secrets.token_urlsafe(16)
    got = {"code": None, "error": None, "done": threading.Event()}

    params = {
        "client_id": c["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "access_type": "offline",         # -> refresh_token
        "prompt": "consent",              # force refresh_token on repeat runs
        "state": state,
    }
    url = AUTH_URL + "?" + urllib.parse.urlencode(params)

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] != state:
                self.send_response(400); self.end_headers(); self.wfile.write(b"state mismatch"); got["error"] = "state"; got["done"].set(); return
            if "code" in q:
                got["code"] = q["code"][0]
                body = b"<h2>Ma Agent connecte a Google.</h2><p>Tu peux fermer cet onglet.</p>"
            else:
                got["error"] = q.get("error", ["?"])[0]
                body = b"<h2>Refuse.</h2>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)
            got["done"].set()

    srv = http.server.HTTPServer(("127.0.0.1", port), H)
    t = threading.Thread(target=srv.handle_request, daemon=True)
    t.start()

    if open_browser:
        import webbrowser
        webbrowser.open(url)
    print("[google] consent URL:\n%s\n" % url, flush=True)

    got["done"].wait(timeout=300)
    srv.server_close()
    if not got["code"]:
        raise RuntimeError("autorisation Google echouee: %s" % (got["error"] or "timeout"))

    tok = _exchange(c, got["code"], redirect_uri)
    _save_token(tok)
    return tok


def _exchange(c, code, redirect_uri):
    data = urllib.parse.urlencode({
        "code": code,
        "client_id": c["client_id"],
        "client_secret": c["client_secret"],
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode()
    req = urllib.request.Request(TOKEN_URL, data=data,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as r:
        tok = json.loads(r.read().decode())
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 60
    return tok


def access_token():
    """Return a valid access token, refreshing if needed. None if not authorized."""
    tok = _load_token()
    if not tok:
        return None
    if tok.get("expires_at", 0) > time.time() and tok.get("access_token"):
        return tok["access_token"]
    rt = tok.get("refresh_token")
    if not rt:
        return None
    c = _client()
    data = urllib.parse.urlencode({
        "client_id": c["client_id"],
        "client_secret": c["client_secret"],
        "refresh_token": rt,
        "grant_type": "refresh_token",
    }).encode()
    req = urllib.request.Request(TOKEN_URL, data=data,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as r:
        new = json.loads(r.read().decode())
    tok["access_token"] = new["access_token"]
    tok["expires_at"] = time.time() + int(new.get("expires_in", 3600)) - 60
    if new.get("refresh_token"):
        tok["refresh_token"] = new["refresh_token"]
    _save_token(tok)
    return tok["access_token"]


def status():
    tok = _load_token()
    return {"available": available(), "authorized": bool(tok and tok.get("refresh_token")),
            "expires_at": (tok or {}).get("expires_at")}


if __name__ == "__main__":
    import sys
    names = sys.argv[1].split(",") if len(sys.argv) > 1 else ["gmail"]
    authorize(names)
    print("connecte. status:", status())
