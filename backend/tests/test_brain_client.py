from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import pytest
websockets = pytest.importorskip("websockets")

from ira.brain_client import BrainAuthenticationError, BrainClient, BrainError
from ira.assistant import IRAAssistant
from ira.capabilities import ActionExecutor, CAPABILITIES, Capability


def run(coro):
    return asyncio.run(coro)


def test_real_success_frame_needs_no_type_and_sends_auth_and_device_payload():
    async def scenario():
        seen = {}

        async def handler(ws):
            headers = getattr(getattr(ws, "request", None), "headers", None) or getattr(ws, "request_headers", {})
            seen["authorization"] = headers.get("Authorization")
            seen["payload"] = json.loads(await ws.recv())
            # This is the IRA-OS success frame. It intentionally has no "type".
            await ws.send(json.dumps({"reply": "Hello", "actions": [], "remembered": []}))

        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            client = BrainClient(f"ws://127.0.0.1:{port}/v1/device", "secret-test-token", timeout=2,
                                 capabilities=["set_volume"])
            response = await client.request("hello")
        assert seen["authorization"] == "Bearer secret-test-token"
        assert seen["payload"] == {"text": "hello", "device_id": "windows-laptop", "capabilities": ["set_volume"]}
        assert response == {"reply": "Hello", "actions": [], "remembered": []}
        assert client.status == "connected"

    run(scenario())


def test_reconnects_after_dropped_websocket():
    async def scenario():
        attempts = 0

        async def handler(ws):
            nonlocal attempts
            attempts += 1
            await ws.recv()
            if attempts == 1:
                await ws.close()
                return
            await ws.send(json.dumps({"reply": "Reconnected", "actions": [], "remembered": []}))

        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            client = BrainClient(f"ws://127.0.0.1:{port}/v1/device", "token", timeout=3)
            response = await client.request("again")
        assert attempts >= 2
        assert response["reply"] == "Reconnected"

    run(scenario())


def test_error_frame_without_type_is_reported():
    async def scenario():
        async def handler(ws):
            await ws.recv()
            await ws.send(json.dumps({"error": "brain says no"}))

        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            client = BrainClient(f"ws://127.0.0.1:{port}/v1/device", "token", timeout=2)
            with pytest.raises(BrainError, match="brain says no"):
                await client.request("hello")

    run(scenario())


def test_malformed_frame_is_logged_ignored_and_next_reply_is_used(caplog):
    async def scenario():
        async def handler(ws):
            await ws.recv()
            await ws.send(json.dumps({"unexpected": "frame"}))
            await ws.send(json.dumps({"reply": "Recovered", "actions": [], "remembered": []}))

        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            client = BrainClient(f"ws://127.0.0.1:{port}/v1/device", "token", timeout=2)
            response = await client.request("hello")
        assert response["reply"] == "Recovered"

    with caplog.at_level(logging.WARNING, logger="ira.brain_client"):
        run(scenario())
    assert "Ignoring unknown or malformed" in caplog.text


def test_policy_close_is_auth_failure_without_reconnect_storm():
    async def scenario():
        attempts = 0

        async def handler(ws):
            nonlocal attempts
            attempts += 1
            await ws.recv()
            await ws.close(code=1008, reason="unauthorized")

        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            client = BrainClient(f"ws://127.0.0.1:{port}/v1/device", "wrong-token", timeout=3)
            with pytest.raises(BrainAuthenticationError, match="IRA_TOKEN is wrong"):
                await client.request("hello")
        assert attempts == 1
        assert client.status == "offline"

    run(scenario())


def test_device_end_to_end_reply_and_volume_action(monkeypatch):
    calls = []
    monkeypatch.setitem(CAPABILITIES, "set_volume", Capability(
        lambda level: calls.append(level) or f"Volume set to {level}%.",
        {"level": int}, {"level": (0, 100)},
    ))
    # IRA-OS isn't part of this repo and isn't reachable here; replay the supplied wire shape.
    frame = json.loads((Path(__file__).parent / "fixtures" / "ira_os_volume_reply.json").read_text(encoding="utf-8"))

    async def scenario():
        async def handler(ws):
            payload = json.loads(await ws.recv())
            assert payload["device_id"] == "windows-laptop"
            assert "set_volume" in payload["capabilities"]
            await ws.send(json.dumps(frame))

        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            client = BrainClient(f"ws://127.0.0.1:{port}/v1/device", "test-token", timeout=3,
                                 capabilities=list(CAPABILITIES))
            assistant = IRAAssistant(brain_client=client,
                                     action_executor=ActionExecutor("windows-laptop"))
            # IRAAssistant's public API is synchronous; run it outside this test event loop.
            response = await asyncio.to_thread(assistant.handle, "could you make the sound about 30 percent")
            assert response.text == "Setting the volume to 30 percent."
            assert calls == []
            results = assistant.execute_actions(response.actions)
            assert results == ["Volume set to 30%."]

    run(scenario())


def test_hear_posts_the_recording_and_returns_the_text(monkeypatch):
    import io
    import json as _json
    from ira import brain_client as bc
    seen = {}

    def fake_urlopen(request, timeout=0):
        seen.update(url=request.full_url, auth=request.headers["Authorization"], body=_json.loads(request.data))
        return io.BytesIO(_json.dumps({"text": "आज मौसम कैसा है?"}).encode("utf-8"))

    monkeypatch.setattr(bc, "urlopen", fake_urlopen)
    client = bc.BrainClient(url="ws://127.0.0.1:8765/v1/device", token="t" * 16, device_id="laptop")
    assert client.hear(b"RIFF....WAVE") == "आज मौसम कैसा है?"
    assert seen["url"] == "http://127.0.0.1:8765/v1/hear" and seen["auth"] == "Bearer " + "t" * 16
    assert seen["body"]["device_id"] == "laptop" and seen["body"]["audio"]

    def down(request, timeout=0):
        raise OSError("refused")

    monkeypatch.setattr(bc, "urlopen", down)
    assert client.hear(b"RIFF....WAVE") is None


def test_a_reply_keeps_its_voice_and_the_wish_to_keep_listening():
    from ira.brain_client import BrainClient
    frame = BrainClient._parse_frame({"reply": "Merci.", "actions": [], "voice": "fr-FR-YvetteNeural", "listen": True})
    assert frame["voice"] == "fr-FR-YvetteNeural" and frame["listen"] is True
    plain = BrainClient._parse_frame({"reply": "Hi", "listen": "yes", "voice": 3})
    assert "listen" not in plain and "voice" not in plain
