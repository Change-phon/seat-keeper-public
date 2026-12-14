# -*- coding: utf-8 -*-
"""引擎联调脚本：不放号也走一遍「准备 -> 准点提交 -> 滑块 -> 令牌复用」。

用法：
    python test_engine.py              # 40 秒后触发，弹滑块即停
    python test_engine.py --submit     # 拖完滑块后继续，验证提交链路
    python test_engine.py --two        # 两段，验证一次滑块后令牌能否复用
"""
from __future__ import annotations

import argparse
import threading
import time

from seatkeeper import core, grab


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait", type=int, default=40, help="多少秒后触发")
    ap.add_argument("--room", type=int, default=0)
    ap.add_argument("--seat", default="101")
    ap.add_argument("--submit", action="store_true", help="继续等待真实提交")
    ap.add_argument("--two", action="store_true", help="两段，验证令牌复用")
    ap.add_argument("--presolve", action="store_true", help="预验证：提前滑滑块，准点自动放行")
    args = ap.parse_args()

    segments = [{"start": "08:00", "end": "12:00"}]
    if args.two:
        segments.append({"start": "12:00", "end": "16:00"})

    cfg = core.load_config()
    cfg.update({
        "room_id": args.room,
        "room_name": "",
        "seats": [args.seat],
        "segments": segments,
        "release_time": time.strftime("%H:%M:%S", time.localtime(time.time() + args.wait)),
        "day_offset": 0,
        "lead_seconds": 90 if args.presolve else min(20, args.wait - 5),
        "presolve": args.presolve,
        "max_rounds": 2 if args.two else 1,
        "dry_run": not args.submit,
    })

    state = {"s": "", "d": ""}

    def status(s, d=""):
        state["s"], state["d"] = s, d

    def log(msg):
        print(time.strftime("[%H:%M:%S] ") + str(msg), flush=True)

    eng = grab.GrabEngine(cfg, log, status)
    t = threading.Thread(target=eng.run, daemon=True)
    t.start()

    t0 = time.time()
    announced = False
    while t.is_alive() and time.time() - t0 < args.wait + 300:
        if state["s"] == "captcha" and not announced:
            announced = True
            print(">>> 已弹出滑块，程序正在自动识别（失败请在浏览器里手动拖） <<<", flush=True)
            if not args.submit:
                time.sleep(2)
                eng.stop()
                break
        time.sleep(0.2)

    t.join(timeout=15)
    print("结束，状态：", state["s"], state["d"])
    print("成功时段:", len(eng.results))


if __name__ == "__main__":
    main()
