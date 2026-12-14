# -*- coding: utf-8 -*-
"""启动入口（无控制台窗口）。"""
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _fatal(exc: BaseException) -> None:
    """启动失败时尽量弹窗提示，避免 pythonw 下毫无反应。"""
    detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    try:
        import tkinter.messagebox as mb
        mb.showerror(
            "启动失败",
            f"{type(exc).__name__}: {exc}\n\n"
            "请先双击同目录下的「安装依赖.bat」，安装完成后再试。\n"
            "详细错误已写入 data/启动错误.log。")
    except Exception:
        pass
    try:
        os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"),
                    exist_ok=True)
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "data", "启动错误.log"), "a", encoding="utf-8") as f:
            f.write(detail + "\n")
    except Exception:
        pass


if __name__ == "__main__":
    try:
        from seatkeeper import single

        minimized = "--minimized" in sys.argv
        if not single.acquire():
            if not minimized:
                single.message_already_running()
            sys.exit(0)
        from seatkeeper.gui import main

        main(minimized=minimized)
    except SystemExit:
        raise
    except Exception as e:                      # noqa: BLE001
        _fatal(e)
        raise
