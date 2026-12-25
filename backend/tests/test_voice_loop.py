from __future__ import annotations

import time
from types import SimpleNamespace

from ira.assistant import AssistantResponse
from ira.voice_loop import VoiceSession


class FakeMouth:
    def __init__(self):
        self.said, self.events = [], []
        self.speaking = False

    def say(self, text, private=False):
        self.said.append(text)
        self.private = private
        self.events.append(("say", text))

    def stop(self):
        pass

    def wait(self, timeout=120.0):
        self.events.append(("wait",))
        return True


class FakeEars:
    def __init__(self, answer=None, clips=()):
        self.answer = answer
        self.clips = list(clips)  # (heard, audio) answers for voice setup
        self.asked = []
        self.listening = True
        self.conversing = False
        self.enrolling = False

    def ask(self, question, timeout=8.0):
        self.asked.append(question)
        return self.answer

    def ask_clip(self, question, timeout=8.0):
        self.asked.append(question)
        assert self.enrolling
        return self.clips.pop(0) if self.clips else (None, None)


class FakeVoiceID:
    def __init__(self, enrolled=False, fail_prepare=False):
        self.enrolled = enrolled
        self.fail_prepare = fail_prepare
        self.learned = None

    def prepare(self):
        if self.fail_prepare:
            raise OSError("offline")

    def enroll(self, clips):
        self.learned = clips
        self.enrolled = True

    def forget(self):
        had, self.enrolled = self.enrolled, False
        return had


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


def session_for(response, answer=None, clips=(), voice_id=None):
    assistant = FakeAssistant(response)
    mouth = FakeMouth()
    assistant.mouth = mouth
    session = VoiceSession(assistant, mouth=mouth, ears=FakeEars(answer, clips), voice_id=voice_id or FakeVoiceID())
    return session, assistant, mouth


def test_reply_is_spoken_then_actions_run():
    action = {"device": "windows-laptop", "capability": "open_app", "args": {"name": "chrome"}}
    session, assistant, mouth = session_for(AssistantResponse("Opening Chrome.", actions=[action]))
    session.handle_command("open Chrome")
    assert assistant.messages == ["open Chrome"] and assistant.ran == [[action]]
    # the reply is finished before the action runs, and the result is spoken after it
    assert mouth.events == [("say", "Opening Chrome."), ("wait",), ("run",), ("say", "Chrome is open.")]
    assert session.snapshot()["reply"] == "Opening Chrome." and session.state != "thinking"


def test_only_a_screen_answer_needs_the_offline_voice():
    for capability, private in (("read_screen", True), ("open_app", False)):
        session, _, mouth = session_for(AssistantResponse("Okay.", actions=[{"device": "laptop", "capability": capability, "args": {}}]))
        session.handle_command("go")
        assert mouth.said[-1] == "Chrome is open." and mouth.private is private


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


# -- voice ID ---------------------------------------------------------------------------------

import numpy as np

from ira.voice_id import LINES
from ira.voice_loop import matches_line


def clip(seconds=2.0):
    return np.zeros(int(seconds * 16000), np.float32)


def run_setup(session):
    assert session.learn_voice()
    for _ in range(200):
        if session.enroll_step == 0:
            break
        time.sleep(0.01)


def test_read_aloud_sentences_are_matched_loosely():
    assert matches_line("what's the weather like today", LINES[0])
    assert matches_line("Ira open my email and read the latest", LINES[1])
    assert not matches_line("please read sentence one on the screen", LINES[0])
    assert not matches_line(None, LINES[0])


def test_voice_setup_learns_from_three_read_sentences():
    vid = FakeVoiceID()
    good = [(line, clip()) for line in LINES]
    session, _, mouth = session_for(AssistantResponse("ok"), clips=good, voice_id=vid)
    run_setup(session)
    assert vid.enrolled and len(vid.learned) == 3
    assert session.ears.asked == [f"Please read sentence {i} on the screen." for i in (1, 2, 3)]
    assert not session.ears.enrolling
    assert session.snapshot()["voice_id"]["enrolled"] is True
    assert mouth.said[-1] == "Got it. From now on I will only listen to your voice."


def test_a_wrong_or_short_reading_is_asked_again():
    vid = FakeVoiceID()
    answers = [("something else entirely", clip()), (LINES[0], clip(0.5)), (LINES[0], clip()),
               (LINES[1], clip()), (LINES[2], clip())]
    session, _, _ = session_for(AssistantResponse("ok"), clips=answers, voice_id=vid)
    run_setup(session)
    assert vid.enrolled and len(vid.learned) == 3
    assert session.ears.asked.count("I didn't catch that. Please read it again, a little louder.") == 2


