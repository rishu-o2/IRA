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


LOW_GB = 5.0
OFFLINE_CHECKS = 3       # minutes without internet before it is worth saying


def free_gb() -> float | None:
    import shutil
    try:
        return shutil.disk_usage(os.getenv("SystemDrive", "C:") + "\\").free / 1e9
    except OSError:
        return None


def quiet_now() -> bool:
    return not 7 <= time.localtime().tm_hour < 22


class LaptopWatch(BatteryWatch):
    """The system drive nearly full (once until space was freed) and the internet gone (once until it is back)."""

    def __init__(self, say: Callable[[str], None], disk: Callable[[], float | None] = free_gb,
                 online: Callable[[], bool] | None = None, quiet: Callable[[], bool] = quiet_now) -> None:
        super().__init__(say, lambda: None)
        if online is None:
            from .diagnostics import _online as online
        self.disk, self.online, self.quiet = disk, online, quiet
        self.disk_told = self.offline_told = False
        self.missing = 0

    def check(self) -> str | None:
        free = self.disk()
        self.disk_told = self.disk_told and free is not None and free < LOW_GB + 2
        self.missing = 0 if self.online() else self.missing + 1
        message = None
        if self.missing == 0 and self.offline_told:
            self.offline_told, message = False, "The internet is back, boss."
        elif self.quiet():
            return None
        elif self.missing >= OFFLINE_CHECKS and not self.offline_told:
            self.offline_told = True
            message = "The internet has been down for a few minutes, boss. Until it's back I can only do simple things."
        elif free is not None and free < LOW_GB and not self.disk_told:
            self.disk_told = True
            message = f"The laptop's main drive has only {free:.0f} gigabytes left, boss. Clear some space soon."
        if message:
            self.say(message)
        return message
