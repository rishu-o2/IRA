"""Always-on listening: say "IRA" and speak, no button needed.

Ported from the "Ears" in OpenUltron (Apache 2.0, https://github.com/codeWithNitish01/OpenUltron).
There is no ready-made offline detector for the word "IRA", so:

1. a loudness gate that follows the room's noise level finds each burst of sound;
2. the tiny Whisper model transcribes that short burst (about 0.3 s on the CPU) and a pattern
   checks whether it starts with "IRA" (or a common mishearing of it);
3. on a match, recording continues until the owner pauses, and the larger Whisper model
   transcribes the whole utterance, so "IRA, open Chrome" works in one breath.

For ``follow_up_s`` seconds after IRA answers, the owner can keep talking without the wake word.
"Stop" (or "bas", "ruko", "chup"...) on its own cuts IRA off. Saying "IRA" while it speaks
interrupts it. The mic hears the speakers, so while IRA talks only a much louder voice counts,
and anything that is mostly IRA's own recent words is ignored.

Settings: ``IRA_WAKE_MODEL`` (default ``tiny.en``), ``IRA_STT_MODEL`` (default ``base.en``;
``small.en`` is more accurate and about 4x slower), ``IRA_MIC`` (part of the microphone's name),
``IRA_WAKE_WORDS`` (extra spellings, separated by ``|``), ``IRA_FOLLOW_UP_SECONDS`` (default 8)
and ``IRA_PAUSE_SECONDS`` (silence that ends a command, default 1.1).
"""
from __future__ import annotations

import collections
import logging
import os
import queue
import re
import threading
import time
from typing import Any, Callable, Protocol

import numpy as np

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
CHUNK = 1280  # 80 ms

# Speech-to-text spellings of "IRA". Add more with IRA_WAKE_WORDS if it misses you
# (the log shows every "Wake check" with what Whisper heard).
# Measured on six Edge voices (Indian, US, UK): the tiny model also writes "IRA" as EDA, Ida or ADA.
# "ada" is left out because it woke IRA on "Ada Lovelace was..."; add it with IRA_WAKE_WORDS=ada.
_IRA_SPELLINGS = ["ira", "iraa", "irah", "eira", "eyra", "ayra", "aira", "aera", "eera", "i ra", "i\\.r\\.a", "hira",
                  "eda", "ida", "iia", "i\\.i\\.a"]
# Tells the tiny model the word exists; this caught more wake words than hotwords="IRA" (23 vs 15 of 30).
WAKE_HINT = "IRA is my assistant. IRA, open Chrome. Hey IRA."
_GREETING = r"(?:hey|hi|hello|he|ok|okay|oye|o|hai)"
_HALLUCINATION = re.compile(r"^\W*(thank you|thanks for watching|thanks|you|bye|okay|ok)?\W*$", re.I)
_STOP = re.compile(r"^\W*(stop|wait|enough|quiet|shut up|cancel|ruko|ruk jao|bas|chup|that's all|never ?mind)\b\W*$", re.I)
# Hindi in its own script has its own separators: Devanagari vowel signs are not "word characters".
_SEP = r"[\s,.!?।]"
_STOP_HI = re.compile(rf"^{_SEP}*(रुको|रुक जाओ|बस|बस करो|चुप|चुप रहो|रहने दो){_SEP}*$")
_YES_HI = re.compile(rf"^{_SEP}*(हाँ|हां|हा|जी|जी हाँ|जी हां|हाँ जी|हां जी|ठीक है|ठीक|कर दो|भेज दो|भेजो|बिल्कुल|ज़रूर|जरूर)"
                     rf"({_SEP}+(हाँ|हां|जी|भेज दो|कर दो|इरा))*{_SEP}*$")
_YES = re.compile(
    r"^\W*(yes|yeah|yep|yup|sure|ok|okay|go ahead|do it|confirm|confirmed|haan|han|haa|ha|ji|haan ji|ji haan|"
    r"theek hai|kar do|yes please|please do)\W*(please|ira|sir|ji)?\W*$", re.I)
