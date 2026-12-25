from __future__ import annotations

from ira.assistant import IRAAssistant
from ira.brain_client import BrainAuthenticationError, BrainError
from ira.capabilities import ActionExecutor, CAPABILITIES, Capability


class FakeBrain:
    device_id = "windows-laptop"

    def __init__(self, frame=None, error=None):
        self.frame = frame or {"reply": "Brain reply", "actions": [], "remembered": []}
        self.error = error
        self.messages = []
        self.capabilities = list(CAPABILITIES)

    def did(self, capability, args):
        pass

    async def request(self, message):
        self.messages.append(message)
        if self.error:
            raise self.error
        return self.frame


def assistant_for(frame=None, error=None, confirm=None):
    brain = FakeBrain(frame, error)
    executor = ActionExecutor("windows-laptop", confirm)
    return IRAAssistant(brain_client=brain, action_executor=executor), brain


def test_requests_that_are_not_instant_commands_go_to_the_brain():
    assistant, brain = assistant_for()
    response = assistant.handle("please set the music volume to 30 and play something calm")
    assert response.text == "Brain reply"
    assert brain.messages == ["please set the music volume to 30 and play something calm"]
    assert brain.capabilities == list(CAPABILITIES)


def test_unreachable_brain_returns_spoken_fallback():
    assistant, _ = assistant_for(error=BrainError("IRA-OS is unavailable. I could not reach the assistant brain."))
    response = assistant.handle("hello")
    assert response.handled is False
    assert "unavailable" in response.text


def test_authentication_failure_returns_clear_token_message():
    assistant, _ = assistant_for(error=BrainAuthenticationError(
        "IRA-OS authentication failed. IRA_TOKEN is wrong or was rejected; check the device token."
    ))
    response = assistant.handle("hello")
    assert response.handled is False
    assert "IRA_TOKEN is wrong" in response.text


def test_valid_brain_action_runs_allowlisted_handler(monkeypatch):
    calls = []
    monkeypatch.setitem(CAPABILITIES, "set_volume", Capability(lambda level: calls.append(level) or f"Volume set to {level}%.", {"level": int}, {"level": (0, 100)}))
    action = {"device": "windows-laptop", "capability": "set_volume", "args": {"level": 30}}
    assistant, _ = assistant_for({"reply": "Setting volume.", "actions": [action]})
    response = assistant.handle("set the volume to 30")
    assert calls == []
    results = assistant.execute_actions(response.actions)
    assert calls == [30]
    assert "Volume set to 30%" in results[0]


def test_invalid_args_are_rejected_without_running_handler(monkeypatch):
    calls = []
    monkeypatch.setitem(CAPABILITIES, "set_volume", Capability(lambda level: calls.append(level) or "changed", {"level": int}, {"level": (0, 100)}))
    executor = ActionExecutor("windows-laptop")
    result = executor.execute([{"device": "windows-laptop", "capability": "set_volume", "args": {"level": 101}}])
    assert calls == []
    assert "refused" in result[0].lower()


def test_confirmation_is_denied_by_default(monkeypatch):
    calls = []
    monkeypatch.setitem(CAPABILITIES, "lock_screen", Capability(lambda: calls.append(True) or "locked", {}))
    executor = ActionExecutor("windows-laptop")
    result = executor.execute([{"device": "windows-laptop", "capability": "lock_screen", "args": {}, "requires_confirmation": True}])
    assert calls == []
    assert "cancelled" in result[0].lower()


def test_sensitive_capability_requires_confirmation_even_without_brain_flag(monkeypatch):
    calls = []
    monkeypatch.setitem(CAPABILITIES, "send_message", Capability(lambda text: calls.append(text) or "sent", {"text": str}))
    result = ActionExecutor("windows-laptop").execute([
        {"device": "windows-laptop", "capability": "send_message", "args": {"text": "hello"}}
    ])
    assert calls == []
    assert "cancelled" in result[0].lower()


def test_explicit_confirmation_allows_action(monkeypatch):
    calls = []
    monkeypatch.setitem(CAPABILITIES, "lock_screen", Capability(lambda: calls.append(True) or "locked", {}))
    executor = ActionExecutor("windows-laptop", confirm=lambda _: True)
    result = executor.execute([{"device": "windows-laptop", "capability": "lock_screen", "args": {}, "requires_confirmation": True}])
    assert calls == [True]
    assert result == ["locked"]


