# -*- coding: utf-8 -*-
"""创建 Windows 桌面/开始菜单快捷方式，避免每次点 .bat。"""
from __future__ import annotations

import os
import subprocess
import sys
from typing import List

from . import startup

APP_NAME = "学习通抢座助手"
ICON_PATH = os.path.join(startup.APP_DIR, "data", "seatkeeper.ico")
MARKER = os.path.join(startup.APP_DIR, "data", ".shortcut_created")
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _make_icon() -> str:
    try:
        from PIL import Image, ImageDraw
        os.makedirs(os.path.dirname(ICON_PATH), exist_ok=True)
        img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((12, 12, 244, 244), radius=58, fill=(47, 107, 255, 255))
        d.ellipse((64, 64, 192, 192), outline=(255, 255, 255, 255), width=14)
        d.line((128, 88, 128, 132), fill=(255, 255, 255, 255), width=14)
        d.line((128, 132, 160, 152), fill=(255, 255, 255, 255), width=14)
        img.save(ICON_PATH, sizes=[(16, 16), (24, 24), (32, 32),
                                   (48, 48), (64, 64), (128, 128), (256, 256)])
        return ICON_PATH
    except Exception:
        return ""


def _q(text: str) -> str:
    return str(text).replace("'", "''")


def create(force: bool = False) -> List[str]:
    """创建桌面和开始菜单快捷方式，返回快捷方式路径列表。"""
    if sys.platform != "win32":
        return []
    icon = _make_icon()
    py = startup.pythonw()
    run = startup.RUN_PYW
    work = os.path.dirname(run)
    icon_line = f"$sc.IconLocation = '{_q(icon)}'" if icon else ""
    script = (
        "$ws = New-Object -ComObject WScript.Shell;"
        "$dirs = @([Environment]::GetFolderPath('Desktop'),"
        "[Environment]::GetFolderPath('Programs'));"
        "foreach ($d in $dirs) {"
        "if (-not $d) { continue };"
        f"$p = Join-Path $d '{APP_NAME}.lnk';"
        "$sc = $ws.CreateShortcut($p);"
        f"$sc.TargetPath = '{_q(py)}';"
        f"$sc.Arguments = '\"{_q(run)}\"';"
        f"$sc.WorkingDirectory = '{_q(work)}';"
        + icon_line + ";"
        f"$sc.Description = '{APP_NAME}';"
        "$sc.Save();"
        "}"
        "Write-Output (Join-Path ([Environment]::GetFolderPath('Desktop')) "
        f"'{APP_NAME}.lnk');"
        "Write-Output (Join-Path ([Environment]::GetFolderPath('Programs')) "
        f"'{APP_NAME}.lnk');"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", script],
            capture_output=True, text=True, timeout=20,
            creationflags=_CREATE_NO_WINDOW)
        if r.returncode != 0:
            return []
    except Exception:
        return []
    paths = []
    for line in (r.stdout or "").splitlines():
        p = line.strip()
        if p and os.path.exists(p) and p not in paths:
            paths.append(p)
    for d in (os.path.join(os.environ.get("USERPROFILE", ""), "Desktop"),
              os.path.join(os.environ.get("APPDATA", ""),
                           "Microsoft", "Windows", "Start Menu", "Programs")):
        p = os.path.join(d, f"{APP_NAME}.lnk")
        if os.path.exists(p) and p not in paths:
            paths.append(p)
    try:
        os.makedirs(os.path.dirname(MARKER), exist_ok=True)
        with open(MARKER, "w", encoding="utf-8") as f:
            f.write("1")
    except Exception:
        pass
    return paths


def ensure() -> List[str]:
    """首次运行自动创建；已创建过则跳过。"""
    if sys.platform != "win32":
        return []
    if os.path.exists(MARKER):
        return []
    return create(force=True)
