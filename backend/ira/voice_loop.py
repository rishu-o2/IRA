"""Hands-free IRA on the laptop: wake word in, brain reply out loud, actions run.

``VoiceSession`` owns the always-on listener (``Ears``) and the voice (``Mouth``). Each command
goes to IRA-OS through the same ``IRAAssistant`` the UI uses. The reply is spoken sentence by
sentence, then the actions the brain returned for this laptop run. Risky actions are asked about
out loud and need a spoken "yes"; anything else, or silence, cancels them.

Voice ID: "learn my voice" (or the UI's button) asks the owner to read three sentences shown on
screen and saves a voiceprint; after that only that voice is obeyed. "Forget my voice" turns it off.

The desktop UI reads ``snapshot()`` through ``GET /voice`` to show what IRA is doing.
Set ``IRA_WAKE_WORD=0`` to turn the always-on listener off (push-to-talk still works).
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any

from .ears import Ears, expects_answer, is_yes
from .mouth import Mouth
from .screen import about_screen
from .voice_id import LINES, SAMPLE_RATE, VoiceID

logger = logging.getLogger(__name__)

STATES = ("starting", "idle", "follow", "hearing", "thinking", "speaking", "paused", "error", "off")
_LEARN = re.compile(r"\b(learn|train on|record|set up|remember|recognise|recognize) my voice\b", re.I)
_FORGET = re.compile(r"\b(forget|delete|remove|reset) my voice\b", re.I)
_WORD = re.compile(r"[a-z']+")


def matches_line(heard: str | None, line: str) -> bool:
    """True when most of a read-aloud sentence's words were heard (so it was the owner reading it)."""
    wanted = {w for w in _WORD.findall(line.lower()) if len(w) > 2 and w != "ira"}
    got = set(_WORD.findall((heard or "").lower()))
    return bool(wanted) and len(wanted & got) >= 0.5 * len(wanted)


PATIENCE_S = 3.0        # seconds without an answer before IRA says so
MOMENT, MOMENT_HI = "One moment.", "एक मिनट।"


