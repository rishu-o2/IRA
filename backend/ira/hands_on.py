"""IRA uses the app or website in front: finds a button, link or box by its name and clicks or fills it.

Found through Windows' accessibility interface (UI Automation), the one screen readers use. The names of what is on
the screen stay on this laptop: IRA is only told "clicked Search" or "there is no Search here", never what else is there.

Limits, kept here and not left to the model:
* anything that sends, posts, buys, pays, deletes, submits or signs something needs the owner's yes, asked out loud here;
* password boxes, card and code boxes are never filled in;
* the window in front only, and never IRA's own, a terminal or Windows' security prompts.
"""
from __future__ import annotations

import re
import time
from difflib import SequenceMatcher
from typing import Any

from .actions import ActionError

LOOK_SECONDS = 6.0          # how long to wait for something to appear on a page that is loading
MAX_ELEMENTS = 4000
_RISKY = re.compile(r"\b(send|post|publish|tweet|reply|buy|pay|payment|purchase|order|checkout|check out|book|reserve|subscribe|donate|transfer|withdraw|"
                    r"delete|remove|erase|discard|empty|uninstall|format|reset|submit|apply|register|sign ?up|sign ?out|log ?out|sign|agree|accept|allow|"
                    r"authori[sz]e|confirm|install|run|deactivate|unsubscribe|block|share|call|place)\b", re.I)
_SECRET = re.compile(r"passw|passcode|\bpin\b|cvv|cvc|card (?:number|no)|expiry|\botp\b|one.?time|verification code|security code|\bupi\b|account (?:number|no)|aadha|\bpan\b|ssn|secret|token|api key", re.I)
_KEEP_OUT = re.compile(r"^(?:cmd|powershell|pwsh|windowsterminal|wt|conhost|consent|credentialuibroker|logonui|regedit|mmc|taskmgr)\.exe$", re.I)

# UI Automation's numbers
_CONTROL_TYPE, _NAME, _PASSWORD, _OFFSCREEN, _ENABLED, _VALUE_PATTERN = 30003, 30005, 30019, 30022, 30010, 10002
_INVOKE, _TOGGLE, _SELECT, _EXPAND = 10000, 10015, 10010, 10005
BUTTONS = {50000: "button", 50005: "link", 50007: "item", 50011: "menu item", 50019: "tab", 50002: "check box", 50013: "option", 50003: "list", 50031: "button", 50006: "picture"}
BOXES = {50004: "box", 50003: "list", 50030: "page"}


class NotYet(ActionError):
    """Not now, but perhaps in a moment."""


def risky(name: str) -> bool:
    return bool(_RISKY.search(name))


def secret(name: str) -> bool:
    return bool(_SECRET.search(name))


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w ]+", " ", text.lower()).split())


def score(wanted: str, name: str) -> float:
    """How well an element's name fits what was asked for: 1 exactly, 0 not at all."""
    w, n = _norm(wanted), _norm(name)
    if not w or not n:
        return 0.0
    if w == n:
        return 1.0
    words = n.split()
    if n.startswith(w + " ") and len(words) <= 8:
        return 0.9
    if set(w.split()) <= set(words) and len(words) <= 12:
        return 0.8 - 0.02 * (len(words) - len(w.split()))
    close = SequenceMatcher(None, w, n).ratio()
    return close * 0.8 if close > 0.85 and len(w) > 4 else 0.0


def best(wanted: str, elements: list[tuple[str, Any]]) -> tuple[str, Any] | None:
    """The element meant by ``wanted``; raises when two different ones fit equally well."""
    wanted = re.sub(r"^(?:the|on)\s+|\s+(?:button|link|box|field|tab|option|icon|menu)$", "", wanted.strip(), flags=re.I)
    ranked = sorted(((score(wanted, name), name, e) for name, e in elements), key=lambda t: -t[0])
    if not ranked or ranked[0][0] < 0.55:
        return None
    top = [r for r in ranked if r[0] >= ranked[0][0] - 0.001]
    if len({_norm(r[1]) for r in top}) > 1:
        raise ActionError(f"More than one thing here is called something like {wanted}. Say its whole name.")
    return top[0][1], top[0][2]


_BROWSERS = re.compile(r"^(?:chrome|msedge|firefox|brave|opera|vivaldi|arc)\.exe$", re.I)
SITE_SECONDS, LOAD_SECONDS = 45.0, 2.5
_site_at = -1e9


def site_opened() -> None:
    """A website was just opened: what is clicked next is in the browser, once it has had a moment to load."""
    global _site_at
    _site_at = time.monotonic()


def _worked() -> None:
    """Stay with the website while steps follow each other; the next page gets a second to load."""
    global _site_at
    if time.monotonic() - _site_at < SITE_SECONDS:
        _site_at = time.monotonic() - LOAD_SECONDS + 1.0


def site_left() -> None:
    """An app was opened: what is clicked next is there, not in the browser."""
    global _site_at
    _site_at = -1e9


def _exe(handle: int) -> str:
    import psutil
    import win32process
    try:
        return psutil.Process(win32process.GetWindowThreadProcessId(handle)[1]).name()
    except (psutil.Error, OSError):
        return ""


def _browser() -> tuple[int, str] | None:
    """The browser window used last, also when another window is in front."""
    import win32gui
    found: list[tuple[int, str]] = []

    def each(handle: int, _: object) -> bool:      # in order from the front
        title = win32gui.GetWindowText(handle)
        if title and win32gui.IsWindowVisible(handle) and not win32gui.IsIconic(handle) and _BROWSERS.match(_exe(handle)):
            found.append((handle, title))
        return True
    win32gui.EnumWindows(each, None)
    return found[0] if found else None


