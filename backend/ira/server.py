from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .agent_auth import HEADER as AGENT_KEY_HEADER, key_matches, load_or_create_key
from .assistant import IRAAssistant
from .screen import about_screen
from .face import FaceRecognitionError, detect_faces

# Only this laptop may talk to the agent. Other devices reach it through IRA-OS.
HOST = os.getenv("IRA_AGENT_HOST", "127.0.0.1")
PORT = int(os.getenv("IRA_AGENT_PORT", "8766"))
# Pages that may call the agent from a browser engine: the packaged Electron app
# (file://, sent as "null") and the Vite dev server. Requests still need the agent key.
ALLOWED_ORIGINS = {"null", "http://localhost:5173", "http://127.0.0.1:5173"}
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}", f"[::1]:{PORT}"}


import time
import secrets
import threading

class IRARequestHandler(BaseHTTPRequestHandler):
    assistant = IRAAssistant()
    pending_actions: dict[str, tuple[float, list[dict], list[dict]]] = {}
    pending_actions_lock = threading.Lock()
    agent_key: str | None = None
    voice = None  # VoiceSession while the always-on listener runs

    @classmethod
    def _key(cls) -> str:
        if cls.agent_key is None:
            cls.agent_key = load_or_create_key()
        return cls.agent_key

    def _host_allowed(self) -> bool:
        # Rejecting unknown Host headers stops DNS-rebinding pages posing as 127.0.0.1.
        return self.headers.get("Host", "") in ALLOWED_HOSTS

    def _discard_body(self) -> None:
        # Read what the client sent before refusing it; otherwise Windows may reset the
        # connection and the client sees "connection aborted" instead of the error.
        try:
            remaining = min(int(self.headers.get("Content-Length", "0") or 0), 1_000_000)
        except ValueError:
            remaining = 0
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 65536))
            if not chunk:
                break
            remaining -= len(chunk)

    def _authorized(self) -> bool:
        if not self._host_allowed() or not key_matches(self._key(), self.headers.get(AGENT_KEY_HEADER)):
            self._discard_body()
        if not self._host_allowed():
            self._send_json({"ok": False, "error": "Forbidden host"}, status=403)
            return False
        if not key_matches(self._key(), self.headers.get(AGENT_KEY_HEADER)):
            self._send_json({"ok": False, "error": "Unauthorized"}, status=401)
            return False
        return True

    def do_OPTIONS(self) -> None:
        if not self._host_allowed():
            self._send_empty(403)
            return
        self._send_empty(204)

    def do_GET(self) -> None:
        if self.path == "/health":
            if self._host_allowed():
                features = ["command", "voice", "face", "brain"] + (["wake_word"] if self.voice is not None else [])
                self._send_json({"ok": True, "name": "IRA", "features": features})
            else:
                self._send_json({"ok": False, "error": "Forbidden host"}, status=403)
            return
        if not self._authorized():
            return
        if self.path == "/status":
            self._send_json({"brain": self.assistant.brain_client.status})
            return

        if self.path == "/voice/levels":
            self._send_json(self.voice.levels() if self.voice is not None else {"speak": 0.0, "mic": 0.0})
            return

        if self.path == "/voice":
            if self.voice is None:
                self._send_json({"ok": True, "state": "off"})
            else:
                self._send_json({"ok": True, **self.voice.snapshot()})
            return

        if self.path == "/virtual_world":
            self._send_json({
                "ok": True,
                "virtual_world_state": self.assistant.virtual_world.get_status(),
                "modifications": self.assistant.recent_modifications,
            })
            return

        self._send_json({"ok": False, "error": "Not found"}, status=404)

    def do_POST(self) -> None:
        if not self._authorized():
            return
        t_req_start = time.perf_counter()
        print(f"[PERF] Request received: {self.path}")

        if self.path == "/command":
            self._handle_command()
            t_req_end = time.perf_counter()
            print(f"[PERF] Total HTTP request: {(t_req_end - t_req_start) * 1000:.0f} ms")
            return

        if self.path == "/face":
            self._handle_face()
            t_req_end = time.perf_counter()
            print(f"[PERF] Total HTTP request: {(t_req_end - t_req_start) * 1000:.0f} ms")
            return

        if self.path == "/listen":
            self._handle_listen()
            t_req_end = time.perf_counter()
            print(f"[PERF] Total HTTP request: {(t_req_end - t_req_start) * 1000:.0f} ms")
            return

        if self.path == "/execute":
            self._handle_execute()
            return

        if self.path in {"/speak", "/voice/wake", "/voice/stop", "/voice/listening", "/voice/id/learn",
                         "/voice/id/forget"}:
            self._handle_voice_control()
            return

        self._send_json({"ok": False, "error": "Not found"}, status=404)
        t_req_end = time.perf_counter()
        print(f"[PERF] Total HTTP request: {(t_req_end - t_req_start) * 1000:.0f} ms")

    def _handle_command(self) -> None:
        try:
            payload = self._read_json()
            message = str(payload.get("message", "")).strip()
            response = self.assistant.handle(message)
        except json.JSONDecodeError:
            self._send_json({"ok": False, "error": "Invalid JSON"}, status=400)
            return

        action_token = None
        if response.actions or response.confirmations:
            action_token = secrets.token_urlsafe(24)
            now = time.monotonic()
            with self.pending_actions_lock:
                type(self).pending_actions = {key: value for key, value in type(self).pending_actions.items() if now - value[0] < 60}
                type(self).pending_actions[action_token] = (now, response.actions, response.confirmations)
        self._send_json({
                "ok": response.handled,
                "text": response.text,
                "handled": response.handled,
                "action_token": action_token,
                "virtual_world_state": self.assistant.virtual_world.get_status(),
                "modifications": self.assistant.recent_modifications,
            })

    def _handle_execute(self) -> None:
        try:
            payload = self._read_json()
            token = payload.get("action_token")
        except (json.JSONDecodeError, AttributeError):
            self._send_json({"ok": False, "error": "Invalid JSON"}, status=400)
            return
        if not isinstance(token, str):
            self._send_json({"ok": False, "error": "Invalid action token"}, status=400)
            return
        with self.pending_actions_lock:
            pending = self.pending_actions.pop(token, None)
        if pending is None or time.monotonic() - pending[0] >= 60:
            self._send_json({"ok": False, "error": "Action token expired or already used"}, status=400)
            return
        results = self.assistant.execute_actions(pending[1]) + self.assistant.answer_confirmations(pending[2])
        self._send_json({"ok": True, "results": results, "private": about_screen(pending[1])})

    def _handle_face(self) -> None:
        try:
            payload = self._read_json()
            image = str(payload.get("image") or payload.get("image_base64") or "").strip()
            result = detect_faces(image)
        except json.JSONDecodeError:
            self._send_json({"ok": False, "error": "Invalid JSON"}, status=400)
            return
        except FaceRecognitionError as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=400)
            return

        self._send_json(
            {
                "ok": True,
                "recognized": result.recognized,
                "faces": result.faces,
                "message": result.message,
            }
        )

    def _handle_voice_control(self) -> None:
        try:
            payload = self._read_json() if int(self.headers.get("Content-Length", "0") or 0) else {}
        except (json.JSONDecodeError, ValueError):
            self._send_json({"ok": False, "error": "Invalid JSON"}, status=400)
            return
        voice = self.voice
        if voice is None:
            self._send_json({"ok": False, "error": "The always-on voice is off"}, status=409)
            return
        if self.path == "/speak":
            text = str(payload.get("text", "")).strip()[:4000]
            if text:
                voice.say(text, private=payload.get("private") is True)
        elif self.path == "/voice/wake":
            voice.ears.wake()
        elif self.path == "/voice/stop":
            voice.mouth.stop()
        elif self.path == "/voice/id/learn":
            voice.learn_voice()
        elif self.path == "/voice/id/forget":
            voice.forget_voice()
        else:
            voice.set_listening(payload.get("on") is not False)
        self._send_json({"ok": True, **voice.snapshot()})

    def _handle_listen(self) -> None:
        from .voice import listen_for_command
        try:
            text = listen_for_command()
            self._send_json({"ok": True, "text": text})
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, status=500)

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _read_json(self) -> dict[str, Any]:
        content_length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(content_length)
        return json.loads(raw_body.decode("utf-8"))

    def _send_empty(self, status: int) -> None:
        self.send_response(status)
        self._send_cors_headers()
        self.end_headers()

    def _send_json(self, body: dict[str, Any], status: int = 200) -> None:
        encoded = json.dumps(body).encode("utf-8")

        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _send_cors_headers(self) -> None:
        origin = self.headers.get("Origin")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", f"Content-Type, {AGENT_KEY_HEADER}")
            self.send_header("Vary", "Origin")