class VoiceSession:
    def __init__(self, assistant: Any, mouth: Mouth | None = None, ears: Ears | None = None,
                 voice_id: VoiceID | None = None) -> None:
        self.assistant = assistant
        self.mouth = mouth or Mouth()
        self.voice_id = voice_id or VoiceID()
        self.ears = ears or Ears(self.mouth, self.handle_command, set_state=self._set_state, on_heard=self._heard,
                                 voice_id=self.voice_id,
                                 hear_remote=getattr(getattr(assistant, "brain_client", None), "hear", None))
        self.enroll_step = 0  # 1-3 while the owner is reading the sentences, else 0
        self.enroll_message = ""
        self.state = "starting"
        self.heard = ""
        self.reply = ""
        self.updated = time.time()
        self._lock = threading.Lock()
        self._command_gen = 0
        self._active = 0  # commands still waiting for the brain
        # Risky actions (here or on another device) are confirmed by voice, through the same mic.
        assistant.action_executor.confirm = self.confirm
        # Reminders and other announcements from the brain are spoken in IRA's own voice.
        from .capabilities import set_announcer
        set_announcer(self.say)

    # -- state for the UI --------------------------------------------------------------------

    def _set_state(self, state: str) -> None:
        if self.state == "thinking" and state in {"idle", "follow"} and self._busy():
            return  # the listener is idle, but a command is still on its way to the brain
        if state != self.state:
            self.state = state
            self.updated = time.time()

    def _busy(self) -> bool:
        with self._lock:
            return self._active > 0

    def _heard(self, text: str) -> None:
        self.heard = text
        self.updated = time.time()

    def levels(self) -> dict[str, float]:
        """How loud IRA's voice and the mic are right now (0-1), polled fast by the window."""
        return {"speak": round(self.mouth.level(), 3) if hasattr(self.mouth, "level") else 0.0,
                "mic": round(float(getattr(self.ears, "level", 0.0)), 3)}

    def snapshot(self) -> dict[str, Any]:
        state = self.state
        if state in {"idle", "follow"} and self.mouth.speaking:
            state = "speaking"
        return {"state": state, "heard": self.heard, "reply": self.reply, "listening": self.ears.listening,
                "conversing": self.ears.conversing, "updated": self.updated,
                "voice_id": {"enrolled": self.voice_id.enrolled, "enrolling": self.enroll_step > 0,
                             "step": self.enroll_step, "line": LINES[self.enroll_step - 1] if self.enroll_step else "",
                             "message": self.enroll_message,
                             # how close the last voice was to the owner's, for tuning IRA_VOICE_ID_THRESHOLD
                             "last_score": getattr(self.voice_id, "last_score", None),
                             "threshold": getattr(self.voice_id, "threshold", None)}}

    # -- controls ----------------------------------------------------------------------------

    def start(self) -> None:
        self.ears.start()
        self.mouth.keep_ready(MOMENT, MOMENT_HI)
        from .watch import BatteryWatch, LaptopWatch
        LaptopWatch(self.say).start()    # the drive nearly full, the internet gone
        BatteryWatch(self.say).start()   # IRA warns about a low battery without being asked

    def stop(self) -> None:
        self.ears.running = False
        self.mouth.stop()

    def set_listening(self, on: bool) -> None:
        self.ears.listening = on
        if not on:
            self.ears.conversing = False

    def say(self, text: str, private: bool = False) -> None:
        """Speak a reply that came from somewhere else (a typed command in the UI). ``private``: see Mouth.say."""
        self.reply = text
        self.updated = time.time()
        # only a question leaves the ears open for an answer without "IRA"
        self.ears.conversing = expects_answer(text) or getattr(self.ears, "interpreting", False) or getattr(self.ears, "talking", False)
        self.mouth.say(text, private=private)

    def confirm(self, capability: str) -> bool:
        answer = self.ears.ask(f"Do you want me to {capability.replace('_', ' ')}? Say yes to confirm.")
        approved = is_yes(answer)
        if not approved:
            self.mouth.say("Okay, cancelled.")
        return approved

    # -- voice ID ------------------------------------------------------------------------------

    def learn_voice(self) -> bool:
        """Start learning the owner's voice in the background. False if it is already running."""
        with self._lock:
            if self.enroll_step:
                return False
            self.enroll_step = 1
        threading.Thread(target=self._learn_voice, daemon=True, name="ira-voice-setup").start()
        return True

    def _set_enroll(self, step: int, message: str) -> None:
        self.enroll_step, self.enroll_message = step, message
        self.updated = time.time()

    def _learn_voice(self) -> None:
        self.ears.enrolling = True
        try:
            self._set_enroll(1, "Getting the voice model ready...")
            self.say("Let's learn your voice. Open the IRA window and read each sentence out loud when I ask.")
            try:
                self.voice_id.prepare()  # downloads the 26 MB model the first time
            except Exception as exc:
                logger.warning("Voice model unavailable: %s", exc)
                self._set_enroll(0, "I could not download the voice model. Check the internet and try again.")
                self.mouth.say("I could not download the voice model. Please check the internet and try again.")
                return
            clips = []
            for step, line in enumerate(LINES, start=1):
                prompt = f"Please read sentence {step} on the screen."
                for attempt in range(3):
                    self._set_enroll(step, f"Read sentence {step} of {len(LINES)} out loud.")
                    heard, audio = self.ears.ask_clip(prompt, timeout=12)
                    if audio is not None and len(audio) >= 1.5 * SAMPLE_RATE and matches_line(heard, line):
                        clips.append(audio)
                        break
                    prompt = "I didn't catch that. Please read it again, a little louder."
                else:
                    self._set_enroll(0, "Voice setup stopped: I couldn't hear the sentence clearly.")
                    self.mouth.say("Let's try again later. Say: learn my voice.")
                    return
            self.voice_id.enroll(clips)
            self._set_enroll(0, "Your voice is learned. IRA now listens only to you.")
            self.mouth.say("Got it. From now on I will only listen to your voice.")
        except Exception:
            logger.exception("Voice setup failed")
            self._set_enroll(0, "Voice setup failed.")
            self.mouth.say("Sorry, voice setup failed.")
        finally:
            self.ears.enrolling = False

    def forget_voice(self) -> bool:
        had = self.voice_id.forget()
        self._set_enroll(0, "Voice ID is off. IRA listens to everyone." if had else "")
        return had

    def _one_moment(self, gen: int, text: str) -> None:
        """A long answer: say that the owner was heard, rather than leaving them in silence."""
        line = MOMENT_HI if re.search("[\u0900-\u097F]", text) else MOMENT
        if gen == self._command_gen and not self.mouth.speaking and getattr(self.mouth, "is_ready", lambda _: False)(line) \
                and not getattr(self.ears, "follow_up_heard", False):      # that may have been said to somebody else
            self.mouth.say(line)

    # -- one spoken command --------------------------------------------------------------------

    def handle_command(self, text: str) -> None:
        with self._lock:
            self._command_gen += 1
            gen = self._command_gen
            self._active += 1
        try:
            if _FORGET.search(text):
                self.say("Okay, I forgot your voice. I will listen to everyone now."
                         if self.forget_voice() else "I haven't learned anyone's voice yet.")
                return
            if _LEARN.search(text):
                if not self.learn_voice():
                    self.say("We are already learning your voice.")
                return
            self._set_state("thinking")
            waiting = threading.Timer(PATIENCE_S, self._one_moment, args=(gen, text))
            waiting.daemon = True
            waiting.start()
            brain = getattr(self.assistant, "brain_client", None)
            if brain is not None:
                brain.follow_up = getattr(self.ears, "follow_up_heard", False)
            try:
                response = self.assistant.handle(text)
            finally:
                waiting.cancel()
                if brain is not None:
                    brain.follow_up = False
            if gen != self._command_gen:
                return  # the owner already asked something newer
            # talking freely: like interpreter mode the ears stay open, but only for the owner's voice
            self.ears.talking = getattr(response, "talk", False)
            self.ears.interpreting = getattr(response, "listen", False) and not self.ears.talking
            if getattr(response, "voice", ""):
                from .mouth import speak_as
                speak_as(response.text, response.voice)
            self.say(response.text)
            if response.actions or response.confirmations:
                self.mouth.wait()
                results = (self.assistant.execute_actions(response.actions)
                           + self.assistant.answer_confirmations(response.confirmations))
                if results and gen == self._command_gen:
                    self.mouth.say(" ".join(results), private=about_screen(response.actions))
        except Exception:
            logger.exception("Voice command failed")
            self.mouth.say("Sorry, something went wrong.")
        finally:
            with self._lock:
                self._active -= 1
            if self.state == "thinking":
                self.state = "idle"
                self.updated = time.time()
