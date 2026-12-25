"""A second listener for IRA's name, made for Indian English: Vosk, the one the phone uses.

The small Whisper model that checks for "IRA" (ears.py) knows only English and writes the name, said in
an Indian voice, as "Here", "Eat up" or "It's a". On 56 calls in Indian voices it caught 22; together with
this one 47. Ordinary talk set off either of them 7 times out of 82 (5 with Whisper alone), and the brain
then says that nobody called IRA. Runs on this laptop; nothing is sent anywhere.

Model: vosk-model-small-en-in-0.4 (Apache 2.0, https://alphacephei.com/vosk/models), downloaded once
(36 MB, checked against a fixed SHA-256) into ``%APPDATA%\\IRA\\wake``. Without the vosk package or the
model IRA listens as before. ``IRA_WAKE_NAME=0`` turns it off; ``IRA_WAKE_NAME_DIR`` is another folder.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

NAME = "vosk-model-small-en-in-0.4"
URL = f"https://alphacephei.com/vosk/models/{NAME}.zip"
SHA256 = "20663dcac4d5cb783a579c54d98339344a688e4ec6e1b4a4b059fd1235454cc7"
SAMPLE_RATE = 16000
# Only the name and its greetings; "[unk]" soaks up every other word.
GRAMMAR = '["ira", "hey ira", "okay ira", "hi ira", "[unk]"]'
GREETINGS = {"hey", "hi", "okay", "ok", "hello"}
SURE = 0.9            # how certain the name has to be
LATEST = 0.9          # seconds: later than this it isn't the start of the sentence
# What the full model writes for the name itself. Any other word it is sure of at that moment wins ("error").
LIKE_IRA = set("ira iraq iran hera hira kyra sera either era eera aira ayra irate iris array ra are i a the her air eye".split())


def is_name(name: list[dict[str, Any]], full: list[dict[str, Any]]) -> bool:
    """Whether the sentence begins with IRA's name, from the words of the name-only and the full recognizer."""
    first = next((w for w in name if w["word"] not in GREETINGS), None)
    if first is None or first["word"] != "ira" or first["conf"] < SURE or first["start"] > LATEST:
        return False
    half = (first["end"] - first["start"]) / 2
    return not any(w["conf"] >= 0.95 and w["word"] not in LIKE_IRA and w["word"] not in GREETINGS
                   and min(w["end"], first["end"]) - max(w["start"], first["start"]) > half for w in full)


def default_dir() -> Path:
    configured = os.getenv("IRA_WAKE_NAME_DIR")
    return Path(configured) if configured else Path(os.getenv("APPDATA") or Path.home() / ".config") / "IRA" / "wake"


def ensure_model(folder: Path) -> Path:
    """The model's folder; downloads and unpacks it the first time."""
    model = folder / NAME
    if (model / "am").is_dir():
        return model
    folder.mkdir(parents=True, exist_ok=True)
    archive, unpacked = folder / f"{NAME}.zip.part", folder / f"{NAME}.part"
    try:
        logger.info("Downloading the wake-name model (36 MB)")
        with urllib.request.urlopen(URL, timeout=60) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
            raise OSError("the downloaded model is not the expected file")
        shutil.rmtree(unpacked, ignore_errors=True)
        with zipfile.ZipFile(archive) as z:
            z.extractall(unpacked)
        (unpacked / NAME).rename(model)      # only a complete model gets its real name
    finally:
        archive.unlink(missing_ok=True)
        shutil.rmtree(unpacked, ignore_errors=True)
    return model


class NameSpotter:
    """``hears(audio)`` is False until the model is ready, so listening never waits for it."""

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or default_dir()
        self._vosk: Any = None
        self._model: Any = None

    def start(self) -> None:
        if os.getenv("IRA_WAKE_NAME", "1").strip() != "0":
            threading.Thread(target=self.load, daemon=True, name="ira-wake-name").start()

    def load(self) -> bool:
        try:
            import vosk
        except ImportError:
            logger.info("The vosk package isn't installed: listening for the name with Whisper only")
            return False
        try:
            vosk.SetLogLevel(-1)
            self._model, self._vosk = vosk.Model(str(ensure_model(self.folder))), vosk
        except Exception as exc:
            logger.warning("The wake-name model isn't available (%s): listening with Whisper only", exc)
            return False
        logger.info("Listening for the name with both recognizers")
        return True

    def _words(self, pcm: bytes, *grammar: str) -> list[dict[str, Any]]:
        recognizer = self._vosk.KaldiRecognizer(self._model, SAMPLE_RATE, *grammar)
        recognizer.SetWords(True)
        recognizer.AcceptWaveform(pcm)
        return json.loads(recognizer.FinalResult()).get("result", [])

    def hears(self, audio: np.ndarray) -> bool:
        if self._vosk is None:
            return False
        pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes()
        name = self._words(pcm, GRAMMAR)
        return is_name(name, []) and is_name(name, self._words(pcm))      # the full one only when it matters