# Words Whisper should expect: app names, and place names it otherwise mishears ("Phagwara" came out
# as "for water either"). Add the owner's own with IRA_STT_HINTS.
STT_HINTS = ("IRA, Chrome, YouTube, Spotify, WhatsApp, Gmail, laptop, phone, volume, brightness, lock, "
             "weather, temperature, Phagwara, LPU, Punjab, Jalandhar, Ludhiana, Chandigarh."
             + ((" " + os.getenv("IRA_STT_HINTS", "").strip()) if os.getenv("IRA_STT_HINTS", "").strip() else ""))
_VIRTUAL_MIC = re.compile(r"virtual|oculus|vad|stereo mix|sound mapper|hands-free|cable|voicemeeter", re.I)


def _wake_pattern() -> str:
    extra = [w.strip() for w in os.getenv("IRA_WAKE_WORDS", "").split("|") if w.strip()]
    return "(?:" + "|".join(_IRA_SPELLINGS + [re.escape(w) for w in extra]) + ")"


def is_wake(heard: str) -> bool:
    """True when the burst starts with "IRA", optionally after a greeting ("hey IRA")."""
    return bool(re.match(r"^\W*(?:" + _GREETING + r"\W+)?" + _wake_pattern() + r"\b", heard, re.I))


def strip_wake(text: str) -> str:
    """Remove the wake word from the front of a command: "Hey IRA, open Chrome" -> "open Chrome"."""
    return re.sub(r"^\W*(?:" + _GREETING + r"\W+)?" + _wake_pattern() + r"\b\W*", "", text, flags=re.I).strip()


class Heard(str):
    """What was said, and whether IRA was called by name at the start (None: not known)."""

    named: bool | None = None


# After these the owner may answer without saying "IRA": a question, or "say yes or no".
_ASKS = re.compile(r"(?:\?|\byes or no|हाँ या नहीं(?: बोलिए| कहिए)?)[\s.!।\"')]*$", re.I)


# "Can I help with anything else?" is politeness, not a question that waits for an answer.
_POLITE = re.compile(r"\b(?:anything else|something else|help you|help with|assist)\b|कोई और|किसी और|और कुछ|कुछ और|मदद|\b(?:madad|kuch aur|aur kuch|kisi aur|koi aur)\b", re.I)


def expects_answer(said: str) -> bool:
    last = re.split(r"(?<=[.!?।])\s+", said.strip())[-1]
    return bool(_ASKS.search(said)) and not _POLITE.search(last)


def is_hallucination(text: str) -> bool:
    """Whisper's usual output for silence or noise."""
    return bool(_HALLUCINATION.match(text))


def is_stop(text: str) -> bool:
    return bool(_STOP.match(text) or _STOP_HI.match(text))


def is_yes(text: str | None) -> bool:
    return bool(text and (_YES.match(text) or _YES_HI.match(text)))


def to_wav(audio: np.ndarray) -> bytes:
    """Mono float audio at SAMPLE_RATE as a 16-bit WAV file."""
    import io
    import wave
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes((np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16).tobytes())
    return out.getvalue()


def rms(chunk: np.ndarray) -> float:
    return float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))


class Stream(Protocol):
    def read(self, frames: int) -> tuple[np.ndarray, bool]: ...


class Transcriber(Protocol):
    def transcribe(self, audio: np.ndarray, **kwargs: Any) -> tuple[Any, Any]: ...


def pick_mic(wanted: str = "") -> int | None:
    """The microphone to listen on: IRA_MIC by name, else the default, skipping virtual devices."""
    import sounddevice as sd
    index = os.getenv("SD_DEVICE_INDEX")
    if index and index.lstrip("-").isdigit():
        return int(index)
    hostapis = sd.query_hostapis()
    mme = next((i for i, h in enumerate(hostapis) if h["name"] == "MME"), None)
    mics = [(i, d["name"]) for i, d in enumerate(sd.query_devices())
            if d["max_input_channels"] > 0 and (mme is None or d["hostapi"] == mme)]
    if wanted:
        hit = next((i for i, name in mics if wanted.lower() in name.lower()), None)
        if hit is not None:
            return hit
    default = sd.default.device[0]
    if default is not None and default >= 0 and not _VIRTUAL_MIC.search(sd.query_devices(default)["name"]):
        return default
    return next((i for i, name in mics if not _VIRTUAL_MIC.search(name)), None)


