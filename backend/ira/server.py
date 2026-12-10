from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .assistant import IRAAssistant
from .face import FaceRecognitionError, detect_faces

HOST = "0.0.0.0"
PORT = int(os.getenv("IRA_AGENT_PORT", "8766"))


import time
import secrets
import threading

class IRARequestHandler(BaseHTTPRequestHandler):
    assistant = IRAAssistant()
    pending_actions: dict[str, tuple[float, list[dict]]] = {}
    pending_actions_lock = threading.Lock()

    def do_OPTIONS(self) -> None:
        self._send_empty(204)

    def do_GET(self) -> None:
        if self.path == "/status":
            self._send_json({"brain": self.assistant.brain_client.status})
            return
        if self.path == "/health":
            self._send_json({"ok": True, "name": "IRA", "features": ["command", "voice", "face", "brain"]})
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
        if response.actions:
            action_token = secrets.token_urlsafe(24)
            now = time.monotonic()
            with self.pending_actions_lock:
                type(self).pending_actions = {key: value for key, value in type(self).pending_actions.items() if now - value[0] < 60}
                type(self).pending_actions[action_token] = (now, response.actions)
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
        results = self.assistant.execute_actions(pending[1])
        self._send_json({"ok": True, "results": results})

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
        origin = self.headers.get("Origin", "*")
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Credentials", "true")


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), IRARequestHandler)
    
    # Get local IP for network access
    local_ip = HOST if HOST != "0.0.0.0" else "127.0.0.1"
    try:
        import socket
        # Get the actual local network IP
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        local_ip = s.getsockname()[0]
        s.close()
    except Exception:
        pass
    
    print(f"IRA backend server listening on http://{HOST}:{PORT}")
    print(f"Network accessible at: http://{local_ip}:{PORT}")
    print("Frontend can use the unified backend routes: /health, /command, /face.")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nIRA backend server stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
