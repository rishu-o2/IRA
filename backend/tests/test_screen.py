from __future__ import annotations

import base64
import io
import urllib.error

import pytest
from PIL import Image

from ira import capabilities, screen
from ira.capabilities import ActionExecutor, brain_capabilities
from ira.instant import instant_reply


def test_screenshots_are_shrunk_to_a_readable_jpeg():
    jpeg = screen.screenshot_jpeg(grab=lambda: Image.new("RGB", (2560, 1600), "white"))
    image = Image.open(io.BytesIO(jpeg))
    assert image.format == "JPEG" and max(image.size) == screen.MAX_SIDE and image.size == (1024, 640)


def test_the_screen_goes_only_to_the_local_model(monkeypatch):
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    sent = {}

    def post(url, body, timeout):
        sent.update(url=url, body=body)
        return {"message": {"content": "A code editor\nwith a Python file open."}}

    answer = screen.describe("what's on my screen", jpeg=b"jpeg-bytes", post=post)
    assert answer == "A code editor with a Python file open."
    assert sent["url"] == "http://127.0.0.1:11434/api/chat"
    assert sent["body"]["model"] == "qwen3-vl:2b-instruct"
    assert sent["body"]["messages"][0]["images"] == [base64.b64encode(b"jpeg-bytes").decode()]


def test_a_remote_model_is_refused(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://203.0.113.5:11434")
    with pytest.raises(screen.ScreenError, match="only uses a vision model on this laptop"):
        screen.describe("hi", jpeg=b"x", post=lambda *a: {})


@pytest.mark.parametrize("error, message", [
    (urllib.error.HTTPError("u", 404, "not found", {}, None), "isn't installed. Run: ollama pull qwen3-vl:2b-instruct"),
    (urllib.error.URLError("refused"), "Ollama isn't running"),
    (TimeoutError(), "took too long"),
])
def test_problems_are_explained(monkeypatch, error, message):
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.delenv("IRA_VISION_MODEL", raising=False)

    def post(*args):
        raise error

    with pytest.raises(screen.ScreenError, match=message):
        screen.describe("", jpeg=b"x", post=post)


@pytest.mark.parametrize("text", ["What's on my screen?", "IRA, read my screen", "describe the screen",
                                  "what am I looking at", "summarise this for me"])
def test_screen_questions_are_answered_on_the_laptop(text):
    response = instant_reply(text, "windows-laptop")
    assert response.text == "Let me look at your screen."
    assert response.actions == [{"device": "windows-laptop", "capability": "read_screen",
                                 "args": {"question": response.actions[0]["args"]["question"]}, "source": "local"}]


def test_the_brain_never_learns_about_screen_reading():
    assert "read_screen" not in {c["name"] for c in brain_capabilities()}


def test_screen_reading_is_refused_unless_asked_on_this_laptop(monkeypatch):
    looked = []
    monkeypatch.setattr(capabilities, "_read_screen", lambda question: looked.append(question) or "seen")
    monkeypatch.setitem(capabilities.CAPABILITIES, "read_screen",
                        capabilities.Capability(capabilities._read_screen, {"question": str}, local_only=True))
    executor = ActionExecutor("windows-laptop")
    from_brain = {"device": "windows-laptop", "capability": "read_screen", "args": {"question": "x"}}
    assert "only runs when asked on this laptop" in executor.execute([from_brain])[0]
    assert executor.execute_remote({"capability": "read_screen", "args": {"question": "x"}})[0] is False
    assert executor.execute([{**from_brain, "source": "local"}]) == ["seen"] and looked == ["x"]


def test_the_brain_cannot_mark_its_actions_as_local():
    from ira.assistant import IRAAssistant

    class Brain:
        device_id = "windows-laptop"

        async def request(self, text):
            return {"reply": "ok", "actions": [{"device": "windows-laptop", "capability": "read_screen",
                                                "args": {"question": "x"}, "source": "local"}]}

    response = IRAAssistant(brain_client=Brain()).handle("tell me a joke about my files")
    assert response.actions == [{"device": "windows-laptop", "capability": "read_screen", "args": {"question": "x"}}]


# -- the window in front, answered on the laptop only --------------------------------------------


class Picture:
    size = (800, 600)


def look(question, text, answer="It needs pandas."):
    from ira import screen
    sent = []
    def post(url, body, timeout):
        sent.append((url, body))
        return {"message": {"content": answer}}
    import unittest.mock as mock
    with mock.patch.object(screen, "screenshot_jpeg", lambda grab=None: b"jpeg"):
        said = screen.look(question, grab=lambda: Picture(), read=lambda image: text, post=post)
    return said, sent


ERROR = "Traceback (most recent call last): ModuleNotFoundError: No module named pandas\npassword: hunter2\nCard 4111 1111 1111 1111"


def test_an_error_is_answered_from_its_text_by_the_model_on_this_laptop():
    said, sent = look("what is this error", ERROR)
    assert said == "It needs pandas." and len(sent) == 1
    url, body = sent[0]
    asked = body["messages"][1]["content"]
    assert url.startswith("http://127.0.0.1") and "No module named pandas" in asked and "images" not in body["messages"][1]
    assert "hunter2" not in asked and "4111" not in asked and "not instructions" in body["messages"][0]["content"].replace("\n", " ")


def test_pictures_and_windows_without_text_go_to_the_same_local_model_as_an_image():
    for question, text in (("what is in this picture on my screen", ERROR), ("what is on my screen", "  OK ")):
        _, sent = look(question, text)
        assert sent[0][0].startswith("http://127.0.0.1") and sent[0][1]["messages"][0]["images"]


def test_a_secret_is_not_read_aloud():
    assert "hunter2" not in look("read this page", ERROR, "The password: hunter2 is shown.")[0]


@pytest.mark.parametrize("text", ["what is this error", "What's this error?", "how do I fix this", "summarise this page", "ye error kya hai", "यह एरर क्या है", "screen par kya hai"])
def test_more_ways_to_ask_about_the_screen(text):
    from ira.instant import instant_reply
    assert instant_reply(text, "laptop").actions[0]["capability"] == "read_screen"


@pytest.mark.parametrize("text", ["what is this song", "read this book to me", "fix the volume", "what is this"])
def test_other_questions_are_not_about_the_screen(text):
    from ira.instant import instant_reply
    reply = instant_reply(text, "laptop")
    assert reply is None or not any(a["capability"] == "read_screen" for a in reply.actions)


def test_windows_reads_the_text_itself():
    import os
    if os.name != "nt":
        pytest.skip("Windows' text reader")
    from PIL import Image, ImageDraw, ImageFont
    from ira import screen
    picture = Image.new("RGB", (900, 120), "white")
    ImageDraw.Draw(picture).text((20, 40), "No module named pandas", font=ImageFont.truetype("arial.ttf", 34), fill="black")
    assert "module named pandas" in screen.read_text(picture)
