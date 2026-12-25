from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from ira import ears as ears_module
from ira.ears import CHUNK, Ears, is_hallucination, is_stop, is_wake, is_yes, strip_wake
from ira.mouth import is_echo


@pytest.mark.parametrize("heard", ["IRA, open Chrome", "Ira.", "Hey Ira what's the time", "ok IRA", "Eira", "hello, Aira!"])
def test_wake_word_is_recognised_at_the_start(heard):
    assert is_wake(heard)


@pytest.mark.parametrize("heard", ["", "the era of kings", "I was talking to IRA", "irate customers", "Hey there", "Mira",
                                   "Ada Lovelace was a mathematician", "Idaho is big", "Either way"])
def test_other_speech_is_not_a_wake_word(heard):
    assert not is_wake(heard)


def test_extra_spellings_can_be_added(monkeypatch):
    assert not is_wake("Ayrah open notepad")
    monkeypatch.setenv("IRA_WAKE_WORDS", "ayrah|eye ra")
    assert is_wake("Ayrah open notepad") and is_wake("eye ra")


def test_wake_word_is_removed_from_the_command():
    assert strip_wake("Hey IRA, open Chrome.") == "open Chrome."
    assert strip_wake("Ira") == ""
    assert strip_wake("open Chrome") == "open Chrome"


def test_stop_yes_and_noise_phrases():
    assert is_stop("Stop.") and is_stop("bas") and is_stop("ruko!")
    assert not is_stop("stop the music on my phone")
    assert is_yes("Yes please.") and is_yes("haan ji") and is_yes("Okay IRA")
    assert not is_yes("no") and not is_yes(None) and not is_yes("yes but delete everything")
    assert is_hallucination("Thank you.") and is_hallucination("") and not is_hallucination("thank you for the update")


def test_own_voice_is_recognised_as_echo():
    said = ["The weather in Delhi is sunny today."]
    assert is_echo("weather in Delhi is sunny", said)
    assert not is_echo("open Chrome please", said)
    assert not is_echo("sunny", said)  # a single word could be the owner


# -- the listening loop, with a scripted microphone and fake Whisper models ------------------


def seg(text):
    return SimpleNamespace(text=text)


class ScriptedMic:
    """Plays a script of loud/quiet chunks, advancing a fake clock 80 ms per chunk."""

    def __init__(self, ears, script):
        self.ears = ears
        self.chunks = []
        for kind, count in script:
            level = {"loud": 3000, "quiet": 50}[kind]
            self.chunks += [np.full(CHUNK, level, np.int16)] * count
        self.now = 1000.0
        ears._clock = lambda: self.now

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, frames):
        self.now += 0.08
        if not self.chunks:
            self.ears.running = False
            return np.zeros((frames, 1), np.int16), False
        return self.chunks.pop(0).reshape(-1, 1), False


class FakeWhisper:
    def __init__(self, *texts):
        self.texts = list(texts)
        self.calls = []

    def transcribe(self, audio, **kwargs):
        self.calls.append(kwargs)
        return [seg(self.texts.pop(0) if self.texts else "")], None


class FakeMouth:
    def __init__(self):
        self.said, self.stops = [], 0
        self.speaking = False
        self.last_spoke = 0.0

    def say(self, text):
        self.said.append(text)

    def stop(self):
        self.stops += 1

    def wait(self, timeout=120.0):
        return True

    def echo(self, heard):
        return is_echo(heard, self.said)


def run_ears(script, wake_texts=(), stt_texts=(), mouth=None, setup=None):
    mouth = mouth or FakeMouth()
    commands = []
    done = threading.Event()

    def on_command(text):
        commands.append(text)
        done.set()

    wake, stt = FakeWhisper(*wake_texts), FakeWhisper(*stt_texts)
    ears = Ears(mouth, on_command, models=(wake, stt))
    mic = ScriptedMic(ears, script)
    ears.open_stream = lambda: mic
    if setup:
        setup(ears, mic, mouth)
    ears.run()
    done.wait(1)
    return SimpleNamespace(ears=ears, mouth=mouth, commands=commands, wake=wake, stt=stt)


