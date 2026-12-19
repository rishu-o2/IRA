"""Status report: the laptop's health in a few spoken sentences ("IRA, status report").

CPU, memory, disk, battery, network and uptime, plus what is wrong: a nearly full disk, memory
or CPU under pressure, a hot-running program. Read from psutil; nothing leaves the laptop.
"""
from __future__ import annotations

import os
import socket
import time
from typing import Any


def gather() -> dict[str, Any]:
    import psutil
    cpu = psutil.cpu_percent(interval=0.4)
    memory = psutil.virtual_memory()
    disks = []
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in part.opts or not part.fstype:
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        disks.append({"name": part.device.rstrip("\\"), "percent": usage.percent, "free_gb": usage.free / 1e9})
    battery = psutil.sensors_battery()
    busiest = None
    try:
        procs = [(p.info["cpu_percent"] or 0.0, p.info["name"] or "") for p in psutil.process_iter(["name", "cpu_percent"])
                 if (p.info["name"] or "").lower() not in ("system idle process", "idle", "")]
        top = max(procs, default=None)
        if top and top[0] / (os.cpu_count() or 1) >= 20:
            busiest = {"name": top[1].removesuffix(".exe"), "percent": round(top[0] / (os.cpu_count() or 1))}
    except Exception:
        pass
    return {"cpu": cpu, "memory": memory.percent, "disks": disks,
            "battery": None if battery is None else {"percent": round(battery.percent), "plugged": bool(battery.power_plugged)},
            "online": _online(), "uptime_hours": (time.time() - psutil.boot_time()) / 3600, "busiest": busiest}


def _online() -> bool:
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=1.5).close()
        return True
    except OSError:
        return False


def report(stats: dict[str, Any] | None = None) -> str:
    """The status in spoken sentences: the verdict first, then the numbers, then any problems."""
    s = stats or gather()
    problems: list[str] = []
    if s["cpu"] >= 85:
        problems.append(f"the processor is at {s['cpu']:.0f} percent")
    if s["memory"] >= 88:
        problems.append(f"memory is {s['memory']:.0f} percent full")
    for disk in s["disks"]:
        if disk["percent"] >= 90:
            problems.append(f"drive {disk['name']} has only {disk['free_gb']:.0f} gigabytes free")
    if s["battery"] and not s["battery"]["plugged"] and s["battery"]["percent"] <= 20:
        problems.append(f"the battery is at {s['battery']['percent']} percent and not charging")
    if not s["online"]:
        problems.append("there is no internet connection")
    lines = ["All systems normal, boss." if not problems else "Attention needed: " + "; ".join(problems) + "."]
    lines.append(f"Processor {s['cpu']:.0f} percent, memory {s['memory']:.0f} percent.")
    if s["battery"]:
        lines.append(f"Battery {s['battery']['percent']} percent, {'charging' if s['battery']['plugged'] else 'on battery'}.")
    if s["disks"]:
        lines.append("Free space: " + ", ".join(f"{d['name']} {d['free_gb']:.0f} gigabytes" for d in s["disks"][:3]) + ".")
    if s["busiest"]:
        lines.append(f"{s['busiest']['name']} is the busiest program, using {s['busiest']['percent']} percent of the processor.")
    hours = s["uptime_hours"]
    lines.append(f"Online, up for {hours:.0f} hours." if s["online"] and hours >= 1 else ("Online." if s["online"] else "Offline."))
    return " ".join(lines)
