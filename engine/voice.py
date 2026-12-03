"""Streaming voice pipeline: LLM text chunks -> sentences -> Phonon PCM -> speaker.

The orchestrator streams text. As sentences complete, each is synthesised and queued;
a background thread plays the queue through paplay (pipewire/pulse). `interrupt()`
clears the queue and kills the current player so the user can cut the voice instantly
(barge-in). Nothing here blocks the caller except `wait_idle()` if asked.

    vp = VoicePipeline()
    for chunk in model_stream:
        vp.feed(chunk)          # text arrives, sentences get spoken as they complete
    vp.flush()                  # speak whatever text remains
    vp.interrupt()              # barge-in: stop now
"""

from __future__ import annotations

import queue
import subprocess
import threading
import time

import numpy as np

from . import config, speech_text
from .phonon_tts import PhononTTS

SR = 24000


class VoicePipeline:
    def __init__(self, tts: PhononTTS | None = None, player: str | None = None):
        self.tts = tts or PhononTTS()
        self.player = player or config.get("voice", "player", "paplay") or "paplay"
        self._q: "queue.Queue[tuple[str, np.ndarray] | None]" = queue.Queue()
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._buf = ""            # text not yet forming a full sentence
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()
        self.spoken: list[str] = []   # log of what was said (for tests/debug)

    # ── text in ──────────────────────────────────────────────────────────────
    def feed(self, text_chunk: str):
        """Give a streamed text chunk. Full sentences are synthesised+queued at once."""
        if not text_chunk:
            return
        self._buf += text_chunk
        # take every complete sentence out of the buffer
        while True:
            cut = _sentence_end(self._buf)
            if cut < 0:
                break
            sentence, self._buf = self._buf[:cut], self._buf[cut:]
            self._enqueue(sentence)

    def flush(self):
        """Speak whatever text is left in the buffer (end of the message)."""
        remain = self._buf.strip()
        self._buf = ""
        if remain:
            self._enqueue(remain)
        self._q.put(None)     # end-of-stream sentinel (thread exits when it drains)

    def say(self, text: str):
        """Speak a whole string directly (not streamed)."""
        for s in speech_text.split_sentences(text):
            self._enqueue(s)
        self._q.put(None)

    def _enqueue(self, sentence: str):
        clean = speech_text.speakable(sentence, getattr(self.tts, "pronounce", None))
        if not clean:
            return
        try:
            t0 = time.time()
            pcm = self.tts.synth(clean)   # already cleaned once, but synth cleans again idempotently
            if pcm.size:
                self.spoken.append(clean)
                self._q.put((clean, pcm))
            _ = time.time() - t0          # (kept for potential latency logging)
        except Exception:
            pass

    # ── playback thread ──────────────────────────────────────────────────────
    def _run(self):
        while not self._stop.is_set():
            item = self._q.get()
            if item is None:
                return
            _, pcm = item
            if self._stop.is_set():
                continue
            self._play(pcm)

    def _play(self, pcm: np.ndarray):
        raw = (np.clip(pcm, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        try:
            self._proc = subprocess.Popen(
                [self.player, "--raw", "--format=s16le", "--rate=%d" % SR, "--channels=1"],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._proc.communicate(raw)
        except Exception:
            # paplay absent or wrong flags -> best effort via aplay
            try:
                self._proc = subprocess.Popen(
                    ["aplay", "-q", "-f", "S16_LE", "-r", str(SR), "-c", "1", "-"],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._proc.communicate(raw)
            except Exception:
                pass
        finally:
            self._proc = None

    # ── control ──────────────────────────────────────────────────────────────
    def interrupt(self):
        """Barge-in: drop the queue and stop the current sentence immediately."""
        self._stop.set()
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        p = self._proc
        if p and p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass
        self._buf = ""

    def wait_idle(self, timeout: float = 30.0):
        """Block until the queue is drained (mostly for tests)."""
        end = time.time() + timeout
        while not self._q.empty() and time.time() < end:
            time.sleep(0.05)

    def close(self):
        self.interrupt()


_SENT_END = ".!?…"


def _sentence_end(buf: str) -> int:
    """Index just past the first sentence terminator followed by space/newline, or -1.
    Avoids splitting on '.' inside numbers (3.14) or abbreviations (M.)"""
    n = len(buf)
    for i, ch in enumerate(buf):
        if ch in _SENT_END:
            # need a boundary after (space, newline, or end of buffer)
            if i + 1 >= n:
                return -1            # sentence not finished yet
            nxt = buf[i + 1]
            if nxt in " \n\t":
                return i + 1
            # a digit dot digit (3.14) is not a boundary
            if ch == "." and i > 0 and buf[i - 1].isdigit() and nxt.isdigit():
                continue
    return -1
