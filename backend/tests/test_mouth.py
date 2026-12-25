from __future__ import annotations

import threading
import time

import numpy as np

from ira.mouth import Mouth, split_sentences


def test_replies_are_split_into_sentences():
    assert split_sentences("Hi there!  It is 5.30 p.m. now. Okay? Done") == ["Hi there!", "It is 5.30 p.m. now. Okay? Done"]
    assert split_sentences("मौसम अच्छा है। कल बारिश होगी।") == ["मौसम अच्छा है।", "कल बारिश होगी।"]
    assert split_sentences("  ...  ") == []


class FakePlayer:
    def __init__(self, hold=None):
        self.played = []
        self.stopped = 0
        self.hold = hold  # an Event to block on, to test stop()

    def play(self, audio, rate):
        self.played.append(round(float(audio[0]), 3))
        if self.hold is not None:
            self.hold.wait(2)

    def stop(self):
        self.stopped += 1
        if self.hold is not None:
            self.hold.set()


class FakeOffline:
    def __init__(self):
        self.spoken = []

    def speak(self, text, cancelled):
        self.spoken.append(text)

    def stop(self):
        pass


def numbered_synth(text):
    # Each sentence's audio carries its number, so the playing order can be checked.
    return np.full(10, float(text.split()[-1].strip(".")) / 10, np.float32), 24000


def test_sentences_play_in_order_and_wait_returns():
    player = FakePlayer()
    mouth = Mouth(synth=numbered_synth, player=player, offline=FakeOffline(), private=False, chunk_limit=1)
    mouth.say("Sentence 1. Sentence 2. Sentence 3.")
    assert mouth.wait(5)
    assert player.played == [0.1, 0.2, 0.3]
    assert not mouth.speaking and mouth.last_spoke > 0
    assert [text for _, text in mouth.said] == ["Sentence 1.", "Sentence 2.", "Sentence 3."]


def test_stop_drops_the_rest_of_the_reply():
    hold = threading.Event()
    player = FakePlayer(hold=hold)
    mouth = Mouth(synth=numbered_synth, player=player, offline=FakeOffline(), private=False, chunk_limit=1)
    mouth.say("Sentence 1. Sentence 2. Sentence 3.")
    while not player.played:
        time.sleep(0.01)
    mouth.stop()
    assert mouth.wait(5)
    assert player.played == [0.1] and player.stopped == 1


def test_offline_voice_is_used_without_internet():
    def no_internet(text):
        raise OSError("no network")

    offline = FakeOffline()
    mouth = Mouth(synth=no_internet, player=FakePlayer(), offline=offline, private=False, chunk_limit=1)
    mouth.say("Hello. I am offline.")
    assert mouth.wait(5)
    assert offline.spoken == ["Hello.", "I am offline."]


def test_private_voice_never_goes_online():
    calls = []
    offline = FakeOffline()
    mouth = Mouth(synth=lambda text: calls.append(text), player=FakePlayer(), offline=offline, private=True)
    mouth.say("Keep this local.")
    assert mouth.wait(5)
    assert calls == [] and offline.spoken == ["Keep this local."]


def test_short_replies_are_spoken_in_one_go():
    from ira.mouth import chunk_reply
    assert chunk_reply("It's 20 degrees in Delhi. Anything else?") == ["It's 20 degrees in Delhi. Anything else?"]
    long = " ".join(f"This is sentence number {i} of a long answer." for i in range(20))
    chunks = chunk_reply(long, 120)
    assert len(chunks) > 1 and all(len(c) <= 120 for c in chunks) and " ".join(chunks) == long


def test_speaking_level_follows_the_audio_being_played():
    from ira.mouth import SoundDevicePlayer
    player = SoundDevicePlayer()
    assert player.level() == 0.0
    loud = np.full(24000, 0.3, np.float32)
    player._playing = (loud, 24000, time.monotonic())
    assert 0.9 < player.level() <= 1.0
    player._playing = (np.zeros(24000, np.float32), 24000, time.monotonic())
    assert player.level() == 0.0


