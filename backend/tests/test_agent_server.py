from __future__ import annotations

import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from ira import server as agent_server
from ira.agent_auth import load_or_create_key
from ira.assistant import AssistantResponse


class FakeAssistant:
    class _World:
        def get_status(self):
            return {}

    def __init__(self):
        self.messages = []
        self.virtual_world = self._World()
        self.recent_modifications = []

    def handle(self, message):
        self.messages.append(message)
        return AssistantResponse("ok")


@pytest.fixture
def running(tmp_path, monkeypatch):
    key = load_or_create_key(tmp_path / "agent.key")
    fake = FakeAssistant()
    monkeypatch.setattr(agent_server.IRARequestHandler, "assistant", fake)
    monkeypatch.setattr(agent_server.IRARequestHandler, "agent_key", key)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), agent_server.IRARequestHandler)
    port = httpd.server_address[1]
    monkeypatch.setattr(agent_server, "ALLOWED_HOSTS", {f"127.0.0.1:{port}", f"localhost:{port}"})
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield port, key, fake
    httpd.shutdown()
    httpd.server_close()


def call(port, method, path, headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    data = json.dumps(body).encode() if body is not None else None
    conn.request(method, path, body=data, headers={"Content-Type": "application/json", **(headers or {})})
    response = conn.getresponse()
    payload = response.read()
    conn.close()
    return response.status, dict(response.getheaders()), payload


def test_key_file_is_created_once_and_reused(tmp_path):
    first = load_or_create_key(tmp_path / "IRA" / "agent.key")
    assert len(first) >= 32 and load_or_create_key(tmp_path / "IRA" / "agent.key") == first


def test_command_requires_the_agent_key(running):
    port, key, fake = running
    status, _, _ = call(port, "POST", "/command", body={"message": "lock my phone"})
    assert status == 401
    status, _, _ = call(port, "POST", "/command", {"X-IRA-Agent-Key": "wrong"}, {"message": "lock my phone"})
    assert status == 401
    status, _, _ = call(port, "POST", "/execute", body={"action_token": "x"})
    assert status == 401
    assert call(port, "GET", "/status")[0] == 401
    assert fake.messages == []
    status, _, payload = call(port, "POST", "/command", {"X-IRA-Agent-Key": key}, {"message": "hello"})
    assert status == 200 and json.loads(payload)["text"] == "ok" and fake.messages == ["hello"]


def test_unknown_host_is_rejected_even_with_key(running):
    port, key, fake = running
    status, _, _ = call(port, "POST", "/command", {"X-IRA-Agent-Key": key, "Host": "evil.example:80"}, {"message": "hi"})
    assert status == 403 and fake.messages == []
    assert call(port, "GET", "/health", {"Host": "evil.example"})[0] == 403


def test_cors_only_for_the_desktop_app(running):
    port, _, _ = running
    _, headers, _ = call(port, "OPTIONS", "/command", {"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in headers
    _, headers, _ = call(port, "OPTIONS", "/command", {"Origin": "null"})
    assert headers["Access-Control-Allow-Origin"] == "null"
    assert "X-IRA-Agent-Key" in headers["Access-Control-Allow-Headers"]
    assert "Access-Control-Allow-Credentials" not in headers


def test_health_stays_public_on_localhost(running):
    port, _, _ = running
    status, _, payload = call(port, "GET", "/health")
    assert status == 200 and json.loads(payload)["ok"] is True


def test_server_listens_on_loopback_by_default():
    assert agent_server.HOST == "127.0.0.1"
