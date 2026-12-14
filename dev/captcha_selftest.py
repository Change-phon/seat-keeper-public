# -*- coding: utf-8 -*-
"""离线自检：对 dev/captcha_samples 里的真实滑块图跑缺口识别。

用法：python dev/captcha_selftest.py
期望值来自人工核对过的样本；改了 solve_gap 之后先跑这个。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from seatkeeper.captcha import solve_gap

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "captcha_samples")

CASES = [
    ("kitten", 177),
    ("bear", 216),
    ("sheep", 254),
]


def main() -> int:
    failed = 0
    for name, expected in CASES:
        bg = os.path.join(SAMPLES, f"{name}_bg.jpg")
        sm = os.path.join(SAMPLES, f"{name}_small.png")
        with open(bg, "rb") as f:
            bg_bytes = f.read()
        with open(sm, "rb") as f:
            sm_bytes = f.read()
        gap = solve_gap(bg_bytes, sm_bytes)
        ok = abs(gap.x - expected) <= 2
        print(f"[{'OK ' if ok else 'FAIL'}] {name}: x={gap.x} (期望 {expected}) "
              f"y={gap.y} score={gap.score:.3f}")
        failed += 0 if ok else 1
    print(f"\n{len(CASES) - failed}/{len(CASES)} 通过")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
