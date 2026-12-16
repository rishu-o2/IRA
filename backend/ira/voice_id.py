"""Voice ID: IRA answers only its owner's voice.

Ported from OpenUltron's voice_id (Apache 2.0, https://github.com/codeWithNitish01/OpenUltron).
The owner reads three short sentences once; IRA keeps a voiceprint (the average speaker
embedding) in ``%APPDATA%\\IRA\\voiceid``. After that every wake word, command and spoken "yes"
is compared with it, and other voices (the TV, a video, a guest, IRA's own speakers) are ignored.

Model: WeSpeaker ResNet34-LM trained on VoxCeleb (CC BY 4.0,
https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM), run locally with onnxruntime.
It is downloaded once (26 MB, checked against a fixed SHA-256) the first time the voice is learned.
Nothing about the voice leaves the laptop.

Differences from OpenUltron: once a voiceprint exists, a missing or broken model refuses every
voice instead of letting everyone through, and a command too short to judge is refused (except
"stop"). Before the voice is learned everyone is heard, as before.

Settings: ``IRA_VOICE_ID_THRESHOLD`` (default 0.3; the owner usually scores 0.35-0.55, other
voices about 0.1) and ``IRA_VOICEID_DIR``.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Callable

import numpy as np

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
MIN_SECONDS = 0.8  # shorter clips can't be judged
URL = "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/voxceleb_resnet34_LM.onnx"
SHA256 = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"
# Read-aloud sentences for learning a voice. They are shown on screen, not spoken by IRA,
# so the mic can't learn IRA's own voice by mistake.
LINES = [
    "IRA, what's the weather like today?",
    "IRA, open my email and read the latest message.",
    "IRA, set a timer for ten minutes and remind me to stretch.",
]


def default_dir() -> Path:
    configured = os.getenv("IRA_VOICEID_DIR")
    if configured:
        return Path(configured)
    base = os.getenv("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "IRA" / "voiceid"


@lru_cache(maxsize=1)
def _mel_bank() -> np.ndarray:
    """Kaldi's 80 triangular mel filters over 256 FFT bins (20 Hz to 8 kHz)."""
    def mel(f):
        return 1127.0 * np.log(1.0 + np.asarray(f) / 700.0)
    edges = np.linspace(mel(20.0), mel(SAMPLE_RATE / 2), 82)
    bins = mel(np.arange(256) * SAMPLE_RATE / 512)
    lo, mid, hi = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    up = (bins - lo) / (mid - lo)
    down = (hi - bins) / (hi - mid)
    return np.maximum(0.0, np.minimum(up, down))  # (80, 256)


def fbank(audio: np.ndarray) -> np.ndarray:
    """(frames, 80) log-mel features, mean-normalised, like Kaldi/WeSpeaker. Audio: 16 kHz float."""
    x = audio.astype(np.float64) * 32768.0
    n = 1 + (len(x) - 400) // 160
    frames = x[np.arange(400)[None, :] + 160 * np.arange(n)[:, None]]
    frames -= frames.mean(axis=1, keepdims=True)
    frames[:, 1:] -= 0.97 * frames[:, :-1].copy()
    frames[:, 0] *= 0.03
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85
    power = np.abs(np.fft.rfft(frames * window, 512)) ** 2
    feats = np.log(np.maximum(power[:, :256] @ _mel_bank().T, 1.19e-7))
    return (feats - feats.mean(axis=0)).astype(np.float32)


class OnnxEmbedder:
    """The WeSpeaker model: a clip of speech -> a unit-length 256-number voiceprint."""

    def __init__(self, model_path: Path) -> None:
        self.model_path = model_path
        self._session = None
        self._lock = threading.Lock()

    def ensure_model(self) -> None:
        """Download the model once (fixed URL, hash-checked). Raises if it can't."""
        if self.model_path.exists():
            return
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.model_path.with_suffix(".part")
        with urllib.request.urlopen(URL, timeout=120) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != SHA256:
            raise RuntimeError("The downloaded voice model did not match its checksum")
        tmp.write_bytes(data)
        tmp.replace(self.model_path)

    @property
    def available(self) -> bool:
        return self.model_path.exists()

    def __call__(self, audio: np.ndarray) -> np.ndarray:
        with self._lock:
            if self._session is None:
                import onnxruntime as ort
                self._session = ort.InferenceSession(str(self.model_path), providers=["CPUExecutionProvider"])
            out = self._session.run(None, {"feats": fbank(audio)[None]})[0][0]
        return out / np.linalg.norm(out)


class VoiceID:
    def __init__(self, directory: Path | None = None, embed: Callable[[np.ndarray], np.ndarray] | None = None,
                 threshold: float | None = None) -> None:
        self.dir = directory or default_dir()
        self.print_path = self.dir / "owner.npy"
        self.embedder = embed or OnnxEmbedder(self.dir / "voxceleb_resnet34_LM.onnx")
        self.threshold = float(os.getenv("IRA_VOICE_ID_THRESHOLD", "0.3")) if threshold is None else threshold
        self._owner: np.ndarray | None = None
        self._loaded = False
        self.last_score: float | None = None

    # -- the voiceprint ----------------------------------------------------------------------

    def _owner_print(self) -> np.ndarray | None:
        if not self._loaded:
            self._owner = np.load(self.print_path) if self.print_path.exists() else None
            self._loaded = True
        return self._owner

    @property
    def enrolled(self) -> bool:
        return self._owner_print() is not None

    def prepare(self) -> None:
        """Make sure the model is here (downloads it the first time)."""
        ensure = getattr(self.embedder, "ensure_model", None)
        if ensure is not None:
            ensure()

    def enroll(self, clips: list[np.ndarray]) -> None:
        """Save the owner's voiceprint: the average of a few clips of them talking."""
        if not clips:
            raise ValueError("No clips to learn from")
        mean = np.mean([self.embedder(clip) for clip in clips], axis=0)
        self.dir.mkdir(parents=True, exist_ok=True)
        np.save(self.print_path, mean / np.linalg.norm(mean))
        self._loaded = False

    def forget(self) -> bool:
        """Delete the voiceprint, so everyone is heard again. True if there was one."""
        had = self.print_path.exists()
        self.print_path.unlink(missing_ok=True)
        self._loaded = False
        return had

    # -- checking a voice --------------------------------------------------------------------

    def score(self, audio: np.ndarray) -> float:
        owner = self._owner_print()
        if owner is None:
            raise RuntimeError("No voiceprint")
        return float(self.embedder(audio) @ owner)

    def is_owner(self, audio: np.ndarray, allow_short: bool = False) -> bool:
        """True when this is the owner speaking, or when no voice has been learned yet.

        ``allow_short``: a clip too short to judge passes (for the wake word, whose whole
        command is checked again afterwards); otherwise it is refused.
        """
        if not self.enrolled:
            return True
        if len(audio) < MIN_SECONDS * SAMPLE_RATE:
            return allow_short
        try:
            score = self.score(audio)
        except Exception as exc:  # a voiceprint exists, so a broken check must not let others in
            logger.warning("Voice ID failed (%s); ignoring this voice", type(exc).__name__)
            return False
        self.last_score = score
        logger.info("Voice ID score %.2f (threshold %.2f)", score, self.threshold)
        return score >= self.threshold
