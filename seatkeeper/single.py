# -*- coding: utf-8 -*-
"""单实例：避免开机自启 + 手动双击同时跑两份，造成重复预约。"""
from __future__ import annotations

import ctypes
import sys

_handle = None


def acquire(name: str = "Local\\SeatKeeperSingleton") -> bool:
    """返回 False 表示已经有一个实例在运行。"""
    global _handle
    if sys.platform != "win32":
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        _handle = kernel32.CreateMutexW(None, False, name)
        return ctypes.get_last_error() != 183      # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def message_already_running() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.MessageBoxW(
            0, "学习通抢座助手已经在运行。\n\n请在任务栏或右下角的托盘图标里打开主窗口。",
            "已经在运行", 0x40)
    except Exception:
        pass