def test_wake_word_then_command_in_one_breath():
    r = run_ears([("quiet", 10), ("loud", 25), ("quiet", 20)], wake_texts=["IRA open"], stt_texts=["IRA, open Chrome."])
    assert r.commands == ["open Chrome."]
    assert "IRA" in r.wake.calls[0]["initial_prompt"]
    assert not r.ears.conversing and r.mouth.stops == 1  # saying "IRA" cuts off whatever IRA was saying


def test_speech_without_the_wake_word_is_ignored():
    r = run_ears([("quiet", 10), ("loud", 10), ("quiet", 20)], wake_texts=["what a goal"])
    assert r.commands == [] and r.stt.calls == []


def test_wake_word_alone_asks_what_they_want():
    r = run_ears([("quiet", 10), ("loud", 6), ("quiet", 30)], wake_texts=["Ira"], stt_texts=["Ira."])
    assert r.commands == [] and r.mouth.said == ["Yes?"] and r.ears.conversing


def test_follow_up_needs_no_wake_word():
    def setup(ears, mic, mouth):
        ears.conversing = True
        mouth.last_spoke = mic.now  # IRA just finished answering
    r = run_ears([("quiet", 10), ("loud", 10), ("quiet", 20)], stt_texts=["and in Mumbai?"], setup=setup)
    assert r.commands == ["and in Mumbai?"] and r.wake.calls == []


def test_follow_up_window_closes():
    def setup(ears, mic, mouth):
        ears.conversing = True
        mouth.last_spoke = mic.now - 30
    r = run_ears([("quiet", 10), ("loud", 10), ("quiet", 20)], wake_texts=["and in Mumbai"], setup=setup)
    assert r.commands == [] and len(r.wake.calls) == 1


def test_stop_cuts_ira_off_and_ends_the_conversation():
    def setup(ears, mic, mouth):
        ears.conversing = True
        mouth.last_spoke = mic.now
    r = run_ears([("quiet", 10), ("loud", 6), ("quiet", 20)], stt_texts=["Stop."], setup=setup)
    assert r.commands == [] and r.mouth.stops == 1 and not r.ears.conversing


def test_ira_hearing_itself_is_ignored():
    mouth = FakeMouth()
    mouth.said.append("The weather in Delhi is sunny today.")
    r = run_ears([("quiet", 10), ("loud", 25), ("quiet", 20)], wake_texts=["IRA"],
                 stt_texts=["IRA the weather in Delhi is sunny today"], mouth=mouth)
    assert r.commands == []


def test_muted_mic_hears_nothing():
    r = run_ears([("quiet", 5), ("loud", 25), ("quiet", 20)], wake_texts=["IRA"], stt_texts=["IRA open Chrome"],
                 setup=lambda ears, mic, mouth: setattr(ears, "listening", False))
    assert r.commands == [] and r.wake.calls == []


def test_push_to_talk_listens_without_the_wake_word():
    r = run_ears([("quiet", 3), ("loud", 15), ("quiet", 20)], stt_texts=["lock my laptop"],
                 setup=lambda ears, mic, mouth: ears.wake())
    assert r.commands == ["lock my laptop"] and r.wake.calls == []


def test_ask_returns_the_spoken_answer():
    mouth = FakeMouth()
    answers = []
    wake, stt = FakeWhisper(), FakeWhisper("Yes please.")
    ears = Ears(mouth, lambda text: None, models=(wake, stt))
    mic = ScriptedMic(ears, [("quiet", 10), ("loud", 8), ("quiet", 20)])
    ears.open_stream = lambda: mic
    # ask() runs on the command thread; the listening loop starts once the question is spoken.
    asker = threading.Thread(target=lambda: answers.append(ears.ask("Do you want me to send it?", timeout=1)))
    asker.start()
    while ears._answers is None:
        time.sleep(0.01)
    ears.run()
    asker.join(2)
    assert answers == ["Yes please."] and mouth.said == ["Do you want me to send it?"]
    assert wake.calls == []  # an answer needs no wake word


def test_microphone_errors_are_retried(monkeypatch):
    mouth = FakeMouth()
    states = []
    ears = Ears(mouth, lambda text: None, set_state=states.append, models=(FakeWhisper(), FakeWhisper()))
    attempts = []

    def broken_mic():
        attempts.append(1)
        if len(attempts) == 2:
            ears.running = False
        raise OSError("device unplugged")

    ears.open_stream = broken_mic
    monkeypatch.setattr(ears_module.time, "sleep", lambda seconds: None)
    ears.run()
    assert len(attempts) == 2 and "error" in states


