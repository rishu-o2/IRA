"""A connection to IRA-OS that stays open (device protocol version 2).

While connected, this laptop appears in the brain's device list, so commands
spoken on other devices (for example "lock my laptop" said to the phone) reach
it. The connection runs on its own thread and event loop, reconnects with
backoff, and runs incoming actions through ``on_action`` in a worker thread.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import secrets
import threading
import time
import urllib.request
from typing import Any, Callable

try:
    import websockets
except ImportError:  # Declared in requirements; keeps unrelated tests importable.
    websockets = None

logger = logging.getLogger(__name__)

ActionHandler = Callable[[dict[str, Any]], "tuple[bool, str]"]


def split_urls(value: str | list[str]) -> list[str]:
    """``IRA_BRAIN_URL`` may list several brains, main first: ``ws://phone...,ws://laptop...``."""
    items = value.split(",") if isinstance(value, str) else list(value)
    urls = [u.strip() for u in items if u and u.strip()]
    if not urls:
        raise ValueError("No IRA-OS address configured")
    return urls


def health_url(url: str) -> str:
    return url.replace("wss://", "https://", 1).replace("ws://", "http://", 1).removesuffix("/v1/device") + "/health"


class LinkError(RuntimeError):
    pass


class LinkUnavailable(LinkError):
    """Not connected right now; callers may fall back to one-shot requests."""


class LinkAuthError(LinkError):
    pass


def _connect(url: str, token: str):
    headers = {"Authorization": f"Bearer {token}"}
    name = "additional_headers" if "additional_headers" in inspect.signature(websockets.connect).parameters else "extra_headers"
    return websockets.connect(url, open_timeout=5, ping_interval=20, ping_timeout=20, **{name: headers})


