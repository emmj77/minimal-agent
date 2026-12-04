"""MA mouth: HTTP TTS service on voice.tts_port, backed by the in-process Phonon engine.

GET  /health                     -> liveness + engine info
POST /voice_text {"text": "..."} -> synthesise to a wav under the audio dir and
                                    answer "speech : <path>" (the contract callers expect).
"""
from __future__ import annotations

import contextlib
import json
import os
import time
import uuid
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from . import config

_TTS = None


@contextlib.contextmanager
def _quiet_stderr():
    """Silence the onnxruntime schema-registration spam on stderr during model load."""
    try:
        saved = os.dup(2)
    except OSError:
        yield
        return
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, 2)
        yield
    finally:
        os.dup2(saved, 2)
        os.close(saved)
        os.close(devnull)


def _tts():
    global _TTS
    if _TTS is None:
        with _quiet_stderr():
            from .phonon_tts import PhononTTS
            _TTS = PhononTTS()
    return _TTS


def _audio_dir():
    d = str(config.get("voice", "audio_dir", "state/audio") or "state/audio")
    p = config.abspath(d, "state/audio")
    os.makedirs(p, exist_ok=True)
    return p


def _trim(folder, keep):
    """Keep only the newest `keep` wav files in the audio folder (bounded disk)."""
    if keep <= 0:
        return
    try:
        wavs = sorted(os.path.join(folder, n) for n in os.listdir(folder) if n.endswith(".wav"))
    except OSError:
        return
    for old in wavs[:-keep]:
        try:
            os.remove(old)
        except OSError:
            pass


def _say(text):
    text = str(text or "").strip()
    if not text:
        raise RuntimeError("nothing to say")
    pcm, sr = _tts().synth_wav(text)
    if pcm.size == 0:
        raise RuntimeError("empty synthesis")
    folder = _audio_dir()
    name = "tts-%d-%s.wav" % (int(time.time() * 1000), uuid.uuid4().hex[:6])
    path = os.path.join(folder, name)
    raw = (np.clip(pcm, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(raw)
    _trim(folder, int(config.get("voice", "keep", 50) or 50))
    return "speech : %s" % path


class _Service(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _answer(self, code, payload, kind="application/json; charset=utf-8"):
        data = payload.encode("utf-8") if isinstance(payload, str) else payload
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.split("?")[0] != "/health":
            self._answer(404, json.dumps({"error": "no such route"}))
            return
        self._answer(200, json.dumps({"ok": True, "engine": "phonon", "sr": _tts().sr}))

    def do_POST(self):
        if self.path.split("?")[0] != "/voice_text":
            self._answer(404, json.dumps({"error": "no such route"}))
            return
        try:
            size = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(size) or b"{}")
        except Exception as e:
            self._answer(400, json.dumps({"error": "unreadable body: %s" % e}))
            return
        try:
            said = _say(body.get("text") or "")
        except Exception as e:
            self._answer(500, json.dumps({"error": "synthesis: %s" % e}))
            return
        print(said, flush=True)
        self._answer(200, said, "text/plain; charset=utf-8")


def main():
    host = str(config.get("voice", "tts_host", "127.0.0.1") or "127.0.0.1")
    port = int(str(config.get("voice", "tts_port", 8092) or 8092))
    srv = ThreadingHTTPServer((host, port), _Service)
    print("ma-tts listening on %s:%d" % (host, port), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
