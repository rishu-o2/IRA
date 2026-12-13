from __future__ import annotations

import asyncio
import json
import socket

import pytest

websockets = pytest.importorskip("websockets")

from ira.brain_client import BrainClient
from ira.device_link import DeviceLink, split_urls
from tests.test_device_link import FakeBrain, until


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def brain_handler(name, seen):
    async def handler(ws):
        hello = json.loads(await ws.recv())
        seen.append(name)
        if "text" in hello:  # one-off (version 1) request: no hello, just the request
            await ws.send(json.dumps({"reply": f"from {name}", "actions": [], "remembered": []}))
            return
        await ws.send(json.dumps({"type": "welcome", "device_id": hello["device_id"], "devices": []}))
        async for raw in ws:
            frame = json.loads(raw)
            if frame.get("type") == "request":
                await ws.send(json.dumps({"type": "reply", "id": frame["id"], "reply": f"from {name}",
                                          "actions": [], "remembered": []}))
            elif "text" in frame:  # one-off (version 1) request
                await ws.send(json.dumps({"reply": f"from {name}", "actions": [], "remembered": []}))
    return handler


def test_split_urls():
    assert split_urls(" ws://a/v1/device, ws://b/v1/device ,") == ["ws://a/v1/device", "ws://b/v1/device"]
    with pytest.raises(ValueError):
        split_urls(" , ")


def test_link_uses_standby_while_main_is_down_and_returns_when_it_is_back():
    seen = []
    main_port = free_port()
    main_url = f"ws://127.0.0.1:{main_port}/v1/device"
    standby = FakeBrain(brain_handler("standby", seen))
    link = DeviceLink([main_url, standby.url], "secret-test-token", "laptop", "Laptop", [],
                      lambda frame: (True, "ok"), max_backoff=0.2, primary_check=0.3)
    link.start()
    main = None
    try:
        assert until(lambda: link.connected and link.active_url == standby.url)
        assert asyncio.run(link.request("hi"))["reply"] == "from standby"
        main = FakeBrain(brain_handler("main", seen), port=main_port)
        assert until(lambda: link.connected and link.active_url == main_url, timeout=10)
        assert asyncio.run(link.request("hi"))["reply"] == "from main"
    finally:
        link.stop()
        standby.stop()
        if main:
            main.stop()
    assert seen[0] == "standby" and seen[-1] == "main"


def test_link_moves_to_standby_when_main_drops():
    seen = []
    main = FakeBrain(brain_handler("main", seen))
    standby = FakeBrain(brain_handler("standby", seen))
    link = DeviceLink([main.url, standby.url], "secret-test-token", "laptop", "Laptop", [],
                      lambda frame: (True, "ok"), max_backoff=0.2, primary_check=60)
    link.start()
    try:
        assert until(lambda: link.active_url == main.url)
        main.stop()
        assert until(lambda: link.connected and link.active_url == standby.url, timeout=10)
    finally:
        link.stop()
        standby.stop()


def test_one_off_requests_fall_back_to_the_standby():
    seen = []
    standby = FakeBrain(brain_handler("standby", seen))
    dead = f"ws://127.0.0.1:{free_port()}/v1/device"
    client = BrainClient(f"{dead},{standby.url}", "secret-test-token", timeout=10)
    try:
        assert asyncio.run(client.request("hi"))["reply"] == "from standby"
        assert client.last_url == standby.url
    finally:
        standby.stop()