def test_foreign_device_action_is_ignored(monkeypatch):
    calls = []
    monkeypatch.setitem(CAPABILITIES, "mute", Capability(lambda: calls.append(True) or "muted", {}))
    result = ActionExecutor("windows-laptop").execute([{"device": "phone", "capability": "mute", "args": {}}])
    assert calls == []
    assert result == []


def test_unknown_capability_is_refused():
    result = ActionExecutor("windows-laptop").execute([{"device": "windows-laptop", "capability": "do_magic", "args": {}}])
    assert "refused unknown capability" in result[0].lower()


def test_open_app_refuses_non_allowlisted_name():
    result = ActionExecutor("windows-laptop").execute([{"device": "windows-laptop", "capability": "open_app", "args": {"app_name": "cmd.exe /c whoami"}}])
    assert "refused" in result[0].lower()


def test_normalization_helper_remains_available():
    assistant, _ = assistant_for()
    assert assistant._normalize_command("hey ira, please open notepad please") == "open notepad"


def test_open_app_opens_an_allowlisted_app(monkeypatch):
    from ira import capabilities
    opened = []
    monkeypatch.setattr(capabilities.actions, "open_app", lambda name: opened.append(name) or f"Opened {name}.")
    result = ActionExecutor("windows-laptop").execute(
        [{"device": "windows-laptop", "capability": "open_app", "args": {"app_name": "File Explorer"}}])
    assert opened == ["explorer"] and result == ["Opened explorer."]


def test_open_app_refusal_comes_from_the_allowlist():
    result = ActionExecutor("windows-laptop").execute(
        [{"device": "windows-laptop", "capability": "open_app", "args": {"app_name": "cmd.exe /c whoami"}}])
    assert result == ["Action refused: App is not in the known-apps allowlist"]


def test_every_capability_handler_takes_the_arguments_it_advertises():
    # IRA-OS sends back exactly the argument names in the schema; a handler with other
    # parameter names fails every time ("unexpected keyword argument").
    import inspect
    for name, capability in CAPABILITIES.items():
        assert list(inspect.signature(capability.handler).parameters) == [*capability.schema, *(["agreed"] if capability.asks else [])], name


def test_announce_speaks_through_the_voice_session(monkeypatch):
    from ira import capabilities
    said = []
    monkeypatch.setattr(capabilities, "_announcer", said.append)
    result = ActionExecutor("windows-laptop").execute(
        [{"device": "windows-laptop", "capability": "announce", "args": {"text": "Reminder:   call mum"}}])
    assert said == ["Reminder: call mum"] and result == ["Said it out loud on the laptop."]
    assert any(c["name"] == "announce" and c["args"] == {"text": {"type": "string"}}
               for c in capabilities.brain_capabilities())


def test_interpreter_mode_and_the_translations_voice_come_from_the_brain():
    from ira.assistant import IRAAssistant

    class Brain:
        device_id, frames = "laptop", [{"reply": "Merci.", "voice": "fr-FR-YvetteNeural", "listen": True},
                                       {"reply": "Quelle heure est-il ?", "listen": True}, {"reply": "Okay.", "voice": "not a voice!"}]
        async def request(self, text):
            return self.frames.pop(0)
    a = IRAAssistant(brain_client=Brain())
    r = a.handle("be my interpreter for French")
    assert r.voice == "fr-FR-YvetteNeural" and r.listen
    assert a.handle("what is the time").text == "Quelle heure est-il ?"      # translated, not answered here
    r = a.handle("stop translating")
    assert r.voice == "" and not r.listen and "It's" in a.handle("what is the time").text


def test_only_a_few_quick_commands_are_reported_for_habits():
    class Brain:
        device_id = "laptop"
        link = None
        told = []

        def did(self, capability, args):
            self.told.append((capability, args))
    a = IRAAssistant(brain_client=Brain())
    for text in ("open chrome", "set volume to 40", "what's on my screen", "what time is it", "battery"):
        a.handle(text)
    assert Brain.told == [("open_app", {"app_name": "chrome"}), ("set_volume", {"level": 40})]
