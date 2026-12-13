from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest

websockets = pytest.importorskip("websockets")

from ira.assistant import IRAAssistant
from ira.brain_client import BrainClient
from ira.capabilities import ActionExecutor, CAPABILITIES, Capability, brain_capabilities
from ira.device_link import DeviceLink


class FakeBrain:
    """A scripted IRA-OS on its own thread, so the link's blocking waits cannot stall it."""

    def __init__(self, handler, port=0):
        self.handler = handler
        self.requested_port = port
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.port = 0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        assert self.ready.wait(5)

    def _run(self):
        asyncio.set_event_loop(self.loop)

        async def main():
            def health(connection, request):
                # Like IRA-OS, answer plain GET /health so links can tell the brain is back.
                if request.path == "/health":
                    return connection.respond(200, "ok")
                return None

            self.server = await websockets.serve(self.handler, "127.0.0.1", self.requested_port, process_request=health)
            self.port = self.server.sockets[0].getsockname()[1]
            self.ready.set()
            await self.server.wait_closed()

        self.loop.run_until_complete(main())

    @property
    def url(self):
        return f"ws://127.0.0.1:{self.port}/v1/device"

    def stop(self):
        self.loop.call_soon_threadsafe(self.server.close)
        self.thread.join(5)


def until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def make_link(url, on_action=lambda frame: (True, "ok"), token="secret-test-token", **kwargs):
    return DeviceLink(url, token, "laptop", "Laptop", brain_capabilities(), on_action, max_backoff=0.2, **kwargs)


def test_hello_request_and_remote_action_round_trip():
    seen = {}

    async def handler(ws):
        headers = getattr(getattr(ws, "request", None), "headers", None) or getattr(ws, "request_headers", {})
        seen["auth"] = headers.get("Authorization")
        seen["hello"] = json.loads(await ws.recv())
        await ws.send(json.dumps({"type": "welcome", "device_id": "laptop", "devices": []}))
        request = json.loads(await ws.recv())
        seen["request"] = request
        # While a request is pending, the brain sends an action from another device.
        await ws.send(json.dumps({"type": "action", "id": "a1", "capability": "mute", "args": {},
                                  "requires_confirmation": False, "from_device": "phone"}))
        seen["result"] = json.loads(await ws.recv())
        await ws.send(json.dumps({"type": "reply", "id": request["id"], "reply": "Hi", "actions": [],
                                  "remembered": [], "dispatched": [], "confirmations": []}))
        await ws.wait_closed()

    brain = FakeBrain(handler)
    ran = []
    link = make_link(brain.url, on_action=lambda frame: (ran.append(frame["capability"]) or True, "Muted."))
    link.start()
    try:
        assert link.wait_connected(5)
        reply = asyncio.run(link.request("hello"))
    finally:
        link.stop()
        brain.stop()
    assert seen["auth"] == "Bearer secret-test-token"
    hello = seen["hello"]
    assert hello["type"] == "hello" and hello["device_id"] == "laptop" and hello["platform"] == "windows"
    volume = next(c for c in hello["capabilities"] if c["name"] == "set_volume")
    assert volume["args"] == {"level": {"type": "int", "min": 0, "max": 100}}
    assert seen["request"]["type"] == "request" and seen["request"]["text"] == "hello"
    assert ran == ["mute"]
    assert seen["result"] == {"type": "action_result", "id": "a1", "ok": True, "message": "Muted."}
    assert reply["reply"] == "Hi"


def test_brain_client_prefers_link_and_answers_confirmations():
    frames = []

    async def handler(ws):
        await ws.recv()
        await ws.send(json.dumps({"type": "welcome", "device_id": "laptop", "devices": []}))
        async for raw in ws:
            frame = json.loads(raw)
            frames.append(frame)
            if frame["type"] == "request":
                await ws.send(json.dumps({"type": "reply", "id": frame["id"], "reply": "Sure?", "actions": [],
                                          "remembered": [], "dispatched": [],
                                          "confirmations": [{"id": "c1", "device": "phone", "capability": "factory_reset", "args": {}}]}))
            elif frame["type"] == "confirm":
                await ws.send(json.dumps({"type": "confirm_result", "id": frame["id"], "status": "cancelled", "message": "Cancelled."}))

    brain = FakeBrain(handler)
    link = make_link(brain.url)
    client = BrainClient(brain.url, "secret-test-token", device_id="laptop", timeout=3, link=link)
    asked = []
    assistant = IRAAssistant(conversation=object(), brain_client=client,
                             action_executor=ActionExecutor("laptop", confirm=lambda label: asked.append(label) and False))
    link.start()
    try:
        assert link.wait_connected(5)
        response = assistant.handle("reset my phone")
        results = assistant.answer_confirmations(response.confirmations)
    finally:
        link.stop()
        brain.stop()
    assert response.text == "Sure?" and response.confirmations[0]["id"] == "c1"
    assert asked == ["factory_reset on phone"]
    assert frames[-1] == {"type": "confirm", "id": "c1", "approve": False}
    assert results == ["Cancelled factory_reset on phone."]


def test_link_reconnects_after_drop():
    connections = []

    async def handler(ws):
        connections.append(json.loads(await ws.recv()))
        await ws.send(json.dumps({"type": "welcome", "device_id": "laptop", "devices": []}))
        if len(connections) == 1:
            await ws.close()
            return
        await ws.wait_closed()

    brain = FakeBrain(handler)
    statuses = []
    link = make_link(brain.url)
    link.add_status_listener(statuses.append)
    link.start()
    try:
        assert until(lambda: len(connections) == 2 and link.connected)
    finally:
        link.stop()
        brain.stop()
    assert "reconnecting" in statuses and statuses[-1] == "offline"


def test_rejected_token_is_reported():
    async def handler(ws):
        await ws.close(code=1008)

    brain = FakeBrain(handler)
    link = make_link(brain.url, token="wrong-token-value")
    link.start()
    try:
        assert until(lambda: link.status == "unauthorized")
    finally:
        link.stop()
        brain.stop()


def test_remote_actions_are_validated_locally(monkeypatch):
    calls = []
    monkeypatch.setitem(CAPABILITIES, "set_volume",
                        Capability(lambda level: calls.append(level) or f"Volume {level}", {"level": int}, {"level": (0, 100)}))
    executor = ActionExecutor("laptop", confirm=lambda label: False)
    assert executor.execute_remote({"capability": "set_volume", "args": {"level": 30}}) == (True, "Volume 30")
    ok, message = executor.execute_remote({"capability": "set_volume", "args": {"level": 300}})
    assert not ok and "between" in message
    assert executor.execute_remote({"capability": "format_disk", "args": {}})[0] is False
    ok, message = executor.execute_remote({"capability": "set_volume", "args": {"level": 5}, "requires_confirmation": True})
    assert not ok and "Cancelled" in message
    assert calls == [30]