def test_a_long_reply_starts_with_its_first_sentence_alone():
    from ira.mouth import chunk_reply
    long = "It's 16 degrees in Phagwara right now. It's quite overcast out there, with a high of 17 today. Only a 6 percent chance of rain. Tomorrow looks foggy."
    chunks = chunk_reply(long)
    assert chunks[0] == "It's 16 degrees in Phagwara right now."
    assert len(chunks) == 2 and " ".join(chunks) == long
    assert chunk_reply("Sure. Opening Chrome.") == ["Sure. Opening Chrome."]  # short replies stay whole


def test_a_translation_is_spoken_in_its_own_voice():
    from ira import mouth
    assert mouth.voice_for("நன்றி") == "ta-IN-PallaviNeural" and mouth.voice_for("नमस्ते") == "hi-IN-SwaraNeural"
    mouth.speak_as("Merci beaucoup. À demain.", "fr-FR-YvetteNeural")
    assert mouth.voice_for("À demain.") == "fr-FR-YvetteNeural"
    assert mouth.voice_for("It's ten, boss.").startswith("en-IN")
    mouth.speak_as("", "")


def test_what_is_on_the_screen_is_never_sent_to_the_online_voice():
    import time as _time
    from ira.mouth import Mouth
    online, offline = [], []
    class Player:
        def play(self, *a): pass
        def stop(self): pass
    class Offline:
        def speak(self, text, stopped): offline.append(text)
        def stop(self): pass
    mouth = Mouth(synth=lambda text: online.append(text) or ([], 1), player=Player(), offline=Offline(), private=False)
    mouth.say("Your bank page is open.", private=True)
    mouth.say("It's ten, boss.")
    assert mouth.wait(5)
    assert offline == ["Your bank page is open."] and online == ["It's ten, boss."]


def test_speech_starts_while_the_voice_is_still_being_made(monkeypatch):
    import threading
    from ira import mouth as M
    more, played = threading.Event(), []

    class Stream(M.VoiceStream):
        def __init__(self, text):
            self.text = text

        def __iter__(self):
            yield "first"
            assert more.wait(3)
            yield "rest"

    class Player:
        def play_stream(self, pieces, rate):
            for piece in pieces:
                played.append(piece)
                more.set()          # only given once the first piece was played

        def stop(self):
            pass
    monkeypatch.setattr(M, "VoiceStream", Stream)
    m = M.Mouth(player=Player(), offline=object(), private=False)
    m.say("Hello there.")
    assert m.wait(5) and played == ["first", "rest"]


def test_when_the_online_voice_gives_nothing_the_offline_one_speaks(monkeypatch):
    from ira import mouth as M
    said = []

    class Broken(M.VoiceStream):
        def _fetch(self):
            self._pieces.put(RuntimeError("no internet"))

    class Player:
        def play_stream(self, pieces, rate):
            list(pieces)

        def stop(self):
            pass

    class Offline:
        def speak(self, text, stopped):
            said.append(text)

        def stop(self):
            pass
    monkeypatch.setattr(M, "VoiceStream", Broken)
    m = M.Mouth(player=Player(), offline=Offline(), private=False)
    m.say("Hello there.")
    assert m.wait(5) and said == ["Hello there."]


def test_no_sound_is_lost_or_doubled_between_pieces(monkeypatch):
    import numpy as np
    import faster_whisper.audio as fa
    from ira import mouth as M
    monkeypatch.setattr(fa, "decode_audio", lambda f, sampling_rate: np.arange(len(f.read()), dtype=np.float32))
    s = object.__new__(M.VoiceStream)
    import queue
    s._pieces = queue.Queue()
    given = s._give(b"x" * 5000, 0, s.TAIL)
    given = s._give(b"x" * 6000, given, s.TAIL)
    s._give(b"x" * 9000, given, 0)
    s._pieces.put(None)
    assert np.array_equal(np.concatenate(list(s)), np.arange(9000, dtype=np.float32))
