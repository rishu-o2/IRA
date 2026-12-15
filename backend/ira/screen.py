"""Read the screen with a local vision model: "IRA, what's on my screen?"

Like OpenUltron's read_screen (Apache 2.0, https://github.com/codeWithNitish01/OpenUltron): a
screenshot is taken only when the owner asks, shrunk, and sent to Ollama on this laptop
(http://127.0.0.1:11434). It never leaves the laptop: not to IRA-OS, not to Gemini.

Settings: ``IRA_VISION_MODEL`` (default ``qwen3-vl:2b-instruct``, which answers without "thinking" first), ``OLLAMA_HOST`` (default
``http://127.0.0.1:11434``) and ``IRA_SCREEN_TIMEOUT`` (seconds, default 120: without a
graphics card reading the image takes about 40 s).
"""
from __future__ import annotations

import base64
import io
import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable

MAX_SIDE = 1024  # pixels; enough to read text on a laptop screen, small enough for a CPU
DEFAULT_QUESTION = "Describe what is on this screen in two or three short sentences. Read out any important text."


class ScreenError(RuntimeError):
    pass


def screenshot_jpeg(grab: Callable[[], Any] | None = None) -> bytes:
    """The whole screen as a JPEG, longest side at most MAX_SIDE pixels."""
    if grab is None:
        from PIL import ImageGrab
        grab = lambda: ImageGrab.grab(all_screens=False)
    image = grab().convert("RGB")
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=75)
    return out.getvalue()


def _post(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def describe(question: str = "", jpeg: bytes | None = None, post: Callable[..., dict[str, Any]] = _post) -> str:
    """Ask the local vision model about the screen; returns its answer, short enough to speak."""
    host = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    if not host.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]")):
        raise ScreenError("Screen reading only uses a vision model on this laptop.")
    model = os.getenv("IRA_VISION_MODEL", "qwen3-vl:2b-instruct")
    prompt = (question.strip() or DEFAULT_QUESTION) + " Answer in plain spoken sentences, no lists or markdown, under 80 words."
    image = base64.b64encode(jpeg if jpeg is not None else screenshot_jpeg()).decode()
    body = {"model": model, "stream": False, "keep_alive": "10m",
            "messages": [{"role": "user", "content": prompt, "images": [image]}],
            "options": {"num_predict": 200, "temperature": 0.2}}
    try:
        answer = post(f"{host}/api/chat", body, float(os.getenv("IRA_SCREEN_TIMEOUT", "120")))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ScreenError(f"The vision model {model} isn't installed. Run: ollama pull {model}") from exc
        raise ScreenError("The local vision model failed.") from exc
    except (urllib.error.URLError, ConnectionError) as exc:
        raise ScreenError("Ollama isn't running, so I can't look at the screen.") from exc
    except TimeoutError as exc:
        raise ScreenError("Looking at the screen took too long.") from exc
    text = " ".join(str(answer.get("message", {}).get("content", "")).split())
    return text or "I couldn't make out anything on the screen."
