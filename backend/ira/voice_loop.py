"""Hands-free IRA on the laptop: wake word in, brain reply out loud, actions run.

``VoiceSession`` owns the always-on listener (``Ears``) and the voice (``Mouth``). Each command
goes to IRA-OS through the same ``IRAAssistant`` the UI uses. The reply is spoken sentence by
sentence, then the actions the brain returned for this laptop run. Risky actions are asked about
out loud and need a spoken "yes"; anything else, or silence, cancels them.

The desktop UI reads ``snapshot()`` through ``GET /voice`` to show what IRA is doing.
Set ``IRA_WAKE_WORD=0`` to turn the always-on listener off (push-to-talk still works).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from .ears import Ears, is_yes
from .mouth import Mouth

logger = logging.getLogger(__name__)

STATES = ("starting", "idle", "follow", "hearing", "thinking", "speaking", "paused", "error", "off")


class VoiceSession:
    def __init__(self, assistant: Any, mouth: Mouth | None = None, ears: Ears | None = None) -> None:
        self.assistant = assistant
        self.mouth = mouth or Mouth()
        self.ears = ears or Ears(self.mouth, self.handle_command, set_state=self._set_state, on_heard=self._heard)
        self.state = "starting"
        self.heard = ""
        self.reply = ""
        self.updated = time.time()
        self._lock = threading.Lock()
        self._command_gen = 0
        self._active = 0  # commands still waiting for the brain
        # Risky actions (here or on another device) are confirmed by voice, through the same mic.
        assistant.action_executor.confirm = self.confirm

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

    def snapshot(self) -> dict[str, Any]:
        state = self.state
        if state in {"idle", "follow"} and self.mouth.speaking:
            state = "speaking"
        return {"state": state, "heard": self.heard, "reply": self.reply, "listening": self.ears.listening,
                "conversing": self.ears.conversing, "updated": self.updated}

    # -- controls ----------------------------------------------------------------------------

    def start(self) -> None:
        self.ears.start()

    def stop(self) -> None:
        self.ears.running = False
        self.mouth.stop()

    def set_listening(self, on: bool) -> None:
        self.ears.listening = on
        if not on:
            self.ears.conversing = False

    def say(self, text: str) -> None:
        """Speak a reply that came from somewhere else (a typed command in the UI)."""
        self.reply = text
        self.updated = time.time()
        self.mouth.say(text)

    def confirm(self, capability: str) -> bool:
        answer = self.ears.ask(f"Do you want me to {capability.replace('_', ' ')}? Say yes to confirm.")
        approved = is_yes(answer)
        if not approved:
            self.mouth.say("Okay, cancelled.")
        return approved

    # -- one spoken command --------------------------------------------------------------------

    def handle_command(self, text: str) -> None:
        with self._lock:
            self._command_gen += 1
            gen = self._command_gen
            self._active += 1
        try:
            self._set_state("thinking")
            response = self.assistant.handle(text)
            if gen != self._command_gen:
                return  # the owner already asked something newer
            self.say(response.text)
            if response.actions or response.confirmations:
                self.mouth.wait()
                results = (self.assistant.execute_actions(response.actions)
                           + self.assistant.answer_confirmations(response.confirmations))
                if results and gen == self._command_gen:
                    self.mouth.say(" ".join(results))
        except Exception:
            logger.exception("Voice command failed")
            self.mouth.say("Sorry, something went wrong.")
        finally:
            with self._lock:
                self._active -= 1
            if self.state == "thinking":
                self.state = "idle"
                self.updated = time.time()