def start_device_link(assistant: IRAAssistant):
    """Keep this laptop connected to IRA-OS so other devices can control it."""
    from .capabilities import brain_capabilities
    from .device_link import DeviceLink
    client = assistant.brain_client
    if not client.token or os.getenv("IRA_PERSISTENT_LINK", "1") == "0":
        return None
    link = DeviceLink(client.urls, client.token, client.device_id,
                      os.getenv("IRA_DEVICE_NAME", "Windows laptop"), brain_capabilities(),
                      assistant.action_executor.execute_remote, platform="windows")
    # The desktop UI knows connected, reconnecting and offline.
    link.add_status_listener(lambda status: client._set_status(
        {"connecting": "reconnecting", "unauthorized": "offline"}.get(status, status)))
    client.link = link
    link.start()
    return link


def start_voice(assistant: IRAAssistant):
    """Start the always-on "IRA" listener and neural voice, unless IRA_WAKE_WORD=0."""
    if os.getenv("IRA_WAKE_WORD", "1") == "0":
        return None
    try:
        from .voice_loop import VoiceSession
        session = VoiceSession(assistant)
        session.start()
    except Exception as exc:  # no mic or audio libraries: the UI still works with typing
        print(f"Always-on voice is unavailable: {exc}")
        return None
    print('Always-on voice started: say "IRA" and then your command.')
    return session


def main() -> None:
    import logging
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("ira.ears").setLevel(logging.INFO)  # mic and wake-word status, no transcripts
    logging.getLogger("ira.wake_name").setLevel(logging.INFO)  # whether both listeners for the name are on
    # backend/.env holds IRA_TOKEN, IRA_BRAIN_URL and IRA_DEVICE_ID as well as the Gemini key; the
    # brain client reads them when it is created, so load the file first and build the assistant again.
    from .config import load_env_file
    load_env_file()
    IRARequestHandler.assistant = IRAAssistant()
    IRARequestHandler._key()
    server = ThreadingHTTPServer((HOST, PORT), IRARequestHandler)
    link = start_device_link(IRARequestHandler.assistant)
    IRARequestHandler.voice = start_voice(IRARequestHandler.assistant)
    
    print(f"IRA backend server listening on http://{HOST}:{PORT}")
    print("Frontend can use the unified backend routes: /health, /command, /face.")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nIRA backend server stopped.")
    finally:
        if link is not None:
            link.stop()
        if IRARequestHandler.voice is not None:
            IRARequestHandler.voice.stop()
        server.server_close()


if __name__ == "__main__":
    main()
