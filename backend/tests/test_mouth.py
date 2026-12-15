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
    mouth = Mouth(synth=numbered_synth, player=player, offline=FakeOffline(), private=False)
    mouth.say("Sentence 1. Sentence 2. Sentence 3.")
    assert mouth.wait(5)
    assert player.played == [0.1, 0.2, 0.3]
    assert not mouth.speaking and mouth.last_spoke > 0
    assert [text for _, text in mouth.said] == ["Sentence 1.", "Sentence 2.", "Sentence 3."]


def test_stop_drops_the_rest_of_the_reply():
    hold = threading.Event()
    player = FakePlayer(hold=hold)
    mouth = Mouth(synth=numbered_synth, player=player, offline=FakeOffline(), private=False)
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
    mouth = Mouth(synth=no_internet, player=FakePlayer(), offline=offline, private=False)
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
