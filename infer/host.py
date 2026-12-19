"""Measure this process group, sample host stress and fail closed on pressure."""
from __future__ import annotations

import ctypes
import os
import platform
import re
import subprocess
from pathlib import Path

from .core import now

RSS_MIB = 1024
SWAP_RISE_MIB = 64
MIN_BATTERY = 25
MAC = platform.system() == "Darwin"


def shell(*cmd):
    return subprocess.check_output(cmd, text=True, timeout=4).strip()


def sysctl_num(name):
    number = ctypes.c_int()
    size = ctypes.c_size_t(ctypes.sizeof(number))
    result = ctypes.CDLL(None).sysctlbyname(name.encode(), ctypes.byref(number),
                                           ctypes.byref(size), None, 0)
    if result != 0:
        raise OSError("unavailable sysctl")
    return number.value


class Swap(ctypes.Structure):
    _fields_ = [("total", ctypes.c_uint64), ("available", ctypes.c_uint64),
                ("used", ctypes.c_uint64), ("pagesize", ctypes.c_uint32),
                ("encrypted", ctypes.c_int)]


def host_memory():
    if MAC:
        mem = Swap()
        n = ctypes.c_size_t(ctypes.sizeof(mem))
        if ctypes.CDLL(None).sysctlbyname(b"vm.swapusage", ctypes.byref(mem), ctypes.byref(n), None, 0):
            raise OSError("unavailable swap counter")
        return round(mem.used / 2**20, 3), sysctl_num("kern.memorystatus_vm_pressure_level")
    values = {r.split(":")[0]: int(r.split()[1]) for r in Path("/proc/meminfo").read_text().splitlines()}
    return (values["SwapTotal"] - values["SwapFree"]) / 1024, (4 if values["MemAvailable"] < 1024**2 else 1)


def thermal():
    if not MAC:
        return {"thermal": "unavailable", "battery": None, "on_ac": None, "throttled": False}
    state = shell("/usr/bin/pmset", "-g", "therm")
    batt = shell("/usr/bin/pmset", "-g", "batt")
    level = re.search(r"(\d+)%", batt)
    throttle = [int(v) for v in re.findall(r"CPU_(?:Speed|Scheduler)_Limit\s*=\s*(\d+)", state)]
    warnings = [int(v) for v in re.findall(r"(?:Thermal|Performance)_Warning_Level\s*=\s*(\d+)", state)]
    return {"thermal": state, "battery": int(level[1]) if level else None,
            "on_ac": "AC Power" in batt, "throttled": any(t < 100 for t in throttle) or any(warnings)}


def current_rss(engine_pid=None):
    import psutil  # live only
    mine = psutil.Process(os.getpid()).memory_info().rss
    child = 0
    if engine_pid:
        try:
            child = psutil.Process(engine_pid).memory_info().rss
        except psutil.NoSuchProcess:
            pass
    return round((mine + child) / 2**20, 3), round(child / 2**20, 3)


def other_engines(pid=None):
    import psutil
    sizes = [p.info["memory_info"].rss for p in psutil.process_iter(["name", "memory_info"])
             if p.pid != pid and p.info["name"] == "llama-server" and p.info["memory_info"]]
    return {"other_engines": len(sizes), "other_engine_mib": round(sum(sizes)/2**20, 2)}


def snapshot(pid=None, check_heat=True):
    swap, pressure = host_memory()
    rss, engine = current_rss(pid)
    return {"t_ns": now(), "rss_mib": rss, "engine_mib": engine, "swap_mib": swap,
            "pressure": pressure, "load1": round(os.getloadavg()[0], 2),
            **({**thermal(), **other_engines(pid)} if check_heat else {})}


def stop_reason(row, base):
    if row["rss_mib"] > RSS_MIB:
        return "rss"
    if row["swap_mib"] - base > SWAP_RISE_MIB:
        return "swap"
    if row["pressure"] >= 4:
        return "critical_pressure"
    if row.get("throttled"):
        return "thermal"
    if not row.get("on_ac") and row.get("battery") is not None and row["battery"] <= MIN_BATTERY:
        return "battery"
    return None
