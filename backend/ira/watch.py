"""IRA speaks up by itself: things the owner should hear without asking.

For now the laptop's battery: one warning when it drops to 20% and one at 10% while unplugged,
again only after it has been charged above the level. Checked once a minute.
"""
from __future__ import annotations

import ctypes
import os
import threading
import time
from typing import Callable

LEVELS = (20, 10)


def battery() -> tuple[int, bool] | None:
    """(percent, plugged in), or None when unknown (a desktop, or not Windows)."""
    if os.name != "nt":
        return None

    class Status(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte), ("BatteryLifePercent", ctypes.c_ubyte),
                    ("Reserved1", ctypes.c_byte), ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

    status = Status()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)) or status.BatteryLifePercent > 100:
        return None
    return int(status.BatteryLifePercent), status.ACLineStatus == 1


class BatteryWatch:
    """Calls ``say`` once each time the battery falls to a warning level while unplugged."""

    def __init__(self, say: Callable[[str], None], read: Callable[[], tuple[int, bool] | None] = battery) -> None:
        self.say, self.read = say, read
        self.warned: set[int] = set()

    def check(self) -> str | None:
        state = self.read()
        if state is None:
            return None
        percent, plugged = state
        self.warned = {level for level in self.warned if percent <= level}   # charged back above: warn again next time
        if plugged:
            return None
        for level in sorted(LEVELS):
            if percent <= level and level not in self.warned:
                self.warned |= {lv for lv in LEVELS if lv >= level}
                message = (f"Battery is at {percent} percent, boss. I'd plug in now." if level <= 10
                           else f"Battery is down to {percent} percent. You may want to plug in.")
                self.say(message)
                return message
        return None

    def start(self, every: float = 60.0) -> None:
        def loop() -> None:
            while True:
                try:
                    self.check()
                except Exception:
                    pass
                time.sleep(every)
        threading.Thread(target=loop, daemon=True, name="ira-battery-watch").start()
