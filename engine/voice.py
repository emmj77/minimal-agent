"""Streaming voice pipeline: LLM text chunks -> sentences -> Phonon PCM -> speaker.

The orchestrator streams text. As sentences complete, each is synthesised and queued;
a background thread plays the queue through paplay (pipewire/pulse). `interrupt()`
clears the queue and kills the current player so the user can cut the voice instantly
(barge-in). The pipeline is reusable: many messages over its lifetime.

    vp = VoicePipeline(); vp.enabled = True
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


def _muted():
    """True when the mute flag file exists (panel/app toggle writes/removes it)."""
    import os
    p = config.abspath(config.get("voice", "mute_flag", "state/voice_muted"), "state/voice_muted")
    return os.path.exists(p)


class VoicePipeline:
    def __init__(self, tts: PhononTTS | None = None, player: str | None = None):
        self.tts = tts or PhononTTS()
        self.player = player or config.get("voice", "player", "paplay") or "paplay"
        self._q: "queue.Queue[tuple[int, str, np.ndarray]]" = queue.Queue()
        self._proc: subprocess.Popen | None = None
        self._gen = 0                    # bumped on interrupt -> stale items are skipped
        self._alive = True
        self._buf = ""                   # text not yet forming a full sentence
        self.spoken: list[str] = []      # log of what was said (tests/debug)
        self.enabled = False             # daemon flips this on only for user-initiated turns
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()

    # ── text in ──────────────────────────────────────────────────────────────
    def feed(self, text_chunk: str):
        """Give a streamed text chunk. Full sentences are synthesised+queued at once."""
        if not text_chunk:
            return
        self._buf += text_chunk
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

    def say(self, text: str):
        """Speak a whole string directly (not streamed). Everything addressed to the human is
        read; MUTE is the only off-switch (_enqueue/_play check it). The old `enabled` gate
        silently dropped messages from autonomous turns that the user must still hear."""
        for s in speech_text.split_sentences(text):
            self._enqueue(s)

    def _enqueue(self, sentence: str):
        if _muted():
            return
        clean = speech_text.speakable(sentence, getattr(self.tts, "pronounce", None))
        if not clean:
            return
        try:
            gen = self._gen
            pcm = self.tts.synth(clean)
            if pcm.size:
                self.spoken.append(clean)
                self._q.put((gen, clean, pcm))
        except Exception:
            pass

    # ── playback thread (lives for the whole pipeline, reusable) ─────────────
    def _run(self):
        while self._alive:
            try:
                gen, _, pcm = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            if gen != self._gen:            # interrupted after this item was queued
                continue
            self._play(pcm, gen)

    def _play(self, pcm: np.ndarray, gen: int):
        if _muted():
            return
        raw = (np.clip(pcm, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        for argv in ([self.player, "--raw", "--format=s16le", "--rate=%d" % SR, "--channels=1"],
                     ["aplay", "-q", "-f", "S16_LE", "-r", str(SR), "-c", "1", "-"]):
            if gen != self._gen:
                return
            try:
                self._proc = subprocess.Popen(argv, stdin=subprocess.PIPE,
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._proc.communicate(raw)
                self._proc = None
                return
            except FileNotFoundError:
                self._proc = None
                continue
            except Exception:
                self._proc = None
                return

    # ── control ──────────────────────────────────────────────────────────────
    def interrupt(self):
        """Barge-in: drop the queue and stop the current sentence immediately."""
        self._gen += 1
        self._buf = ""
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

    def wait_idle(self, timeout: float = 30.0):
        """Block until the queue is drained and no sentence is playing (tests)."""
        end = time.time() + timeout
        while time.time() < end:
            playing = self._proc is not None and self._proc.poll() is None
            if self._q.empty() and not playing:
                return
            time.sleep(0.05)

    def busy(self) -> bool:
        """True while something is queued or currently playing (app shows Stop)."""
        playing = self._proc is not None and self._proc.poll() is None
        return (not self._q.empty()) or playing

    def close(self):
        self.interrupt()
        self._alive = False


_SENT_END = ".!?…"


def _sentence_end(buf: str) -> int:
    """Index just past the first sentence terminator followed by space/newline, or -1.
    Avoids splitting on '.' inside numbers (3.14)."""
    n = len(buf)
    for i, ch in enumerate(buf):
        if ch in _SENT_END:
            if i + 1 >= n:
                return -1
            nxt = buf[i + 1]
            if nxt in " \n\t":
                return i + 1
            if ch == "." and i > 0 and buf[i - 1].isdigit() and nxt.isdigit():
                continue
    return -1
