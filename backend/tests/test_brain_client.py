from __future__ import annotations

import asyncio
import json
import logging

import pytest
websockets = pytest.importorskip("websockets")

from ira.brain_client import BrainAuthenticationError, BrainClient, BrainError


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