# -- voice ID in the listening loop ------------------------------------------------------------


class FakeVoiceID:
    def __init__(self, owner=True):
        self.owner = owner
        self.checks = []

    def is_owner(self, audio, allow_short=False):
        self.checks.append(allow_short)
        return self.owner


def test_someone_else_saying_ira_is_ignored():
    vid = FakeVoiceID(owner=False)
    r = run_ears([("quiet", 10), ("loud", 25), ("quiet", 20)], wake_texts=["IRA open"], stt_texts=["IRA, open Chrome."],
                 setup=lambda ears, mic, mouth: setattr(ears, "voice_id", vid))
    assert r.commands == [] and r.stt.calls == [] and r.mouth.stops == 0  # not even an interruption
    assert vid.checks == [True]  # the wake burst is short, so only a clear mismatch stops it


def test_the_owner_is_checked_on_the_whole_command():
    vid = FakeVoiceID(owner=True)
    r = run_ears([("quiet", 10), ("loud", 25), ("quiet", 20)], wake_texts=["IRA open"], stt_texts=["IRA, open Chrome."],
                 setup=lambda ears, mic, mouth: setattr(ears, "voice_id", vid))
    assert r.commands == ["open Chrome."] and vid.checks == [True, False]


def test_a_yes_from_another_voice_counts_as_no_answer():
    mouth = FakeMouth()
    answers = []
    ears = Ears(mouth, lambda text: None, models=(FakeWhisper(), FakeWhisper("Yes.")), voice_id=FakeVoiceID(owner=False))
    mic = ScriptedMic(ears, [("quiet", 10), ("loud", 8), ("quiet", 20)])
    ears.open_stream = lambda: mic
    asker = threading.Thread(target=lambda: answers.append(ears.ask("Send it?", timeout=1)))
    asker.start()
    while ears._answers is None:
        time.sleep(0.01)
    ears.run()
    asker.join(2)
    assert answers == [None]


def test_voice_setup_hears_any_voice_and_keeps_the_audio():
    mouth = FakeMouth()
    got = []
    ears = Ears(mouth, lambda text: None, models=(FakeWhisper(), FakeWhisper("IRA, what's the weather like today?")),
                voice_id=FakeVoiceID(owner=False))
    ears.enrolling = True
    mic = ScriptedMic(ears, [("quiet", 10), ("loud", 20), ("quiet", 20)])
    ears.open_stream = lambda: mic
    asker = threading.Thread(target=lambda: got.append(ears.ask_clip("Please read sentence 1.", timeout=1)))
    asker.start()
    while ears._answers is None:
        time.sleep(0.01)
    ears.run()
    asker.join(2)
    heard, audio = got[0]
    assert heard == "what's the weather like today?" and audio is not None and len(audio) > 16000


# -- Hindi: the brain writes down what was said; this laptop's Whisper knows only English ------


def test_hindi_command_is_written_down_by_the_brain():
    got = []

    def brain(wav):
        got.append(wav[:4] + wav[8:12])
        return "आज मौसम कैसा है?"

    r = run_ears([("quiet", 10), ("loud", 25), ("quiet", 20)], wake_texts=["IRA"], stt_texts=["are more some guess"],
                 setup=lambda ears, mic, mouth: setattr(ears, "hear_remote", brain))
    assert r.commands == ["आज मौसम कैसा है?"]
    assert got == [b"RIFFWAVE"] and r.stt.calls == []  # the English model was not asked


def test_without_the_brain_the_laptop_uses_its_own_ears():
    def brain(wav):
        return None

    r = run_ears([("quiet", 10), ("loud", 25), ("quiet", 20)], wake_texts=["IRA open"], stt_texts=["IRA, open Chrome."],
                 setup=lambda ears, mic, mouth: setattr(ears, "hear_remote", brain))
    assert r.commands == ["open Chrome."] and len(r.stt.calls) == 1

    def broken(wav):
        raise OSError("offline")

    r = run_ears([("quiet", 10), ("loud", 25), ("quiet", 20)], wake_texts=["IRA open"], stt_texts=["IRA, open Chrome."],
                 setup=lambda ears, mic, mouth: setattr(ears, "hear_remote", broken))
    assert r.commands == ["open Chrome."]