class DeviceLink:
    def __init__(self, url: str | list[str], token: str, device_id: str, name: str, capabilities: list[dict[str, Any]],
                 on_action: ActionHandler, platform: str = "windows", request_timeout: float = 30.0,
                 max_backoff: float = 30.0, primary_check: float = 300.0) -> None:
        # The first address is the main brain; later ones are standbys used while it is unreachable.
        self.urls = split_urls(url)
        self.url = self.urls[0]
        self.active_url: str | None = None
        self.primary_check = primary_check
        self.token, self.device_id, self.name = token, device_id, name
        self.capabilities, self.on_action, self.platform = capabilities, on_action, platform
        self.request_timeout, self.max_backoff = request_timeout, max_backoff
        self.status = "offline"
        self.devices: list[dict[str, Any]] = []
        self._listeners: list[Callable[[str], None]] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ws: Any = None
        self._pending: dict[str, asyncio.Future] = {}
        self._stopping = False
        self._ready = threading.Event()

    # ----- lifecycle -------------------------------------------------------
    def add_status_listener(self, callback: Callable[[str], None]) -> None:
        self._listeners.append(callback)

    def start(self) -> None:
        if self._thread is not None:
            return
        if websockets is None:
            raise LinkError("The websockets package is not installed")
        self._thread = threading.Thread(target=self._run, name="ira-device-link", daemon=True)
        self._thread.start()
        self._ready.wait(5)

    def stop(self) -> None:
        self._stopping = True
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._close()))
        if self._thread is not None:
            self._thread.join(5)

    def wait_connected(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while not self.connected and time.monotonic() < deadline:
            time.sleep(0.05)
        return self.connected

    @property
    def connected(self) -> bool:
        return self.status == "connected" and self._ws is not None

    # ----- calls from other threads / event loops --------------------------
    async def request(self, text: str, follow_up: bool = False) -> dict[str, Any]:
        """Send what the owner said and return the brain's reply frame. ``follow_up``: IRA's name wasn't said."""
        return await self._call(self._send_and_wait, {"type": "request", "text": text, **({"follow_up": True} if follow_up else {})})

    def did(self, capability: str, args: dict[str, Any]) -> None:
        """Tell the brain about a request that was done here without it (for noticing habits). Never waits or fails."""
        if self.connected and self._loop is not None:
            sent = asyncio.run_coroutine_threadsafe(self._send({"type": "did", "capability": capability, "args": args}), self._loop)
            sent.add_done_callback(lambda f: f.cancelled() or f.exception())

    async def confirm(self, confirmation_id: str, approve: bool) -> dict[str, Any]:
        return await self._call(self._send_and_wait, {"type": "confirm", "id": confirmation_id, "approve": approve},
                                confirmation_id)

    async def _call(self, func: Callable[..., Any], *args: Any) -> dict[str, Any]:
        if not self.connected or self._loop is None:
            raise LinkUnavailable("Not connected to IRA-OS")
        future = asyncio.run_coroutine_threadsafe(func(*args), self._loop)
        return await asyncio.wrap_future(future)

    # ----- inside the link's own loop --------------------------------------
    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        try:
            self._loop.run_until_complete(self._main())
        finally:
            self._loop.close()

    def _set_status(self, status: str) -> None:
        if status == self.status:
            return
        self.status = status
        for callback in list(self._listeners):
            try:
                callback(status)
            except Exception:
                logger.debug("Link status callback failed", exc_info=True)

    async def _close(self) -> None:
        if self._ws is not None:
            await self._ws.close()

    async def _main(self) -> None:
        backoff = 1.0
        index = 0
        while not self._stopping:
            self._set_status("reconnecting" if self.status != "offline" else "connecting")
            url = self.urls[index]
            back_to_main = False
            try:
                async with _connect(url, self.token) as ws:
                    await ws.send(json.dumps({"type": "hello", "device_id": self.device_id, "name": self.name,
                                              "platform": self.platform, "capabilities": self.capabilities}))
                    welcome = json.loads(await asyncio.wait_for(ws.recv(), 10))
                    if not isinstance(welcome, dict) or welcome.get("type") != "welcome":
                        raise LinkError(f"Unexpected handshake reply: {str(welcome)[:200]}")
                    self.devices = welcome.get("devices") if isinstance(welcome.get("devices"), list) else []
                    self._ws = ws
                    self.active_url = url
                    self._set_status("connected")
                    backoff = 1.0
                    logger.info("Connected to IRA-OS at %s as %s%s", url, welcome.get("device_id"),
                                " (standby brain)" if index else "")
                    back_to_main = await self._serve(ws, on_standby=index > 0)
            except Exception as exc:
                if self._is_auth_failure(exc):
                    self._set_status("unauthorized")
                    logger.warning("IRA-OS rejected the device token; check IRA_TOKEN")
                    backoff = 60.0
                elif not self._stopping:
                    logger.info("IRA-OS connection lost (%s); retrying in %.0fs", type(exc).__name__, backoff)
            finally:
                self._ws = None
                self.active_url = None
                for future in self._pending.values():
                    if not future.done():
                        future.set_exception(LinkUnavailable("Connection to IRA-OS was lost"))
                self._pending.clear()
            if self._stopping:
                break
            if back_to_main:
                logger.info("Main IRA-OS brain is back; switching to it")
                index = 0
                continue
            # Try the next brain straight away; wait only after every address failed.
            index = (index + 1) % len(self.urls)
            if index != 0:
                continue
            self._set_status("reconnecting" if self.status != "unauthorized" else "unauthorized")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, self.max_backoff)
        self._set_status("offline")

    async def _serve(self, ws: Any, on_standby: bool) -> bool:
        """Handle frames until the connection ends. On a standby, return True once the main brain is back."""
        loop = asyncio.get_running_loop()
        next_check = loop.time() + self.primary_check
        while True:
            if not on_standby:
                await self._on_frame(await ws.recv())
                continue
            try:
                raw = await asyncio.wait_for(ws.recv(), max(0.0, next_check - loop.time()))
            except asyncio.TimeoutError:
                if not self._pending and await asyncio.to_thread(self._main_is_up):
                    return True
                next_check = loop.time() + self.primary_check
                continue
            await self._on_frame(raw)

    def _main_is_up(self) -> bool:
        try:
            with urllib.request.urlopen(health_url(self.urls[0]), timeout=3) as response:
                return response.status == 200
        except Exception:
            return False

    @staticmethod
    def _is_auth_failure(exc: Exception) -> bool:
        close_code = getattr(getattr(exc, "rcvd", None), "code", None)
        status = getattr(getattr(exc, "response", None), "status_code", None) or getattr(exc, "status_code", None)
        return close_code == 1008 or status in {401, 403}

    async def _send(self, frame: dict[str, Any]) -> None:
        if self._ws is None:
            raise LinkUnavailable("Not connected to IRA-OS")
        await self._ws.send(json.dumps(frame))

    async def _send_and_wait(self, frame: dict[str, Any], key: str | None = None) -> dict[str, Any]:
        if key is None:
            key = secrets.token_hex(8)
            frame = {**frame, "id": key}
        future = asyncio.get_running_loop().create_future()
        self._pending[key] = future
        try:
            await self._send(frame)
            return await asyncio.wait_for(future, self.request_timeout)
        except asyncio.TimeoutError as exc:
            raise LinkError("IRA-OS did not answer in time") from exc
        finally:
            self._pending.pop(key, None)

    async def _on_frame(self, raw: Any) -> None:
        try:
            frame = json.loads(raw)
        except (TypeError, ValueError):
            logger.warning("Ignoring malformed IRA-OS frame (invalid JSON)")
            return
        if not isinstance(frame, dict):
            return
        kind = frame.get("type")
        if kind in {"reply", "error", "confirm_result"}:
            future = self._pending.get(frame.get("id")) if isinstance(frame.get("id"), str) else None
            if future is not None and not future.done():
                if kind == "error":
                    future.set_exception(LinkError(str(frame.get("error") or "IRA-OS error")))
                else:
                    future.set_result(frame)
            elif kind == "error":
                logger.warning("IRA-OS reported an error: %s", str(frame.get("error"))[:200])
        elif kind == "action":
            asyncio.ensure_future(self._run_action(frame))

    async def _run_action(self, frame: dict[str, Any]) -> None:
        action_id = frame.get("id")
        if not isinstance(action_id, str):
            return
        try:
            ok, message = await asyncio.get_running_loop().run_in_executor(None, self.on_action, frame)
        except Exception as exc:
            logger.warning("Remote action failed (%s)", frame.get("capability"))
            ok, message = False, f"Action failed: {exc}"
        try:
            await self._send({"type": "action_result", "id": action_id, "ok": bool(ok), "message": str(message)[:6000]})
        except Exception:
            logger.info("Could not report action result; connection closed")
