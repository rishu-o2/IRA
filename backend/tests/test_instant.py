from __future__ import annotations

from datetime import datetime

import pytest

from ira.capabilities import CAPABILITIES
from ira.instant import clean, instant_reply

NOW = datetime(2026, 12, 16, 0, 45)


def reply(text):
    return instant_reply(text, "windows-laptop", now=NOW)


def action(text):
    response = reply(text)
    assert response is not None, text
    assert len(response.actions) == 1 and response.actions[0]["device"] == "windows-laptop"
    return response.actions[0]["capability"], response.actions[0]["args"]


def test_filler_words_are_ignored():
    assert clean("Hey IRA, can you please open Chrome for me?") == "open chrome"
    assert clean("ok IRA what's the time now") == "what's the time"


@pytest.mark.parametrize("text", ["What's the time?", "what time is it", "IRA, tell me the time please", "time kya hai"])
def test_time_is_answered_locally(text):
    response = reply(text)
    assert response.text == "It's 12:45 AM." and response.actions == []


@pytest.mark.parametrize("text", ["What's the date today?", "what day is it", "today's date"])
def test_date_is_answered_locally(text):
    assert reply(text).text == "Today is Wednesday, 16 December 2026."


@pytest.mark.parametrize("text, expected", [
    ("set the volume to 40%", ("set_volume", {"level": 40})),
    ("volume 70 percent", ("set_volume", {"level": 70})),
    ("volume up", ("volume_up", {})),
    ("turn the volume down", ("volume_down", {})),
    ("louder please", ("volume_up", {})),
    ("mute", ("mute", {})),
    ("unmute the sound", ("unmute", {})),
    ("pause the music", ("media_play_pause", {})),
    ("play", ("media_play_pause", {})),
    ("next song", ("media_next", {})),
    ("previous track", ("media_previous", {})),
    ("brightness 30", ("set_brightness", {"level": 30})),
    ("lock my laptop", ("lock_screen", {})),
    ("how much battery is left", ("battery_status", {})),
    ("open Chrome", ("open_app", {"app_name": "chrome"})),
    ("launch file explorer", ("open_app", {"app_name": "file explorer"})),
    ("start the calculator app", ("open_app", {"app_name": "calculator"})),
])
def test_simple_requests_become_laptop_actions(text, expected):
    capability, args = action(text)
    assert (capability, args) == expected
    # the action passes the same checks as one from the brain
    assert CAPABILITIES[capability].validate(args) == args


@pytest.mark.parametrize("text", [
    "open Chrome and search for cats",   # compound: the brain handles it
    "open my email",                     # not an allowlisted app
    "open whatsapp",
    "play despacito on youtube",
    "set the volume to 400",             # out of range
    "what's the time in London",
    "tell me a joke",
    "lock the door",
    "",
])
def test_everything_else_goes_to_the_brain(text):
    assert reply(text) is None


def test_instant_commands_skip_the_brain():
    from ira.assistant import IRAAssistant

    class NoBrain:
        device_id = "windows-laptop"

        async def request(self, text):
            raise AssertionError("the brain should not be asked")

    assistant = IRAAssistant(brain_client=NoBrain())
    assert assistant.handle("what time is it").text.startswith("It's ")
    response = assistant.handle("volume up")
    assert response.actions == [{"device": "windows-laptop", "capability": "volume_up", "args": {}, "source": "local"}]
