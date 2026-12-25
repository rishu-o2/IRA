"""IRA's voice: Microsoft Edge neural speech, one sentence at a time.

Based on the "Mouth" in OpenUltron (Apache 2.0, https://github.com/codeWithNitish01/OpenUltron):
the next sentence is synthesized while the current one plays, so long replies start at once and
have no gaps; ``stop()`` cuts IRA off mid-word. Edge voices need internet; without it, or with
``IRA_PRIVATE_VOICE=1``, IRA speaks with the offline Windows voice instead.

Settings: ``IRA_VOICE`` (default ``en-IN-NeerjaExpressiveNeural``, the owner's pick of five), ``IRA_HINDI_VOICE`` (used for text in
Devanagari, default ``hi-IN-SwaraNeural``), ``IRA_VOICE_RATE`` (default ``+0%``) and
``IRA_VOICE_PITCH`` (default ``+0Hz``).
"""
from __future__ import annotations

import asyncio
import collections
import io
import logging
import os
import queue
import re
import threading
import time
from typing import Any, Callable

import numpy as np

logger = logging.getLogger(__name__)

SAMPLE_RATE = 24000
_DEVANAGARI = re.compile("[ऀ-ॿ]")
# A sentence ends at . ! ? … or the Hindi danda, followed by whitespace.
_SENTENCE = re.compile(r"(.+?[.!?…।]+)(?:\s+|$)", re.S)
_WORD = re.compile(r"[a-z0-9ऀ-ॿ']+", re.I)


def split_sentences(text: str) -> list[str]:
    """Split a reply into sentences to speak one by one; text without an ending is kept."""
    text = " ".join(text.split())
    sentences, end = [], 0
    for match in _SENTENCE.finditer(text):
        sentences.append(match.group(1).strip())
        end = match.end()
    if text[end:].strip():
        sentences.append(text[end:].strip())
    merged: list[str] = []
    for sentence in sentences:
        # One-word pieces ("p.m. | now...") come from abbreviations; keep them with the one before.
        if merged and len(sentence.split()) == 1:
            merged[-1] = f"{merged[-1]} {sentence}"
        else:
            merged.append(sentence)
    return [s for s in merged if _WORD.search(s)]


QUICK_START = 120  # replies longer than this start with their first sentence alone


def chunk_reply(text: str, limit: int = 320) -> list[str]:
    """Group sentences into pieces of up to ``limit`` characters, so a short reply is spoken in one
    go (one natural intonation instead of resetting at every full stop) and a long one still starts
    quickly. A single sentence longer than ``limit`` stays whole.

    A reply longer than ``QUICK_START`` characters begins with its first sentence alone: the voice
    service needs about 1.5 s for one sentence but 5 s or more for a paragraph, and the rest is
    made while the first sentence plays.
    """
    sentences = split_sentences(text)
    chunks: list[str] = []
    head = len(text) > QUICK_START and len(sentences) > 1
    for i, sentence in enumerate(sentences):
        if chunks and not (head and i == 1) and len(chunks[-1]) + 1 + len(sentence) <= limit:
            chunks[-1] = f"{chunks[-1]} {sentence}"
        else:
            chunks.append(sentence)
    return chunks


def _words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if len(w) > 2]


def is_echo(heard: str, said: list[str]) -> bool:
    """True when most of what the mic heard is words IRA itself just spoke."""
    words, spoken = _words(heard), set(_words(" ".join(said)))
    return len(words) >= 2 and sum(w in spoken for w in words) >= 0.7 * len(words)


# Scripts that name their language by themselves; the brain names the voice for the rest (French, Marathi).
_SCRIPTS = [("஀", "௿", "ta-IN-PallaviNeural"), ("ఀ", "౿", "te-IN-ShrutiNeural"),
            ("ঀ", "৿", "bn-IN-TanishaaNeural"), ("઀", "૿", "gu-IN-DhwaniNeural"),
            ("ಀ", "೿", "kn-IN-SapnaNeural"), ("ഀ", "ൿ", "ml-IN-SobhanaNeural"),
            ("぀", "ヿ", "ja-JP-NanamiNeural"), ("가", "힯", "ko-KR-SunHiNeural"),
            ("Ѐ", "ӿ", "ru-RU-SvetlanaNeural")]
