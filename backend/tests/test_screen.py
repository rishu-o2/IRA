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
