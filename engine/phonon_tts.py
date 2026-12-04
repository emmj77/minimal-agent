"""Phonon 40M FR text-to-speech wrapper for the Ma Agent voice pipeline.

Wraps the ONNX export (gradium phonon-40m-fr, via bsdbapt ONNX export) behind one
object: load once, then synth() any sentence. Text is first cleaned by
speech_text.speakable (markdown stripped, pronunciation table applied), then spoken,
then optionally sped up with ffmpeg atempo (pitch preserved, no temp files).

    tts = PhononTTS()
    pcm, sr = tts.synth_wav("Bonjour **Moussa**.")
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

from . import config, speech_text


@contextlib.contextmanager
def _quiet_stderr():
    """Silence the onnxruntime schema-registration spam emitted at model load."""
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


class PhononTTS:
    def __init__(self, onnx_dir: str | None = None, subdir: str | None = None,
                 threads: int | None = None, chunk: int = 4):
        base = Path(onnx_dir or config.get("voice", "phonon_dir", "/tmp/phonon_onnx")).expanduser()
        self.subdir = subdir or config.get("voice", "phonon_model", "onnx")
        self.speed = float(config.get("voice", "speed", 1.25) or 1.25)
        self.pronounce = config.get("voice", "pronounce", None)
        # run_onnx.py + tools/ live in the model dir
        sys.path.insert(0, str(base))
        with _quiet_stderr():
            from run_onnx import Phonon, SR  # noqa: E402
            self._SR = SR
            self._p = Phonon(base / self.subdir, threads=int(threads or config.get("voice", "threads", 8) or 8),
                             chunk=chunk)

    @property
    def sr(self) -> int:
        return self._SR

    def synth(self, text: str, speed: float | None = None) -> np.ndarray:
        """Text -> float PCM @ 24 kHz, cleaned + pronounced + sped up."""
        clean = speech_text.speakable(text, self.pronounce)
        if not clean:
            return np.zeros(0, dtype=np.float32)
        pcm = self._p.synth(clean).astype(np.float32)
        spd = self.speed if speed is None else float(speed)
        if spd and abs(spd - 1.0) > 0.01:
            pcm = self._atempo(pcm, spd)
        return pcm

    def synth_wav(self, text: str, speed: float | None = None) -> tuple[np.ndarray, int]:
        return self.synth(text, speed), self._SR

    def _atempo(self, pcm: np.ndarray, speed: float) -> np.ndarray:
        """Speed up/down preserving pitch, through ffmpeg over pipes (no temp files)."""
        speed = max(0.5, min(2.0, speed))  # atempo single-filter range
        raw = (np.clip(pcm, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error",
               "-f", "s16le", "-ar", str(self._SR), "-ac", "1", "-i", "-",
               "-filter:a", f"atempo={speed:.3f}",
               "-f", "s16le", "-ar", str(self._SR), "-ac", "1", "-"]
        try:
            out = subprocess.run(cmd, input=raw, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, check=True).stdout
        except Exception:
            return pcm  # ffmpeg absent/broken -> keep original speed
        return np.frombuffer(out, dtype="<i2").astype(np.float32) / 32767.0