_told: tuple[str, str] = ("", "")   # the translation being spoken and its voice


def speak_as(text: str, voice: str) -> None:
    """``text``, about to be said, is in another language: use ``voice`` for it."""
    global _told
    _told = (" ".join(text.split()), voice)


def voice_for(text: str) -> str:
    wanted = " ".join(text.split())
    if _told[1] and wanted and wanted in _told[0]:
        return _told[1]
    for first, last, voice in _SCRIPTS:
        if sum(first <= c <= last for c in wanted) * 2 > sum(c.isalpha() for c in wanted):
            return voice
    return (os.getenv("IRA_HINDI_VOICE", "hi-IN-SwaraNeural") if _DEVANAGARI.search(text)
            else os.getenv("IRA_VOICE", "en-IN-NeerjaExpressiveNeural"))


def edge_synth(text: str) -> tuple[np.ndarray, int]:
    """Text -> (mono float32 audio, sample rate) from an Edge neural voice. Needs internet."""
    import edge_tts
    from faster_whisper.audio import decode_audio

    voice = voice_for(text)

    async def grab() -> bytes:
        data = bytearray()
        communicate = edge_tts.Communicate(text, voice, rate=os.getenv("IRA_VOICE_RATE", "+0%"),
                                           pitch=os.getenv("IRA_VOICE_PITCH", "+0Hz"))
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                data.extend(chunk["data"])
        return bytes(data)

    mp3 = asyncio.run(asyncio.wait_for(grab(), timeout=15))
    if not mp3:
        raise RuntimeError("Edge returned no audio")
    return decode_audio(io.BytesIO(mp3), sampling_rate=SAMPLE_RATE), SAMPLE_RATE


class VoiceStream:
    """An Edge voice that can be played while it is still being made: the first sound comes a second or more
    before the last. Iterating gives pieces of audio in order; it raises when nothing came at all."""

    rate = SAMPLE_RATE
    FIRST, MORE, TAIL = 4000, 9000, 2400     # bytes before the first and the next pieces; samples kept back while the end is cut off

    def __init__(self, text: str) -> None:
        self.text = text
        self._pieces: queue.Queue[np.ndarray | Exception | None] = queue.Queue()
        threading.Thread(target=self._fetch, daemon=True, name="ira-voice-stream").start()

    def _fetch(self) -> None:
        try:
            asyncio.run(asyncio.wait_for(self._grab(), timeout=25))
            self._pieces.put(None)
        except Exception as exc:
            self._pieces.put(exc)

    async def _grab(self) -> None:
        import edge_tts
        data, given, at = bytearray(), 0, self.FIRST
        async for chunk in edge_tts.Communicate(self.text, voice_for(self.text), rate=os.getenv("IRA_VOICE_RATE", "+0%"),
                                                pitch=os.getenv("IRA_VOICE_PITCH", "+0Hz")).stream():
            if chunk["type"] != "audio":
                continue
            data.extend(chunk["data"])
            if len(data) >= at:
                given, at = self._give(bytes(data), given, self.TAIL), len(data) + self.MORE
        if not data:
            raise RuntimeError("Edge returned no audio")
        self._give(bytes(data), given, 0)

    def _give(self, mp3: bytes, given: int, keep_back: int) -> int:
        from faster_whisper.audio import decode_audio
        audio = decode_audio(io.BytesIO(mp3), sampling_rate=SAMPLE_RATE)
        upto = max(given, len(audio) - keep_back)
        if upto > given:
            self._pieces.put(audio[given:upto])
        return upto

    def __iter__(self):
        started = False
        while True:
            piece = self._pieces.get(timeout=30)
            if piece is None:
                return
            if isinstance(piece, Exception):
                if started:
                    logger.warning("The online voice stopped in the middle (%s)", type(piece).__name__)
                    return
                raise piece
            started = True
            yield piece


