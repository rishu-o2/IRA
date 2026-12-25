"""Allowlisted, schema-validated actions IRA-OS may request on this device."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlparse

from . import actions

logger = logging.getLogger(__name__)

APP_ALIASES = {
    "notepad": "notepad", "calculator": "calculator", "calc": "calculator",
    "chrome": "chrome", "google chrome": "chrome", "browser": "chrome",
    "edge": "edge", "microsoft edge": "edge", "spotify": "spotify",
    "paint": "paint", "explorer": "explorer", "file explorer": "explorer",
    "teams": "teams", "visual studio code": "visual studio code",
    "vs code": "visual studio code", "vscode": "visual studio code",
}


@dataclass(frozen=True)
class Capability:
    handler: Callable[..., str]
    schema: dict[str, type]
    ranges: dict[str, tuple[int | float, int | float]] | None = None
    # Only for requests the owner made on this laptop (instant commands): never offered to
    # IRA-OS, and refused when an action comes from the brain or another device.
    local_only: bool = False
    # Texts that may be longer than usual: the brain writes a whole report into one of these.
    long: frozenset[str] = frozenset()
    # The handler asks the owner itself when it finds something risky: it is given ``agreed``.
    asks: bool = False

    def validate(self, args: Any) -> dict[str, Any]:
        if not isinstance(args, dict) or set(args) != set(self.schema):
            raise ValueError("Arguments do not match the capability schema")
        for name, expected in self.schema.items():
            value = args[name]
            if expected is int:
                valid = type(value) is int
            elif expected is float:
                valid = type(value) in (float, int)
            else:
                valid = isinstance(value, expected)
            if not valid:
                raise ValueError(f"{name} must be {expected.__name__}")
            most = 120_000 if name in self.long else 2048
            if isinstance(value, str) and (not value.strip() or len(value) > most):
                raise ValueError(f"{name} must be a non-empty string of at most {most} characters")
            if self.ranges and name in self.ranges:
                low, high = self.ranges[name]
                if not low <= value <= high:
                    raise ValueError(f"{name} must be between {low} and {high}")
        return args


def _open_app(app_name: str) -> str:
    # The argument must be called app_name: that is the name IRA-OS is told and sends back.
    normalized = app_name.strip().casefold()
    alias = APP_ALIASES.get(normalized)
    if not alias:
        raise ValueError("App is not in the known-apps allowlist")
    from .desk import expect
    expect(alias)
    try:
        return actions.open_app(alias)
    except actions.ActionError:
        # This helper gets only a canonical value from APP_ALIASES, never brain input.
        from .app_helpers import open_app_simple
        return open_app_simple(alias)


def _open_url(url: str) -> str:
    parsed = urlparse(url if "://" in url else f"https://{url}")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Only valid HTTP or HTTPS URLs are allowed")
    safe_url = parsed.geturl()
    actions.webbrowser.open(safe_url)
    from .hands_on import site_opened
    site_opened()
    return "Opened the requested website."


def _speakers():
    if os.name != "nt":
        raise actions.ActionError("Volume control is only supported on Windows.")
    from pycaw.pycaw import AudioUtilities  # type: ignore[import-not-found]
    return AudioUtilities.GetSpeakers().EndpointVolume


def _set_volume(level: int) -> str:
    try:
        _speakers().SetMasterVolumeLevelScalar(level / 100, None)
    except Exception as exc:
        raise actions.ActionError("I could not set the system volume.") from exc
    return f"Volume set to {level}%."


def _change_volume(step: int) -> str:
    try:
        endpoint = _speakers()
        level = round(endpoint.GetMasterVolumeLevelScalar() * 100)
        level = max(0, min(100, level + step))
        endpoint.SetMasterVolumeLevelScalar(level / 100, None)
        endpoint.SetMute(0, None)
    except Exception:
        # Without pycaw, press the media volume key (2% each) five times.
        press = actions.volume_up if step > 0 else actions.volume_down
        for _ in range(5):
            press()
        return "Volume up." if step > 0 else "Volume down."
    return f"Volume {level}%."


def _volume_up() -> str:
    return _change_volume(10)


def _volume_down() -> str:
    return _change_volume(-10)


def _set_mute(muted: bool) -> str:
    try:
        _speakers().SetMute(1 if muted else 0, None)
    except Exception:
        if not muted:
            raise actions.ActionError("I could not unmute the sound.")
        return actions.mute_system()  # the mute key toggles, so only use it to mute
    return "Muted." if muted else "Sound is back on."


def _mute() -> str:
    return _set_mute(True)


def _unmute() -> str:
    return _set_mute(False)


def _media_key(code: int, done: str) -> str:
    if os.name != "nt":
        raise actions.ActionError("Media controls are only supported on Windows.")
    user32 = actions.ctypes.windll.user32
    user32.keybd_event(code, 0, 1, 0)
    user32.keybd_event(code, 0, 1 | 2, 0)
    return done


def _media_next() -> str:
    return _media_key(0xB0, "Next track.")


def _media_previous() -> str:
    return _media_key(0xB1, "Previous track.")


def _set_brightness(level: int) -> str:
    return actions.set_brightness(level)


def _status_report() -> str:
    from . import diagnostics
    return diagnostics.report()


def _battery_status() -> str:
    return actions.get_battery_status()


def _read_screen(question: str) -> str:
    from .screen import ScreenError, look
    try:
        return look(question)
    except ScreenError as exc:
        raise actions.ActionError(str(exc)) from exc


# Speaks a message out loud. The voice session sets this to its own voice when it starts;
# without it, the offline Windows voice is used.
_announcer: Callable[[str], None] | None = None


def set_announcer(speak: Callable[[str], None] | None) -> None:
    global _announcer
    _announcer = speak


def _announce(text: str) -> str:
    text = " ".join(text.split())[:500]
    if _announcer is not None:
        _announcer(text)
    else:
        from .mouth import OfflineVoice
        OfflineVoice().speak(text, lambda: False)
    return "Said it out loud on the laptop."


def _lock_screen() -> str:
    return actions.lock_screen()


def _media_play_pause() -> str:
    return _media_key(0xB3, "Toggled media playback.")


def _list_running_apps() -> str:
    try:
        import psutil
        names = sorted({p.info["name"] for p in psutil.process_iter(["name"]) if p.info.get("name")})
        return "Running apps: " + (", ".join(names[:30]) if names else "none found")
    except Exception as exc:
        raise actions.ActionError("I could not list running apps.") from exc


# IRA's hands on the laptop (ira.desk): loaded when first used.
def _type_text(text: str) -> str:
    from . import desk
    return desk.type_text(text)


def _press_keys(keys: str) -> str:
    from . import desk
    return desk.press_keys(keys)


def _take_screenshot() -> str:
    from . import desk
    return desk.take_screenshot()


def _switch_to_app(app_name: str) -> str:
    from . import desk
    return desk.switch_to_app(app_name)


def _close_app(app_name: str) -> str:
    from . import desk
    return desk.close_app(app_name)


def _find_file(name: str) -> str:
    from . import desk
    return desk.find_file(name)


def _read_document(name: str) -> str:
    from . import desk
    return desk.read_document(name)


def _click_on(name: str, agreed: Any = None) -> str:
    from . import hands_on
    return hands_on.click_on(name, agreed)


def _fill_in(field: str, text: str) -> str:
    from . import hands_on
    return hands_on.fill_in(field, text)


def _make_document(kind: str, title: str, content: str) -> str:
    from . import office
    return office.make_document(kind, title, content)


def _open_file(name: str) -> str:
    from . import desk
    return desk.open_file(name)


def _open_folder(name: str) -> str:
    from . import desk
    return desk.open_folder(name)


def _sleep_laptop() -> str:
    return actions.sleep_system()


CAPABILITIES: dict[str, Capability] = {
    "open_app": Capability(_open_app, {"app_name": str}),
    "open_url": Capability(_open_url, {"url": str}),
    "set_volume": Capability(_set_volume, {"level": int}, {"level": (0, 100)}),
    "mute": Capability(_mute, {}),
    "unmute": Capability(_unmute, {}),
    "volume_up": Capability(_volume_up, {}),
    "volume_down": Capability(_volume_down, {}),
    "media_next": Capability(_media_next, {}),
    "media_previous": Capability(_media_previous, {}),
    "set_brightness": Capability(_set_brightness, {"level": int}, {"level": (0, 100)}),
    "battery_status": Capability(_battery_status, {}),
    "status_report": Capability(_status_report, {}),
    "announce": Capability(_announce, {"text": str}),
    "read_screen": Capability(_read_screen, {"question": str}, local_only=True),
    "lock_screen": Capability(_lock_screen, {}),
    "media_play_pause": Capability(_media_play_pause, {}),
    "list_running_apps": Capability(_list_running_apps, {}),
    "type_text": Capability(_type_text, {"text": str}),
    "press_keys": Capability(_press_keys, {"keys": str}),
    "take_screenshot": Capability(_take_screenshot, {}),
    "switch_to_app": Capability(_switch_to_app, {"app_name": str}),
    "close_app": Capability(_close_app, {"app_name": str}),
    "find_file": Capability(_find_file, {"name": str}),
    "read_document": Capability(_read_document, {"name": str}),
    "click_on": Capability(_click_on, {"name": str}, asks=True),
    "fill_in": Capability(_fill_in, {"field": str, "text": str}),
    "make_document": Capability(_make_document, {"kind": str, "title": str, "content": str}, long=frozenset({"content"})),
    "open_file": Capability(_open_file, {"name": str}),
    "open_folder": Capability(_open_folder, {"name": str}),
    "sleep_laptop": Capability(_sleep_laptop, {}),
}

# Steps that only make sense when the ones before them worked.
NEEDS_THE_STEP_BEFORE = frozenset({"type_text", "press_keys", "click_on", "fill_in"})

# This local list remains authoritative if additional high-impact capabilities are added.
SENSITIVE_CAPABILITIES = frozenset({"send_message", "send_email", "delete_file", "move_file", "purchase", "run_command"})


def _requires_local_confirmation(name: str) -> bool:
    lowered = name.casefold()
    return lowered in SENSITIVE_CAPABILITIES or any(
        term in lowered for term in ("send", "delete", "move", "purchase", "command", "shell", "execute")
    )


class ActionExecutor:
    def __init__(self, device_id: str = "windows-laptop", confirm: Callable[[str], bool] | None = None) -> None:
        self.device_id = device_id
        self.confirm = confirm

    def execute(self, actions_list: Any) -> list[str]:
        if not isinstance(actions_list, list):
            return []
        results: list[str] = []
        failed = False
        for action in actions_list[:20]:
            if not isinstance(action, dict):
                logger.warning("Ignoring malformed brain action")
                continue
            if action.get("device") != self.device_id:
                logger.info("Ignoring action addressed to another device")
                continue
            if failed and action.get("capability") in NEEDS_THE_STEP_BEFORE:
                continue  # Notepad didn't open: don't type its text somewhere else
            ok, said = self.execute_one(action)
            failed = failed or not ok
            if said:
                results.append(said)
        return results

    def execute_remote(self, frame: dict[str, Any]) -> tuple[bool, str]:
        """Run an ``action`` frame that another device asked IRA-OS to send here."""
        return self.execute_one({
            "capability": frame.get("capability"),
            "args": frame.get("args", {}),
            "requires_confirmation": frame.get("requires_confirmation") is True,
        })

    def execute_one(self, action: dict[str, Any]) -> tuple[bool, str]:
        """Validate and run one action; returns ``(ok, message)``."""
        capability_name = action.get("capability")
        try:
            capability = CAPABILITIES.get(capability_name) if isinstance(capability_name, str) else None
            if capability is None:
                label = capability_name[:80] if isinstance(capability_name, str) else "invalid"
                return False, f"Refused unknown capability: {label}."
            if capability.local_only and action.get("source") != "local":
                return False, f"Refused {capability_name}: it only runs when asked on this laptop."
            args = capability.validate(action.get("args", {}))
            # The local sensitive list always asks here, even if the brain says the owner already agreed.
            requires_confirmation = action.get("requires_confirmation") is True or _requires_local_confirmation(capability_name)
            if requires_confirmation and (self.confirm is None or not self.confirm(capability_name)):
                return False, f"Cancelled {capability_name}; confirmation was not given."
            return True, str(capability.handler(**args, **({"agreed": self.confirm} if capability.asks else {})))
        except Exception as exc:
            logger.warning("Refused or failed brain action (%s)", capability_name if isinstance(capability_name, str) else "invalid")
            return False, f"Action refused: {exc}"


_TYPE_NAMES = {str: "string", int: "int", float: "number", bool: "bool"}


def brain_capabilities() -> list[dict[str, Any]]:
    """Describe every capability with its exact arguments, in the IRA-OS hello format."""
    described = []
    for name, capability in CAPABILITIES.items():
        if capability.local_only:
            continue  # the brain never learns about these
        args: dict[str, Any] = {}
        for arg, kind in capability.schema.items():
            spec: dict[str, Any] = {"type": _TYPE_NAMES[kind]}
            if capability.ranges and arg in capability.ranges:
                spec["min"], spec["max"] = capability.ranges[arg]
            args[arg] = spec
        entry: dict[str, Any] = {"name": name, "args": args}
        if name in DESCRIPTIONS:
            entry["description"] = DESCRIPTIONS[name]
        described.append(entry)
    return described


DESCRIPTIONS = {
    "open_app": "Open an app by name: " + ", ".join(sorted(set(APP_ALIASES.values()))),
    "open_url": "Open an http(s) website in the browser",
    "set_volume": "Set the laptop's master volume in percent",
    "mute": "Mute the laptop's sound",
    "unmute": "Turn the laptop's sound back on",
    "volume_up": "Raise the laptop's volume by 10%",
    "volume_down": "Lower the laptop's volume by 10%",
    "media_next": "Skip to the next track",
    "media_previous": "Go back to the previous track",
    "set_brightness": "Set the laptop screen's brightness in percent",
    "battery_status": "Tell the laptop's battery level and whether it is charging",
    "status_report": "Full status report / diagnostics of the laptop: processor, memory, disks, battery, network, problems",
    "announce": "Say a short message out loud on the laptop (reminders use this)",
    "lock_screen": "Lock the laptop",
    "media_play_pause": "Play or pause the current media",
    "list_running_apps": "List the apps running on the laptop",
    "type_text": "Type this text into the window that is open on the laptop (owner says type/write ... on the laptop)",
    "press_keys": "Press a key or shortcut on the laptop: e.g. ctrl+s, ctrl+c, ctrl+v, alt+tab, ctrl+t, ctrl+w, enter, esc, f5, page down",
    "take_screenshot": "Take a screenshot of the laptop's screen and save it in Pictures",
    "switch_to_app": "Bring an app that is already open on the laptop to the front",
    "close_app": "Close an app that is open on the laptop (it may ask to save)",
    "find_file": "Look for a file by name in the owner's Desktop, Documents, Downloads, Pictures, Music, Videos and say what was found",
    "read_document": "Get the text of a PDF, Word, PowerPoint or text file by name, so you can answer about it, summarise or check it (name may start with 'latest')",
    "click_on": "Click a button, link, tab or tick box by its name in the website or app in front on the laptop (asks the owner before sending, paying, deleting and the like)",
    "fill_in": "Write text into a box of the website or app in front on the laptop. field: the box's name, e.g. Search, City. Never passwords or card details",
    "make_document": "Make a file on the laptop. kind: presentation, word or pdf. title: its name. content: ONLY a short plan of what it should cover and how long; the full text is written from it later",
    "open_file": "Open a document, picture, song or video by name from the owner's folders on the laptop",
    "open_folder": "Open one of: Desktop, Documents, Downloads, Pictures, Music, Videos",
    "sleep_laptop": "Put the laptop to sleep",
}