def test_voice_setup_gives_up_after_three_tries():
    vid = FakeVoiceID()
    session, _, mouth = session_for(AssistantResponse("ok"), clips=[("no", clip())] * 3, voice_id=vid)
    run_setup(session)
    assert not vid.enrolled and mouth.said[-1] == "Let's try again later. Say: learn my voice."


def test_voice_setup_without_the_model_says_so():
    vid = FakeVoiceID(fail_prepare=True)
    session, _, mouth = session_for(AssistantResponse("ok"), voice_id=vid)
    run_setup(session)
    assert not vid.enrolled and "could not download the voice model" in mouth.said[-1]


def test_learn_and_forget_my_voice_are_handled_on_the_laptop():
    vid = FakeVoiceID(enrolled=True)
    session, assistant, mouth = session_for(AssistantResponse("ok"), voice_id=vid)
    session.handle_command("forget my voice")
    assert not vid.enrolled and assistant.messages == []
    assert mouth.said == ["Okay, I forgot your voice. I will listen to everyone now."]
    session.ears.clips = [(line, clip()) for line in LINES]
    session.handle_command("IRA, learn my voice please")
    for _ in range(200):
        if vid.enrolled and session.enroll_step == 0:
            break
        time.sleep(0.01)
    assert vid.enrolled and assistant.messages == []


def test_the_ears_stay_open_only_after_a_question_and_the_brain_is_told():
    seen = []
    for reply, unnamed, stays in (("It's ten, boss.", False, False), ("Which song?", True, True), ("", True, False)):
        session, assistant, mouth = session_for(AssistantResponse(reply))
        assistant.brain_client = type("Brain", (), {"follow_up": False})()
        session.ears.follow_up_heard, session.ears.conversing = unnamed, True
        assistant.handle = lambda text, a=assistant, r=reply: seen.append(a.brain_client.follow_up) or AssistantResponse(r)
        session.handle_command("x")
        assert session.ears.conversing is stays and assistant.brain_client.follow_up is False
    assert seen == [False, True, True]


def test_talking_freely_keeps_the_ears_open_for_the_owner_only():
    session, assistant, _ = session_for(AssistantResponse("Sure, I'm listening.", listen=True, talk=True))
    session.handle_command("let's talk")
    assert session.ears.talking and session.ears.conversing and not session.ears.interpreting
    assistant.response = AssistantResponse("Alright.")
    session.handle_command("that's all")
    assert not session.ears.talking and not session.ears.conversing


def test_the_drive_and_the_internet_are_mentioned_once():
    from ira.watch import LaptopWatch
    said, state = [], {"gb": 20.0, "online": True, "quiet": False}
    w = LaptopWatch(said.append, lambda: state["gb"], lambda: state["online"], lambda: state["quiet"])
    assert w.check() is None
    state["gb"] = 3.2
    w.check(), w.check()
    assert said == ["The laptop's main drive has only 3 gigabytes left, boss. Clear some space soon."]
    state["online"] = False
    for _ in range(5):
        w.check()
    state["online"] = True
    w.check(), w.check()
    assert len(said) == 3 and "down" in said[1] and "back" in said[2]
    state.update(gb=20.0)
    w.check()
    state.update(gb=2.0, quiet=True)
    assert w.check() is None                       # at night it waits
    state["quiet"] = False
    assert "2 gigabytes" in w.check()


def test_a_long_wait_is_answered_with_one_moment(monkeypatch):
    import time
    from ira import voice_loop as V
    monkeypatch.setattr(V, "PATIENCE_S", 0.05)
    for text, delay, unnamed, expected in (("tell me a story", 0.3, False, "One moment."), ("कहानी सुनाओ", 0.3, False, "एक मिनट।"), ("time", 0.0, False, None), ("chatter", 0.3, True, None)):
        session, assistant, mouth = session_for(AssistantResponse("Here."))
        mouth.is_ready = lambda line: True
        session.ears.follow_up_heard = unnamed
        assistant.handle = lambda t, d=delay: time.sleep(d) or AssistantResponse("Here.")
        session.handle_command(text)
        time.sleep(0.1)
        assert mouth.said == ([expected] if expected else []) + ["Here."], text
