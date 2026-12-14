# -*- coding: utf-8 -*-
"""Windows 电源：永久运行期间阻止系统自动睡眠，并创建放号前 5 分钟的唤醒任务。"""
from __future__ import annotations

import ctypes
import subprocess
import sys

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
WAKE_TASK = "SeatKeeperWake"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def prevent_sleep(enable: bool) -> bool:
    """enable=True 阻止系统空闲睡眠；False 恢复默认策略。

    只阻止「系统睡眠」，不强制亮屏；显示器仍可关闭。必须在长期存活的线程
    （Tk 主线程）调用，SetThreadExecutionState 是按线程生效的。
    """
    if sys.platform != "win32":
        return False
    try:
        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if enable else 0)
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
    except Exception:
        return False


def _ps(script: str, timeout: float = 25) -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "非 Windows"
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", script],
            capture_output=True, text=True, timeout=timeout,
            creationflags=_CREATE_NO_WINDOW)
        out = (r.stdout or r.stderr or "").strip()
        return r.returncode == 0, out
    except Exception as e:                      # noqa: BLE001
        return False, str(e)


def wake_task_exists(name: str = WAKE_TASK) -> bool:
    ok, out = _ps(f"if (Get-ScheduledTask -TaskName '{name}' -ErrorAction SilentlyContinue) "
                  f"{{ 'yes' }} else {{ 'no' }}")
    return ok and "yes" in out


def enable_wake_task(at: str = "19:55", name: str = WAKE_TASK) -> tuple[bool, str]:
    """创建每天 at 唤醒电脑并启动本程序的计划任务（已运行则单实例退出）。"""
    from . import startup
    exe = startup.pythonw()
    script_path = startup.RUN_PYW
    script = (
        f"$n='{name}';"
        f"$a=New-ScheduledTaskAction -Execute '{exe}' "
        f"-Argument '\"{script_path}\" --minimized';"
        f"$t=New-ScheduledTaskTrigger -Daily -At '{at}';"
        "$s=New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries "
        "-DontStopIfGoingOnBatteries -StartWhenAvailable;"
        "Register-ScheduledTask -TaskName $n -Action $a -Trigger $t -Settings $s -Force | Out-Null;"
        "'ok'")
    ok, out = _ps(script)
    return ok and "ok" in out, out


def disable_wake_task(name: str = WAKE_TASK) -> tuple[bool, str]:
    return _ps(f"Unregister-ScheduledTask -TaskName '{name}' -Confirm:$false "
               f"-ErrorAction SilentlyContinue; 'ok'")