class SoundDevicePlayer:
    """Plays audio on the default speakers; ``stop`` interrupts playback at once.

    ``level()`` is how loud the voice is right now (0-1), for the window's waveform.
    """

    def __init__(self) -> None:
        self._playing: tuple[np.ndarray, int, float] | None = None
        self._stopped = False

    def play(self, audio: np.ndarray, rate: int) -> None:
        import sounddevice as sd
        self._playing = (audio, rate, time.monotonic())
        try:
            sd.play(audio, rate)
            sd.wait()
        finally:
            self._playing = None

    def play_stream(self, pieces: Any, rate: int) -> None:
        """Play pieces of audio as they come; ``stop`` ends it at once."""
        import sounddevice as sd
        self._stopped = False
        out = None
        try:
            for piece in pieces:
                if out is None:
                    out = sd.OutputStream(samplerate=rate, channels=1, dtype="float32")
                    out.start()
                for i in range(0, len(piece), 2400):
                    if self._stopped:
                        out.abort()
                        return
                    block = piece[i:i + 2400]
                    self._playing = (block, rate, time.monotonic())
                    out.write(np.ascontiguousarray(block, dtype=np.float32).reshape(-1, 1))
            if out is not None:
                out.stop()          # waits for what is still in the buffer
        finally:
            self._playing = None
            if out is not None:
                out.close()

    def level(self) -> float:
        playing = self._playing
        if playing is None:
            return 0.0
        audio, rate, started = playing
        at = int((time.monotonic() - started) * rate)
        window = audio[max(0, at - rate // 40): at + rate // 40]  # 50 ms around now
        if window.size == 0:
            return 0.0
        return float(min(1.0, np.sqrt(np.mean(np.square(window, dtype=np.float32))) * 5))

    def stop(self) -> None:
        self._playing = None
        self._stopped = True
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass


class OfflineVoice:
    """The Windows SAPI voice (no internet), preferring a female voice as IRA always has."""

    _FEMALE = ("zira", "hazel", "heera", "susan", "female", "woman")

    def __init__(self) -> None:
        self._voice = None

    def speak(self, text: str, cancelled: Callable[[], bool]) -> None:
        import comtypes.client
        if self._voice is None:
            self._voice = comtypes.client.CreateObject("SAPI.SpVoice")
            voices = self._voice.GetVoices()
            for i in range(voices.Count):
                if any(name in voices.Item(i).GetDescription().lower() for name in self._FEMALE):
                    self._voice.Voice = voices.Item(i)
                    break
        self._voice.Speak(text, 1)  # SVSFlagsAsync
        while not cancelled() and not self._voice.WaitUntilDone(100):
            pass

    def stop(self) -> None:
        if self._voice is not None:
            try:
                self._voice.Speak("", 3)  # SVSFlagsAsync | SVSFPurgeBeforeSpeak
            except Exception:
                pass


class Mouth:
    """Speaks sentences in order on its own threads."""

    def __init__(self, synth: Callable[[str], tuple[np.ndarray, int]] | None = None,
                 player: SoundDevicePlayer | None = None, offline: OfflineVoice | None = None,
                 private: bool | None = None, chunk_limit: int = 320) -> None:
        self.synth = synth or edge_synth
        self.player = player or SoundDevicePlayer()
        self.streaming = synth is None and hasattr(self.player, "play_stream")      # speak while the voice is being made
        self._kept: dict[str, tuple[np.ndarray, int]] = {}     # short lines made beforehand
        self.offline = offline or OfflineVoice()
        self.private = os.getenv("IRA_PRIVATE_VOICE", "0") == "1" if private is None else private
        self.chunk_limit = chunk_limit
        self.gen = 0
        self.busy = False
        self.last_spoke = 0.0
        self.said: collections.deque[tuple[float, str]] = collections.deque(maxlen=8)
        self._todo: queue.Queue[tuple[int, str]] = queue.Queue()
        self._ready: queue.Queue[tuple[int, str, tuple[np.ndarray, int] | None]] = queue.Queue()
        self._pending = 0
        self._lock = threading.Lock()
        threading.Thread(target=self._synth_loop, daemon=True, name="ira-voice-synth").start()
        threading.Thread(target=self._play_loop, daemon=True, name="ira-voice-play").start()

    def say(self, text: str, private: bool = False) -> None:
        """Queue a reply; it is spoken sentence by sentence. ``private``: with the offline voice, so the
        words (what is on the owner's screen) don't go to the online voice service."""
        for sentence in chunk_reply(text, self.chunk_limit):
            with self._lock:
                self._pending += 1
            self._todo.put((self.gen, sentence, private))

    def keep_ready(self, *lines: str) -> None:
        """Make short lines now, so they can be said without waiting ("One moment.")."""
        def make() -> None:
            for line in lines:
                try:
                    self._kept[line] = self.synth(line)
                except Exception:
                    logger.debug("Could not prepare %r", line)
        if not self.private:
            threading.Thread(target=make, daemon=True, name="ira-voice-ready").start()

    def is_ready(self, line: str) -> bool:
        return line in self._kept

    def stop(self) -> None:
        """Stop speaking now and drop everything queued."""
        self.gen += 1
        self.player.stop()
        self.offline.stop()

    @property
    def speaking(self) -> bool:
        with self._lock:
            return self.busy or self._pending > 0

    def wait(self, timeout: float = 120.0) -> bool:
        """Block until everything queued has been spoken (or dropped). False on timeout."""
        deadline = time.monotonic() + timeout
        while self.speaking:
            if time.monotonic() > deadline:
                return False
            time.sleep(0.05)
        return True

    def level(self) -> float:
        """How loud IRA is speaking right now, 0-1 (0 when silent or using the offline voice)."""
        level = getattr(self.player, "level", None)
        return level() if callable(level) else (0.5 if self.busy else 0.0)

    def echo(self, heard: str) -> bool:
        """True when the mic only caught IRA's own recent words (laptop mics have no echo cancelling)."""
        now = time.time()
        return is_echo(heard, [text for at, text in self.said if now - at < 20])

    def _done(self) -> None:
        with self._lock:
            self._pending = max(0, self._pending - 1)

    def _synth_loop(self) -> None:
        while True:
            gen, text, private = self._todo.get()
            if gen != self.gen:
                self._done()
                continue
            audio = None
            if not self.private and not private:
                try:
                    audio = self._kept.get(text) or (VoiceStream(text) if self.streaming else self.synth(text))
                except Exception as exc:
                    logger.warning("Online voice failed (%s); using the offline voice", type(exc).__name__)
            self._ready.put((gen, text, audio))

    def _while_wanted(self, stream: Any, gen: int) -> Any:
        for piece in stream:
            if gen != self.gen:
                return
            yield piece

    def _play_loop(self) -> None:
        try:
            import comtypes
            comtypes.CoInitialize()  # the offline voice is a COM object used from this thread
        except Exception:
            pass
        while True:
            gen, text, audio = self._ready.get()
            if gen != self.gen:
                self._done()
                continue
            with self._lock:
                self.busy = True
                self._pending = max(0, self._pending - 1)
            self.said.append((time.time(), text))
            try:
                if isinstance(audio, VoiceStream):
                    try:
                        self.player.play_stream(self._while_wanted(audio, gen), audio.rate)
                    except Exception as exc:
                        logger.warning("Online voice failed (%s); using the offline voice", type(exc).__name__)
                        self.offline.speak(text, lambda: gen != self.gen)
                elif audio is not None:
                    self.player.play(*audio)
                else:
                    self.offline.speak(text, lambda: gen != self.gen)
            except Exception:
                logger.warning("Speaking failed", exc_info=True)
            finally:
                with self._lock:
                    self.busy = False
                self.last_spoke = time.time()
