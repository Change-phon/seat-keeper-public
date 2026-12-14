# -*- coding: utf-8 -*-
"""系统托盘：关闭窗口后把程序留在后台。"""
from __future__ import annotations

import time
from typing import Callable, Optional

try:
    import pystray
    from PIL import Image, ImageDraw
except Exception:                               # noqa: BLE001
    pystray = None


def _icon_image():
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(47, 107, 255, 255))
    d.ellipse((17, 17, 47, 47), outline=(255, 255, 255, 255), width=4)
    d.line((32, 23, 32, 33), fill=(255, 255, 255, 255), width=4)
    d.line((32, 33, 40, 38), fill=(255, 255, 255, 255), width=4)
    return img


class Tray:
    def __init__(self, on_show: Callable[[], None], on_start: Callable[[], None],
                 on_quit: Callable[[], None]) -> None:
        self._on_show = on_show
        self._on_start = on_start
        self._on_quit = on_quit
        self.icon = None
        self.available = pystray is not None

    def start(self) -> bool:
        if not self.available:
            return False
        try:
            menu = pystray.Menu(
                pystray.MenuItem("显示主窗口", lambda *_: self._on_show(), default=True),
                pystray.MenuItem("立即开始抢座", lambda *_: self._on_start()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出", lambda *_: self._on_quit()),
            )
            self.icon = pystray.Icon("seat-keeper", _icon_image(), "学习通抢座助手", menu)
            self.icon.run_detached()
            return True
        except Exception:
            self.icon = None
            return False

    def stop(self) -> None:
        if self.icon is None:
            return
        icon = self.icon
        self.icon = None
        try:
            # 刚启动就退出时消息循环可能还没就绪：先等它 ready，再放行 setup 线程
            for _ in range(30):
                if getattr(icon, "_running", False):
                    break
                time.sleep(0.05)
            q = getattr(icon, "_Icon__queue", None)
            if q is not None:
                try:
                    q.put_nowait(True)
                except Exception:
                    pass
            icon.stop()
            th = getattr(icon, "_thread", None)
            if th is not None and th.is_alive():
                th.join(timeout=1.0)
        except Exception:
            pass

    def notify(self, message: str) -> None:
        if self.icon is not None:
            try:
                self.icon.notify(message, "学习通抢座助手")
            except Exception:
                pass