def _window() -> tuple[int, str]:
    import win32gui
    from .screen import front_window
    if time.monotonic() - _site_at < SITE_SECONDS:
        browser = _browser()          # Windows doesn't always bring it to the front for us
        if browser is None:
            raise NotYet("I can't find the browser window.")
        return browser
    handle = win32gui.GetForegroundWindow()
    title = win32gui.GetWindowText(handle)
    if re.match(r"IRA\b", title) or not title:          # IRA's own window: the one behind it is meant
        front = front_window()
        if front is None:
            raise ActionError("There is no window open to work in.")
        handle, title = win32gui.FindWindow(None, front[1]), front[1]
    if _KEEP_OUT.match(_exe(handle)):
        raise ActionError("I don't click or type in that window.")
    return handle, title


def _elements(handle: int, kinds: dict[int, str], page_only: bool = False) -> list[tuple[str, Any]]:
    import comtypes.client
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as U
    uia = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=U.IUIAutomation)
    cache = uia.CreateCacheRequest()
    for prop in (_CONTROL_TYPE, _NAME, _PASSWORD):
        cache.AddProperty(prop)
    wanted = uia.CreatePropertyCondition(_CONTROL_TYPE, next(iter(kinds)))
    for kind in list(kinds)[1:]:
        wanted = uia.CreateOrCondition(wanted, uia.CreatePropertyCondition(_CONTROL_TYPE, kind))
    usable = uia.CreateAndCondition(uia.CreatePropertyCondition(_ENABLED, True), uia.CreatePropertyCondition(_OFFSCREEN, False))
    root = uia.ElementFromHandle(handle)
    if page_only:           # the web page itself, not the browser's own address bar and buttons
        root = root.FindFirst(4, uia.CreateAndCondition(uia.CreatePropertyCondition(_CONTROL_TYPE, 50030), uia.CreatePropertyCondition(_OFFSCREEN, False)))
        if not root:
            return []
    found = root.FindAllBuildCache(4, uia.CreateAndCondition(wanted, usable), cache)
    return [((e := found.GetElement(i)).CachedName or "", e) for i in range(min(found.Length, MAX_ELEMENTS))]


def _find(wanted: str, kinds: dict[int, str], what: str) -> tuple[str, Any, int]:
    from .desk import aim
    aim()          # an app that was just opened has to be in front first
    time.sleep(max(0.0, _site_at + LOAD_SECONDS - time.monotonic()))      # else the page before this one is searched
    end = time.monotonic() + LOOK_SECONDS
    while True:
        try:
            handle, title = _window()
        except NotYet:
            if time.monotonic() > end:
                raise
            time.sleep(0.5)
            continue
        web = bool(_BROWSERS.match(_exe(handle)))
        hit = best(wanted, [e for e in _elements(handle, kinds, web) if e[0]])
        if hit is None and web and kinds is BUTTONS and time.monotonic() > end:
            hit = best(wanted, [e for e in _elements(handle, kinds) if e[0]])      # "new tab", "refresh"
        if hit is not None:
            return hit[0], hit[1], handle
        if time.monotonic() > end:
            raise ActionError(f"I can't find {what} called {wanted} in the window that is open.")
        time.sleep(0.7)


def _pattern(element: Any, number: int, interface: str) -> Any:
    from comtypes.gen import UIAutomationClient as U
    raw = element.GetCurrentPattern(number)
    return raw.QueryInterface(getattr(U, interface)) if raw else None


def click_on(name: str, agreed: Any = None) -> str:
    """``agreed(question)`` asks the owner; without it nothing risky is clicked."""
    import comtypes
    comtypes.CoInitialize()
    try:
        label, element, handle = _find(name, BUTTONS, "a button or link")
        if risky(label) or risky(name):
            if agreed is None or not agreed(f"click {label[:60]}"):
                return f"I didn't click {label[:60]}: that needs your yes."
            if _window()[0] != handle:
                raise ActionError("Another window came in front, so I didn't click.")
        for number, interface, do in ((_INVOKE, "IUIAutomationInvokePattern", "Invoke"), (_SELECT, "IUIAutomationSelectionItemPattern", "Select"),
                                      (_TOGGLE, "IUIAutomationTogglePattern", "Toggle"), (_EXPAND, "IUIAutomationExpandCollapsePattern", "Expand")):
            pattern = _pattern(element, number, interface)
            if pattern is not None:
                getattr(pattern, do)()
                _worked()
                return f"Clicked {label[:60]}."
        raise ActionError(f"I found {label[:60]}, but it can't be clicked.")
    finally:
        comtypes.CoUninitialize()


def fill_in(field: str, text: str) -> str:
    import comtypes
    if secret(field):
        raise ActionError("I don't fill in passwords, codes or card details. Please type that yourself.")
    comtypes.CoInitialize()
    try:
        label, element, _ = _find(field, BOXES, "a box")
        if element.CachedIsPassword or secret(label):
            raise ActionError("I don't fill in passwords, codes or card details. Please type that yourself.")
        element.SetFocus()
        value = _pattern(element, _VALUE_PATTERN, "IUIAutomationValuePattern")
        if value is None or value.CurrentIsReadOnly:
            raise ActionError(f"I found {label[:60]}, but I can't write in it.")
        value.SetValue(text)
        _worked()
        return f"Filled in {label[:60]}."
    finally:
        comtypes.CoUninitialize()
