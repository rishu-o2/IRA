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


class FakeVoice:
    def __init__(self):
        self.spoken, self.wakes, self.stops, self.listening = [], 0, 0, True
        self.private = []
        self.ears = self
        self.mouth = self

    def say(self, text, private=False):
        self.spoken.append(text)
        if private:
            self.private.append(text)

    def wake(self):
        self.wakes += 1

    def stop(self):
        self.stops += 1

    def set_listening(self, on):
        self.listening = on

    def learn_voice(self):
        self.learning = True
        return True

    def forget_voice(self):
        self.forgot = True
        return True

    def snapshot(self):
        return {"state": "idle", "heard": "", "reply": "", "listening": self.listening}


def test_voice_reports_off_when_the_listener_is_not_running(running):
    port, key, _ = running
    status, _, body = call(port, "GET", "/voice", headers={"X-IRA-Agent-Key": key})
    assert status == 200 and json.loads(body)["state"] == "off"
    status, _, _ = call(port, "POST", "/speak", headers={"X-IRA-Agent-Key": key}, body={"text": "hi"})
    assert status == 409


def test_voice_routes_control_the_listener(running, monkeypatch):
    port, key, _ = running
    voice = FakeVoice()
    monkeypatch.setattr(agent_server.IRARequestHandler, "voice", voice)
    headers = {"X-IRA-Agent-Key": key}
    assert json.loads(call(port, "GET", "/voice", headers=headers)[2])["state"] == "idle"
    call(port, "POST", "/speak", headers=headers, body={"text": "Hello there."})
    call(port, "POST", "/voice/wake", headers=headers, body={})
    call(port, "POST", "/voice/stop", headers=headers)
    status, _, body = call(port, "POST", "/voice/listening", headers=headers, body={"on": False})
    assert status == 200 and json.loads(body)["listening"] is False
    assert voice.spoken == ["Hello there."] and voice.wakes == 1 and voice.stops == 1
    call(port, "POST", "/voice/id/learn", headers=headers)
    call(port, "POST", "/voice/id/forget", headers=headers)
    assert voice.learning and voice.forgot
    assert b"wake_word" in call(port, "GET", "/health")[2]


def test_voice_routes_need_the_agent_key(running, monkeypatch):
    port, _, _ = running
    voice = FakeVoice()
    monkeypatch.setattr(agent_server.IRARequestHandler, "voice", voice)
    assert call(port, "GET", "/voice")[0] == 401
    assert call(port, "POST", "/speak", body={"text": "pwned"})[0] == 401
    assert voice.spoken == []


def test_voice_levels_are_reported_fast(running, monkeypatch):
    port, key, _ = running
    voice = FakeVoice()
    voice.levels = lambda: {"speak": 0.4, "mic": 0.1}
    monkeypatch.setattr(agent_server.IRARequestHandler, "voice", voice)
    status, _, body = call(port, "GET", "/voice/levels", headers={"X-IRA-Agent-Key": key})
    assert status == 200 and json.loads(body) == {"speak": 0.4, "mic": 0.1}
    assert call(port, "GET", "/voice/levels")[0] == 401


def test_a_typed_screen_question_is_answered_in_the_offline_voice(running, monkeypatch):
    port, key, fake = running
    voice, headers = FakeVoice(), {"X-IRA-Agent-Key": key}
    monkeypatch.setattr(agent_server.IRARequestHandler, "voice", voice)
    fake.answer_confirmations = lambda confirmations: []
    fake.execute_actions = lambda actions: ["Your bank page is open."]
    for capability, private in (("read_screen", True), ("battery_status", False)):
        fake.handle = lambda message, c=capability: AssistantResponse("Let me look.", actions=[{"device": "laptop", "capability": c, "args": {}}])
        token = json.loads(call(port, "POST", "/command", headers, {"message": "x"})[2])["action_token"]
        done = json.loads(call(port, "POST", "/execute", headers, {"action_token": token})[2])
        assert done["private"] is private
        call(port, "POST", "/speak", headers, {"text": done["results"][0], "private": done["private"]})
    assert voice.private == ["Your bank page is open."] and len(voice.spoken) == 2