def test_hindi_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("IRA_HINDI", "0")
    assert Ears(FakeMouth(), lambda text: None, models=(FakeWhisper(), FakeWhisper()), hear_remote=lambda wav: "x").hear_remote is None


def test_yes_and_stop_in_hindi():
    from ira.ears import is_stop, is_yes
    for yes in ("हाँ", "हां, भेज दो", "जी हाँ", "ठीक है", "कर दो"):
        assert is_yes(yes), yes
    for stop in ("रुको", "बस", "चुप"):
        assert is_stop(stop), stop
    assert not is_yes("हाँ तो आज मौसम कैसा है") and not is_yes("नहीं") and not is_stop("बस स्टैंड कहाँ है")


def test_in_interpreter_mode_anybody_may_speak_and_stop_reaches_the_brain():
    def setup(ears, mic, mouth):
        ears.interpreting = ears.conversing = True
        mouth.last_spoke = mic.now
        ears._is_owner = lambda audio, allow_short=False: False
    r = run_ears([("quiet", 3), ("loud", 12), ("quiet", 20)], stt_texts=["stop"], setup=setup)
    assert r.commands == ["stop"] and r.mouth.stops == 0
    def owner_only(ears, mic, mouth):
        setup(ears, mic, mouth)
        ears.interpreting = False
    assert run_ears([("quiet", 3), ("loud", 12), ("quiet", 20)], stt_texts=["where is the station"], setup=owner_only).commands == []


def heard(text, named):
    from ira.ears import Heard
    h = Heard(text)
    h.named = named
    return h


@pytest.mark.parametrize("text,named,commands,said", [
    ("hey grade Dumbledore. अरे Dumbledore तो", False, [], []),            # what woke it for real
    ("", False, [], []),                                                    # noise: not even "Yes?"
    ("chrome kholo", True, ["chrome kholo"], []),
    ("IRA, open Chrome", False, ["open Chrome"], []),                       # the name is there, whatever the model says
    ("open Chrome", None, ["open Chrome"], []),                             # an older brain doesn't say
    ("", True, [], ["Yes?"])])
def test_talk_that_only_sounds_like_ira_gets_no_answer(text, named, commands, said):
    def setup(ears, mic, mouth):
        ears.hear_remote = lambda wav: heard(text, named)
    r = run_ears([("quiet", 10), ("loud", 25), ("quiet", 20)], wake_texts=["Hey Ira"], setup=setup)
    assert r.commands == commands and r.mouth.said == said and not (r.ears.conversing and not said)


def test_the_button_needs_no_name():
    def setup(ears, mic, mouth):
        ears.hear_remote = lambda wav: heard("chrome kholo", False)
        ears.wake()
    assert run_ears([("quiet", 2), ("loud", 20), ("quiet", 20)], setup=setup).commands == ["chrome kholo"]


def test_only_a_question_leaves_the_ears_open():
    from ira.ears import expects_answer
    for text in ("What should I say?", "Shall I do it at 9 PM? Say yes or no.", "क्या मैं कर दूँ? हाँ या नहीं बोलिए।", 'Send "hi"?'):
        assert expects_answer(text), text
    for text in ("Can I help you with anything else?", "Done, boss. क्या मैं किसी और काम में मदद करूँ?", "Kya main aapki madad karun?", "It's ten, boss.", "", "You asked what? I did that already.", "Opening Chrome."):
        assert not expects_answer(text), text


def test_the_recording_is_written_down_during_the_pause():
    for script, calls in (([("quiet", 10), ("loud", 25), ("quiet", 25)], 1), ([("quiet", 10), ("loud", 20), ("quiet", 9), ("loud", 10), ("quiet", 25)], 2)):
        sent = []

        def setup(ears, mic, mouth):
            ears.hear_remote = lambda wav: sent.append(len(wav)) or heard("open Chrome" if len(sent) == calls else "half", True)
        r = run_ears(script, wake_texts=["Hey Ira"], setup=setup)
        # going on after a short pause makes the first half useless: only the whole sentence is acted on
        assert r.commands == ["open Chrome"] and len(sent) == calls and sent == sorted(sent)
