"""Lightweight hybrid PC companion foundation for Windows (stdlib only).

Usage:
    python companion/pc_agent.py --status
    python companion/pc_agent.py --ping-jarvis https://seu-projeto.vercel.app
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import shutil
import socket
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def _windows_memory_gb() -> dict[str, float] | None:
    if platform.system() != "Windows":
        return None
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return None
        gb = 1024 ** 3
        return {
            "total_gb": round(stat.ullTotalPhys / gb, 2),
            "available_gb": round(stat.ullAvailPhys / gb, 2),
            "used_percent": float(stat.dwMemoryLoad),
        }
    except Exception:
        return None


def collect_status() -> dict[str, Any]:
    disk_target = Path.home().anchor or os.getcwd()
    disk = shutil.disk_usage(disk_target)
    gb = 1024 ** 3
    return {
        "hostname": socket.gethostname(),
        "os": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "memory": _windows_memory_gb(),
        "disk": {
            "root": disk_target,
            "total_gb": round(disk.total / gb, 2),
            "free_gb": round(disk.free / gb, 2),
        },
    }


def ping_jarvis(base_url: str) -> dict[str, Any]:
    target = base_url.rstrip("/") + "/api/health"
    req = urllib.request.Request(target, headers={"User-Agent": "FOFA-PC-Companion/0.2"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return {"reachable": True, "url": target, "status_code": resp.status, "body": json.loads(raw)}
    except urllib.error.HTTPError as exc:
        return {"reachable": False, "url": target, "status_code": exc.code, "error": exc.reason}
    except Exception as exc:
        return {"reachable": False, "url": target, "error": str(exc)}


def main() -> int:
    parser = argparse.ArgumentParser(description="FOFA PC Companion (modo híbrido)")
    parser.add_argument("--status", action="store_true", help="Mostra telemetria básica deste PC.")
    parser.add_argument("--ping-jarvis", "--ping-fofa", dest="ping_fofa", metavar="URL", help="Testa conexão com a FOFA na nuvem (Vercel).")
    args = parser.parse_args()

    if not args.status and not args.ping_fofa:
        args.status = True

    output: dict[str, Any] = {}
    if args.status:
        output["pc"] = collect_status()
    if args.ping_fofa:
        output["fofa_ping"] = ping_jarvis(args.ping_fofa)

    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