def load_models() -> tuple[Transcriber, Transcriber]:
    from faster_whisper import WhisperModel
    wake = WhisperModel(os.getenv("IRA_WAKE_MODEL", "tiny.en"), device="cpu", compute_type="int8", cpu_threads=2)
    stt = WhisperModel(os.getenv("IRA_STT_MODEL", "base.en"), device="cpu", compute_type="int8")
    return wake, stt


EARLY_S = 0.5        # seconds of silence after which the recording is already sent to be written down


class Early:
    """The recording being written down while the owner's pause is still being waited out."""

    def __init__(self, hear: Callable[[bytes], str | None], wav: bytes) -> None:
        self._answer: queue.Queue[str | None] = queue.Queue()

        def ask() -> None:
            try:
                self._answer.put(hear(wav))
            except Exception:
                self._answer.put(None)
        threading.Thread(target=ask, daemon=True, name="ira-hear-early").start()

    def result(self, timeout: float = 20.0) -> str | None:
        try:
            return self._answer.get(timeout=timeout)
        except queue.Empty:
            return None


class Ears:
    """Listens on the mic on its own thread and hands each command to ``on_command``."""

    def __init__(self, mouth: Any, on_command: Callable[[str], None],
                 set_state: Callable[[str], None] = lambda state: None,
                 on_heard: Callable[[str], None] = lambda text: None,
                 models: tuple[Transcriber, Transcriber] | None = None,
                 open_stream: Callable[[], Any] | None = None, voice_id: Any = None,
                 hear_remote: Callable[[bytes], str | None] | None = None) -> None:
        self.mouth = mouth
        # Hindi: the Whisper models here know only English, so the brain writes down what was said
        # (WAV bytes -> text, or None when it can't). IRA_HINDI=0 keeps everything on this laptop.
        self.hear_remote = hear_remote if os.getenv("IRA_HINDI", "1").strip() != "0" else None
        self.on_command = on_command
        self.set_state = set_state
        self.on_heard = on_heard
        self.models = models
        self.spotter: Any = None   # a second listener for the name (wake_name.NameSpotter)
        self.open_stream = open_stream or self._open_mic
        self.follow_up_s = float(os.getenv("IRA_FOLLOW_UP_SECONDS", "8"))
        self.pause_s = float(os.getenv("IRA_PAUSE_SECONDS", "1.1"))
        self.listening = True     # False = the mic is muted from the UI
        self.conversing = False   # True = follow-up questions need no wake word
        self.talking = False       # True = "let's talk": the owner needs no "IRA" until they are done
        self.follow_up_heard = False  # the last command came without IRA's name: the brain judges whether it was meant for IRA
        self.interpreting = False  # True = translating a conversation: anybody may speak, and "stop" goes to the brain
        self.running = True
        self.manual_wake = threading.Event()  # push-to-talk: listen now, no wake word
        self.voice_id = voice_id  # VoiceID: only the owner's voice counts once it has been learned
        self.enrolling = False     # learning the voice: take any voice, and keep the audio
        self._answers: queue.Queue[tuple[str | None, np.ndarray | None]] | None = None
        self._clock = time.time
        self.level = 0.0  # how loud the mic is right now, 0-1, for the window's waveform

    # -- public -----------------------------------------------------------------------------

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.run, daemon=True, name="ira-ears")
        thread.start()
        return thread

    def wake(self) -> None:
        """Listen for a command now, as if the owner had said "IRA"."""
        self.manual_wake.set()

    def ask(self, question: str, timeout: float = 8.0) -> str | None:
        """Say ``question`` and return the owner's spoken answer (no wake word), or None."""
        return self.ask_clip(question, timeout)[0]

    def ask_clip(self, question: str, timeout: float = 8.0) -> tuple[str | None, np.ndarray | None]:
        """Like ``ask``, but also return the recorded audio of the answer."""
        answers: queue.Queue[tuple[str | None, np.ndarray | None]] = queue.Queue()
        self._answers = answers
        try:
            self.mouth.say(question)
            self.mouth.wait()
            try:
                return answers.get(timeout=timeout + 20)  # +20: time to finish a long answer
            except queue.Empty:
                return None, None
        finally:
            self._answers = None

    def _is_owner(self, audio: np.ndarray, allow_short: bool = False) -> bool:
        if self.voice_id is None or self.enrolling:
            return True
        if self.voice_id.is_owner(audio, allow_short=allow_short):
            return True
        logger.info("Ignored: not the owner's voice")
        return False

    # -- the listening loop ------------------------------------------------------------------

    def _open_mic(self):
        import sounddevice as sd
        device = pick_mic(os.getenv("IRA_MIC", ""))
        stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=CHUNK, device=device)
        logger.info("Listening on %s", sd.query_devices(device)["name"] if device is not None else "the default mic")
        return stream

    def run(self) -> None:
        if self.models is None:
            self.set_state("starting")
            self.models = load_models()
            from .wake_name import NameSpotter
            self.spotter = NameSpotter()
            self.spotter.start()
        wake, stt = self.models
        while self.running:
            try:
                with self.open_stream() as stream:
                    self._loop(stream, wake, stt)
            except Exception:
                if not self.running:
                    return
                logger.warning("Microphone error; retrying in 5 s", exc_info=True)
                self.set_state("error")
                time.sleep(5)
                try:  # a dead stream (sleep, unplugged mic) leaves PortAudio broken; start it fresh
                    import sounddevice as sd
                    sd._terminate()
                    sd._initialize()
                except Exception:
                    pass

    def _read(self, stream: Stream) -> np.ndarray:
        data = stream.read(CHUNK)[0]
        return data[:, 0] if data.ndim > 1 else data

    def _loop(self, stream: Stream, wake: Transcriber, stt: Transcriber) -> None:
        noise = 300.0
        # The 0.4 s before the trigger: the soft start of "I-ra" is under the loudness bar,
        # and Whisper hears nothing without it.
        pre: collections.deque[np.ndarray] = collections.deque(maxlen=5)
        while self.running:
            chunk = self._read(stream)
            now = self._clock()
            if self.manual_wake.is_set():
                self.manual_wake.clear()
                self.mouth.stop()
                self.set_state("hearing")
                self._hear(stream, stt, [chunk], noise, wake_word=True, voiced=False, called=True)
                pre.clear()
                continue
            if not self.listening:
                self.set_state("paused")
                continue
            level = rms(chunk)
            self.level = min(1.0, level / 4000)
            speaking = self.mouth.speaking
            follow = not speaking and (self._answers is not None
                                       or (self.conversing and now - self.mouth.last_spoke < (max(20.0, self.follow_up_s) if self.interpreting or self.talking else self.follow_up_s)))
            # While IRA talks (and for the room's echo just after) its own voice reaches the mic,
            # so only a much louder voice counts.
            echoing = speaking or now - self.mouth.last_spoke < 0.6
            loud = level > max(noise * (6 if echoing else 3), 500)
            if follow and loud:
                self.set_state("hearing")
                self._hear(stream, stt, [*pre, chunk], noise, wake_word=False)
                pre.clear()
            elif loud:
                frames, quiet, peak = [chunk], 0, level
                # Up to 1.6 s, or until 0.48 s of quiet. Staying in needs a lower bar than getting
                # in: a quiet laptop mic dips below the trigger level mid-word.
                while len(frames) < 20 and quiet < 6:
                    c = self._read(stream)
                    frames.append(c)
                    lv = rms(c)
                    peak = max(peak, lv)
                    quiet = quiet + 1 if lv < max(noise * 1.8, 250) else 0
                frames = [*pre, *frames]
                pre.clear()
                audio = np.concatenate(frames).astype(np.float32) / 32768.0
                audio = np.concatenate([audio, np.zeros(SAMPLE_RATE // 4, np.float32)])  # clipped endings
                # The wake burst is short, so it only has to not be clearly someone else;
                # the whole command is checked again once it has been heard.
                if self._is_wake(wake, audio, peak, noise) and self._is_owner(audio, allow_short=True):
                    self.mouth.stop()
                    self.set_state("hearing")
                    self._hear(stream, stt, frames, noise, wake_word=True)
            else:
                pre.append(chunk)
                if not speaking:
                    noise = noise * 0.98 + level * 0.02
                self.set_state("speaking" if speaking else "follow" if follow else "idle")

    def _is_wake(self, wake: Transcriber, audio: np.ndarray, peak: float, noise: float) -> bool:
        segments, _ = wake.transcribe(audio, language="en", beam_size=1, initial_prompt=WAKE_HINT,
                                      without_timestamps=True)
        heard = " ".join(segment.text for segment in segments).strip()
        hit = by = is_wake(heard) and "WAKE"
        # Whisper misses the name in many Indian voices. Not while IRA talks: its own "Iran" would cut it off.
        if not hit and self.spotter is not None and not self.mouth.speaking:
            try:
                hit = by = self.spotter.hears(audio) and "WAKE (name)"
            except Exception:
                logger.warning("The second listener failed; going on with Whisper only", exc_info=True)
                self.spotter = None
        # What was heard is only logged with IRA_VOICE_DEBUG=1, for tuning IRA_WAKE_WORDS.
        shown = repr(heard[:80]) if os.getenv("IRA_VOICE_DEBUG") == "1" else f"{len(heard.split())} words"
        logger.info("Wake check (%.1fs, peak %.0f, noise %.0f): %s -> %s",
                    len(audio) / SAMPLE_RATE, peak, noise, shown, by or "no")
        return bool(hit)

    def _hear(self, stream: Stream, stt: Transcriber, frames: list[np.ndarray], noise: float, wake_word: bool,
              voiced: bool = True, called: bool = False) -> None:
        """Record until the owner pauses, then transcribe. ``voiced``: ``frames`` already hold speech.
        ``called``: the owner pressed the button, so IRA's name isn't needed."""
        start = last_voice = self._clock()
        early: Early | None = None      # written down during the pause that may be the end
        tries = 0
        while self._clock() - start < 20:
            chunk = self._read(stream)
            frames.append(chunk)
            if rms(chunk) > max(noise * 2.5, 400):
                last_voice, voiced = self._clock(), True
                early = None            # they went on: that was only half of it
            elif voiced and early is None and tries < 3 and self.hear_remote is not None and self._clock() - last_voice > EARLY_S < self.pause_s:
                tries += 1
                early = Early(self.hear_remote, to_wav(np.concatenate(frames).astype(np.float32) / 32768.0))
            if voiced and self._clock() - last_voice > self.pause_s:
                break
            if not voiced and self._clock() - start > 5:
                break
        audio = np.concatenate(frames).astype(np.float32) / 32768.0
        self.set_state("thinking")
        text = None
        if self.hear_remote is not None:
            try:
                text = early.result() if early is not None else self.hear_remote(to_wav(audio))
            except Exception:
                logger.debug("The brain could not write down the recording", exc_info=True)
        if text is None:  # no brain, or it couldn't: this laptop's own speech-to-text (English only)
            segments, _ = stt.transcribe(audio, language="en", beam_size=5, vad_filter=True, initial_prompt=STT_HINTS)
            text = " ".join(segment.text for segment in segments)
        # The tiny model hears "IRA" in ordinary talk now and then ("hey grade Dumbledore"). The brain, which
        # heard the whole sentence, says whether anybody called IRA; if not, IRA stays silent.
        if wake_word and not called and getattr(text, "named", None) is False and not is_wake(text):
            logger.info("Ignored: nobody called IRA")
            self.set_state("idle")
            return
        text = strip_wake(text.strip())
        logger.debug("Heard: %s", text[:200])
        answers = self._answers
        if answers is not None:  # IRA asked a question; this is the answer
            # A "yes" from the TV or a guest is no answer: it cancels, like silence.
            answers.put((text or None, audio) if self._is_owner(audio) else (None, None))
            self.set_state("idle")
            return
        if not text or is_hallucination(text):
            if wake_word:  # "IRA" on its own: ask what they want, then listen without the wake word
                self.conversing = True
                self.mouth.say("Yes?")
            self.set_state("idle")
            return
        if self.mouth.echo(text):
            logger.info("Ignored: IRA's own voice")
            self.set_state("idle")
            return
        if is_stop(text) and not self.interpreting and not self.talking and self._is_owner(audio, allow_short=True):
            self.mouth.stop()
            self.conversing = False
            self.set_state("idle")
            return
        if not self.interpreting and not self._is_owner(audio):
            self.set_state("idle")
            return
        # What comes after the answer needs "IRA" again, unless IRA asks something (VoiceSession.say): with the
        # ears open after every answer, one false wake-up had IRA joining the conversation in the room.
        self.conversing = self.interpreting or self.talking
        self.follow_up_heard = not wake_word and not self.interpreting and not self.talking
        self.on_heard(text)
        threading.Thread(target=self.on_command, args=(text,), daemon=True, name="ira-command").start()
