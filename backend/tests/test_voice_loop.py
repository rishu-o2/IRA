from __future__ import annotations

from types import SimpleNamespace

from ira.assistant import AssistantResponse
from ira.voice_loop import VoiceSession


class FakeMouth:
    def __init__(self):
        self.said, self.events = [], []
        self.speaking = False

    def say(self, text):
        self.said.append(text)
        self.events.append(("say", text))

    def stop(self):
        pass

    def wait(self, timeout=120.0):
        self.events.append(("wait",))
        return True


class FakeEars:
    def __init__(self, answer=None):
        self.answer = answer
        self.asked = []
        self.listening = True
        self.conversing = False

    def ask(self, question, timeout=8.0):
        self.asked.append(question)
        return self.answer


class FakeAssistant:
    def __init__(self, response):
        self.response = response
        self.messages = []
        self.action_executor = SimpleNamespace(confirm=None)
        self.ran = []

    def handle(self, text):
        self.messages.append(text)
        return self.response

    def execute_actions(self, actions):
        self.ran.append(actions)
        self.mouth.events.append(("run",))
        return ["Chrome is open."]

    def answer_confirmations(self, confirmations):
        return []


def session_for(response, answer=None):
    assistant = FakeAssistant(response)
    mouth = FakeMouth()
    assistant.mouth = mouth
    return VoiceSession(assistant, mouth=mouth, ears=FakeEars(answer)), assistant, mouth


def test_reply_is_spoken_then_actions_run():
    action = {"device": "windows-laptop", "capability": "open_app", "args": {"name": "chrome"}}
    session, assistant, mouth = session_for(AssistantResponse("Opening Chrome.", actions=[action]))
    session.handle_command("open Chrome")
    assert assistant.messages == ["open Chrome"] and assistant.ran == [[action]]
    # the reply is finished before the action runs, and the result is spoken after it
    assert mouth.events == [("say", "Opening Chrome."), ("wait",), ("run",), ("say", "Chrome is open.")]
    assert session.snapshot()["reply"] == "Opening Chrome." and session.state != "thinking"


def test_a_failing_brain_is_said_out_loud():
    session, assistant, mouth = session_for(None)
    assistant.handle = lambda text: (_ for _ in ()).throw(RuntimeError("boom"))
    session.handle_command("hello")
    assert mouth.said == ["Sorry, something went wrong."]


def test_risky_actions_are_confirmed_by_voice():
    session, assistant, mouth = session_for(AssistantResponse("ok"), answer="haan ji")
    assert assistant.action_executor.confirm == session.confirm
    assert session.confirm("send_email") is True
    assert session.ears.asked == ["Do you want me to send email? Say yes to confirm."]


def test_anything_but_yes_cancels():
    for answer in (None, "no", "wait what"):
        session, _, mouth = session_for(AssistantResponse("ok"), answer=answer)
        assert session.confirm("delete_file") is False
        assert mouth.said == ["Okay, cancelled."]


def test_muting_ends_the_conversation():
    session, _, _ = session_for(AssistantResponse("ok"))
    session.ears.conversing = True
    session.set_listening(False)
    assert session.snapshot()["listening"] is False and not session.ears.conversing
