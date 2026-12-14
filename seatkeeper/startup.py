# -*- coding: utf-8 -*-
"""开机自启：在 Windows「启动」文件夹放一个隐藏启动的 VBS。"""
from __future__ import annotations

import os
import sys

VBS_NAME = "seat-keeper.vbs"
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN_PYW = os.path.join(APP_DIR, "run.pyw")


def startup_dir() -> str:
    override = os.environ.get("SEATKEEPER_STARTUP_DIR")
    if override:
        return override
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return ""
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup")


def vbs_path() -> str:
    d = startup_dir()
    return os.path.join(d, VBS_NAME) if d else ""


def pythonw() -> str:
    exe = sys.executable
    if os.path.basename(exe).lower() == "python.exe":
        cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(cand):
            return cand
    return exe


def enabled() -> bool:
    p = vbs_path()
    return bool(p and os.path.exists(p))


def enable() -> tuple[bool, str]:
    d = startup_dir()
    if not d:
        return False, "找不到 Windows 启动文件夹"
    try:
        os.makedirs(d, exist_ok=True)
        content = ('Set sh = CreateObject("WScript.Shell")\r\n'
                   f'sh.Run """{pythonw()}"" ""{RUN_PYW}"" --minimized", 0, False\r\n')
        p = vbs_path()
        try:
            with open(p, "w", encoding="mbcs", newline="\r\n") as f:
                f.write(content)
        except Exception:
            with open(p, "w", encoding="utf-8", newline="\r\n") as f:
                f.write(content)
        return True, p
    except Exception as e:                      # noqa: BLE001
        return False, str(e)


def disable() -> bool:
    p = vbs_path()
    if not p or not os.path.exists(p):
        return True
    try:
        os.remove(p)
        return True
    except Exception:
        return False
