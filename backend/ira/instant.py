"""Instant commands: simple requests answered on the laptop, without asking the brain.

Ported from the "instant local path" in OpenUltron (Apache 2.0,
https://github.com/codeWithNitish01/OpenUltron). The time, the date, volume, mute, media keys,
brightness, the battery, locking the laptop and opening a known app take about 0.1 s here
instead of a round trip to IRA-OS and Gemini. Each pattern must match the whole request, so
anything compound ("open Chrome and search for cats") still goes to the brain. Actions are
returned like the brain's, so the same ``ActionExecutor`` validates and runs them.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Callable

from .capabilities import APP_ALIASES

# Words around a request that don't change it: "hey IRA, can you please open Chrome for me?"
_LEADING = re.compile(
    r"^\W*(?:(?:hey|hi|hello|ok|okay|oye|ira|please|can you|could you|would you|will you|just|"
    r"kindly|now|so|and|sir)\b\W*)+", re.I)
_TRAILING = re.compile(r"(?:\W*\b(?:please|now|for me|ira|sir|thanks|thank you|right now|ji)\b)+\W*$", re.I)
_NUMBER = r"(\d{1,3})\s*(?:%|percent|per cent)?"


def clean(text: str) -> str:
    text = " ".join(text.split())
    text = _LEADING.sub("", text)
    text = _TRAILING.sub("", text)
    return text.strip(" .!?,").lower()


def _time(now: datetime) -> str:
    return f"It's {now.strftime('%I:%M %p').lstrip('0')}."


def _date(now: datetime) -> str:
    return f"Today is {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}."


Rule = tuple[re.Pattern[str], Callable[[re.Match[str]], tuple[str, str | None, dict] | None]]


def _say(text_for: Callable[[datetime], str]):
    return lambda match, now: (text_for(now), None, {})


def _do(capability: str, **fixed):
    return lambda match, now: ("", capability, dict(fixed))


def _level(capability: str):
    def build(match, now):
        level = int(match.group(1))
        return ("", capability, {"level": level}) if 0 <= level <= 100 else None
    return build


def _screen(match, now):
    return ("Let me look at your screen.", "read_screen", {"question": match.string})


def _open(match, now):
    name = re.sub(r"^(?:the|my)\s+|\s+(?:app|application)$", "", match.group(1).strip())
    return ("", "open_app", {"app_name": name}) if name in APP_ALIASES else None


_RULES: list[tuple[re.Pattern[str], Callable]] = [(re.compile(p, re.I), f) for p, f in [
    (r"(?:what(?:'s| is) the time|what time is it|tell me the time|(?:the )?time|time kya hai|kitne baje hai[n]?|"
     r"what's the time now|what is the time now|current time)", _say(_time)),
    (r"(?:what(?:'s| is) (?:the |today's )?date(?: today)?|what day is (?:it|today)|today's date|(?:the )?date|"
     r"what(?:'s| is) today|aaj kya date hai)", _say(_date)),
    (r"(?:set |change |put )?(?:the )?volume (?:to |at )?" + _NUMBER, _level("set_volume")),
    (r"(?:turn |turn the )?volume up|(?:increase|raise) (?:the )?volume|louder|volume badhao", _do("volume_up")),
    (r"(?:turn |turn the )?volume down|(?:decrease|lower|reduce) (?:the )?volume|quieter|softer|volume kam karo",
     _do("volume_down")),
    (r"mute(?: the)?(?: sound| volume| audio| laptop)?|silence", _do("mute")),
    (r"unmute(?: the)?(?: sound| volume| audio| laptop)?|sound on", _do("unmute")),
    (r"(?:pause|play|resume)(?: the)?(?: music| song| video| media)?|stop the music", _do("media_play_pause")),
    (r"(?:next|skip)(?: the| this)?(?: track| song)?|play the next (?:track|song)", _do("media_next")),
    (r"previous(?: track| song)?|(?:play )?the (?:previous|last) (?:track|song)|go back a (?:track|song)",
     _do("media_previous")),
    (r"(?:set |change |put )?(?:the )?(?:screen )?brightness (?:to |at )?" + _NUMBER, _level("set_brightness")),
    (r"lock(?: the| my)?(?: laptop| pc| computer| screen| system)?", _do("lock_screen")),
    (r"(?:how much |what(?:'s| is) (?:the |my )?)?battery(?: level| status| percentage)?(?: is)?(?: left)?|"
     r"is (?:the |my )?laptop charging", _do("battery_status")),
    (r"(?:what(?:'s| is)|what do you see) on (?:my|the) screen|(?:read|look at|describe|check) (?:my|the) screen|"
     r"what am i looking at|(?:what|who) is this on (?:my|the) screen|"
     r"(?:read|summari[sz]e|explain) (?:this|what's on (?:my|the) screen)(?: for me)?", _screen),
    # "what's this error?", "how do I fix this?", "summarise this page", "ye error kya hai"
    (r"(?:what(?:'s| is| does)|explain|read|check|look at|help me with|fix|how (?:do|can|to)(?: i| we)? (?:fix|solve))(?: me)? "
     r"(?:this|that|the) (?:error|message|warning|problem|popup|pop-up|window)(?: message)?(?: mean| say| about)?(?: (?:on (?:my|the) screen|for me|and .+))?|"
     r"how (?:do|can) i fix (?:this|it)|(?:summari[sz]e|explain|read|what(?:'s| is)) this (?:page|article|document|screen|website|email)(?: about| for me)?|"
     r"(?:ye|yeh|is) (?:error|message|screen|page) (?:kya|ka|ko|par|pe) .+|screen (?:par|pe) kya .+|(?:यह|ये|इस) (?:एरर|मैसेज|स्क्रीन|पेज) .+|स्क्रीन (?:पर|पे) क्या .+", _screen),
    (r"(?:open|launch|start|run)\s+(.+)", _open),
]]


def instant_reply(text: str, device_id: str, now: datetime | None = None):
    """Return ``(reply, actions)`` when ``text`` is a simple request, else None (ask the brain)."""
    from .assistant import AssistantResponse  # avoids a circular import
    command = clean(text)
    if not command:
        return None
    now = now or datetime.now()
    for pattern, build in _RULES:
        match = pattern.fullmatch(command)
        if not match:
            continue
        result = build(match, now)
        if result is None:
            return None  # e.g. an app that isn't on the allowlist: let the brain explain
        reply, capability, args = result
        # "source": the owner asked on this laptop, which local-only actions require.
        actions = [{"device": device_id, "capability": capability, "args": args, "source": "local"}] if capability else []
        return AssistantResponse(reply, actions=actions)
    return None
