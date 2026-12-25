"""Async client for the local IRA-OS device endpoint."""
from __future__ import annotations

import asyncio
import json
import inspect
import logging
import os
from typing import Any, Callable
from urllib.error import URLError
from urllib.request import Request, urlopen

try:
    import websockets
except ImportError:  # Dependency is declared in requirements; keeps unrelated offline tests importable.
    websockets = None

logger = logging.getLogger(__name__)


class BrainError(RuntimeError):
    pass


class BrainAuthenticationError(BrainError):
    pass


class BrainClient:
    def __init__(
        self,
        url: str | None = None,
        token: str | None = None,
        device_id: str | None = None,
        capabilities: list[str] | None = None,
        status_callback: Callable[[str], None] | None = None,
        timeout: float = 30.0,
        platform: str = "",
        link: Any = None,
    ) -> None:
        from .device_link import split_urls
        # Main brain first, then any standby brains: "ws://main/v1/device,ws://standby/v1/device".
        self.urls = split_urls(url or os.getenv("IRA_BRAIN_URL", "ws://127.0.0.1:8765/v1/device"))
        self.url = self.urls[0]
        self.last_url = self.url
        self.token = os.getenv("IRA_TOKEN", "") if token is None else token
        self.device_id = device_id or os.getenv("IRA_DEVICE_ID", "windows-laptop")
        self.capabilities = list(capabilities or [])
        self.platform = platform
        # A DeviceLink that stays connected; when it is up, requests go through it.
        self.link = link
        self.status_callback = status_callback
        self.timeout = timeout
        self.status = "offline"
        self._status_listeners: list[Callable[[str], None]] = []

    def add_status_listener(self, callback: Callable[[str], None]) -> None:
        self._status_listeners.append(callback)

    def _set_status(self, status: str) -> None:
        self.status = status
        callbacks = ([self.status_callback] if self.status_callback else []) + self._status_listeners
        for callback in callbacks:
            try:
                callback(status)
            except Exception:
                logger.debug("Brain status callback failed", exc_info=True)

    def did(self, capability: str, args: dict[str, Any]) -> None:
        """Something the owner asked for that was done here without the brain. Dropped when not connected."""
        if self.link is not None:
            self.link.did(capability, args)

    async def request(self, text: str) -> dict[str, Any]:
        if not self.token:
            self._set_status("offline")
            raise BrainError("IRA-OS is unavailable. I could not reach the assistant brain.")
        if self.link is not None and self.link.connected:
            try:
                frame = self._parse_frame(await self.link.request(text, **({"follow_up": True} if self.follow_up else {})))
                if frame is not None:
                    self._set_status("connected")
                    return frame
            except Exception as exc:
                logger.info("Persistent IRA-OS connection failed (%s); using a one-off request", type(exc).__name__)
        try:
            return await asyncio.wait_for(self._request_with_reconnect(text), timeout=self.timeout)
        except BrainAuthenticationError:
            raise
        except asyncio.TimeoutError as exc:
            self._set_status("offline")
            raise BrainError("IRA-OS is unavailable. I could not reach the assistant brain.") from exc

    async def _request_with_reconnect(self, text: str) -> dict[str, Any]:
        delay = 0.25
        deadline = asyncio.get_running_loop().time() + self.timeout
        last_error: Exception | None = None
        while asyncio.get_running_loop().time() < deadline:
            self._set_status("reconnecting" if last_error else "offline")
            for url in self.urls:
                self.last_url = url  # a confirmation must go back to the brain that asked for it
                try:
                    reply = await self._websocket_request(text, url)
                    self._set_status("connected")
                    return reply
                except BrainAuthenticationError:
                    self._set_status("offline")
                    raise
                except BrainError:
                    self._set_status("connected")
                    raise
                except Exception as exc:
                    last_error = exc
                    self._set_status("reconnecting")
                    try:
                        reply = await self._http_fallback(text, url)
                        self._set_status("connected")
                        return reply
                    except BrainError:
                        self._set_status("connected")
                        raise
                    except Exception as http_exc:
                        last_error = http_exc
            await asyncio.sleep(min(delay, max(0, deadline - asyncio.get_running_loop().time())))
            delay = min(delay * 2, 4.0)
        self._set_status("offline")
        raise BrainError("IRA-OS is unavailable. I could not reach the assistant brain.") from last_error

    # The next request was heard without IRA's name, after a question of IRA's (set by the voice session).
    follow_up = False

    def _payload(self, text: str) -> dict[str, Any]:
        payload = {"text": text, "device_id": self.device_id, "capabilities": self.capabilities}
        if self.follow_up:
            payload["follow_up"] = True
        if self.platform:
            payload["platform"] = self.platform
        return payload

    def hear(self, wav: bytes, timeout: float = 8.0) -> str | None:
        """What is said in a short WAV recording, Hindi or English, written down by the brain.

        The brain sends the recording to Gemini. None when the brain can't say (offline, an older
        brain, too slow): the caller then uses its own speech-to-text, which knows only English.
        """
        import base64
        if not self.token:
            return None
        for url in self.urls:
            endpoint = url.replace("wss://", "https://", 1).replace("ws://", "http://", 1).removesuffix("/v1/device") + "/v1/hear"
            body = json.dumps({"audio": base64.b64encode(wav).decode("ascii"), "device_id": self.device_id}).encode("utf-8")
            request = Request(endpoint, data=body, method="POST",
                              headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
            try:
                with urlopen(request, timeout=timeout) as response:
                    answer = json.loads(response.read().decode("utf-8"))
                if isinstance(answer.get("text"), str):
                    from .ears import Heard
                    heard = Heard(answer["text"])
                    heard.named = answer.get("named") if isinstance(answer.get("named"), bool) else None
                    return heard
            except (URLError, OSError, ValueError):
                continue
        return None

    async def confirm(self, confirmation_id: str, approve: bool) -> dict[str, Any]:
        """Answer a confirmation IRA-OS asked for (a risky action on another device)."""
        if self.link is not None and self.link.connected:
            return await self.link.confirm(confirmation_id, approve)
        endpoint = self.last_url.replace("wss://", "https://", 1).replace("ws://", "http://", 1)
        endpoint = endpoint.removesuffix("/v1/device") + "/v1/confirm"
        body = {"id": confirmation_id, "approve": approve, "device_id": self.device_id}

        def post() -> dict[str, Any]:
            request = Request(endpoint, data=json.dumps(body).encode("utf-8"), method="POST",
                              headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
            with urlopen(request, timeout=min(self.timeout, 20)) as response:
                return json.loads(response.read().decode("utf-8"))

        try:
            return await asyncio.to_thread(post)
        except (URLError, OSError, ValueError) as exc:
            raise BrainError("IRA-OS is unavailable. I could not send the confirmation.") from exc

    async def _websocket_request(self, text: str, url: str | None = None) -> dict[str, Any]:
        if websockets is None:
            raise RuntimeError("The websockets package is not installed")
        headers = {"Authorization": f"Bearer {self.token}"}
        try:
            header_parameter = "additional_headers" if "additional_headers" in inspect.signature(websockets.connect).parameters else "extra_headers"
            connection = websockets.connect(url or self.url, open_timeout=3, **{header_parameter: headers})
            async with connection as ws:
                await ws.send(json.dumps(self._payload(text)))
                while True:
                    raw_frame = await asyncio.wait_for(ws.recv(), timeout=self.timeout)
                    try:
                        frame = json.loads(raw_frame)
                    except (json.JSONDecodeError, TypeError):
                        logger.warning("Ignoring malformed IRA-OS WebSocket frame (invalid JSON)")
                        continue
                    parsed = self._parse_frame(frame)
                    if parsed is not None:
                        return parsed
        except Exception as exc:
            close_code = getattr(getattr(exc, "rcvd", None), "code", None)
            response_status = getattr(getattr(exc, "response", None), "status_code", None)
            response_status = response_status or getattr(exc, "status_code", None)
            if close_code == 1008 or response_status in {401, 403}:
                raise BrainAuthenticationError(
                    "IRA-OS authentication failed. IRA_TOKEN is wrong or was rejected; check the device token."
                ) from exc
            raise

    async def _http_fallback(self, text: str, url: str | None = None) -> dict[str, Any]:
        endpoint = (url or self.url).replace("wss://", "https://", 1).replace("ws://", "http://", 1)
        endpoint = endpoint.removesuffix("/v1/device") + "/v1/chat"

        def post() -> dict[str, Any]:
            request = Request(
                endpoint,
                data=json.dumps(self._payload(text)).encode("utf-8"),
                headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=min(self.timeout, 5)) as response:
                return json.loads(response.read().decode("utf-8"))

        try:
            frame = await asyncio.to_thread(post)
        except (URLError, OSError, ValueError) as exc:
            raise ConnectionError("IRA-OS HTTP fallback unavailable") from exc
        return self._parse_frame(frame)

    @staticmethod
    def _parse_frame(frame: Any) -> dict[str, Any] | None:
        if not isinstance(frame, dict):
            logger.warning("Ignoring malformed IRA-OS WebSocket frame (expected an object)")
            return None
        if "error" in frame:
            if isinstance(frame["error"], str) and frame["error"]:
                raise BrainError(frame["error"])
            logger.warning("Ignoring malformed IRA-OS error frame")
            return None
        if not isinstance(frame.get("reply"), str):
            logger.warning("Ignoring unknown or malformed IRA-OS WebSocket frame")
            return None
        actions = frame.get("actions", [])
        if not isinstance(actions, list):
            logger.warning("Ignoring malformed IRA-OS reply frame (actions must be a list)")
            return None
        remembered = frame.get("remembered", [])
        if not isinstance(remembered, list):
            logger.warning("Ignoring malformed IRA-OS reply frame (remembered must be a list)")
            return None
        parsed = {"reply": frame["reply"], "actions": actions, "remembered": remembered}
        # A translation names its voice, and interpreter mode asks to keep listening.
        if isinstance(frame.get("voice"), str):
            parsed["voice"] = frame["voice"]
        if frame.get("listen") is True:
            parsed["listen"] = True
        if frame.get("talk") is True:
            parsed["talk"] = True
        for key in ("dispatched", "confirmations"):
            value = frame.get(key)
            if isinstance(value, list):
                parsed[key] = [item for item in value if isinstance(item, dict)]
        return parsed
