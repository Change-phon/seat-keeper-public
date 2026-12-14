# -*- coding: utf-8 -*-
"""超星 cxCaptcha 滑块：本地缺口识别 + 自动拖动。

设计原则：
  * 只负责「拖到哪」：从背景大图和拼图小图算出横向偏移，不逆向协议、不伪造设备指纹；
  * 纯本地 OpenCV，不依赖任何在线打码服务，滑块图片不上传；
  * 拖完以页面 Vue 实例里的 ``vm.captcha`` 是否拿到 ``validate_`` 令牌为准；
  * 失败自动换图重试，最多 N 次，仍失败就交还人工拖动。

缺口识别思路参考了公开资料（见 README「致谢与参考」），本文件为本地 OpenCV 实现。
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

# 实测：cxCaptcha 上报的 x = 鼠标位移 - 8（滑块手柄左侧有 8px 的轨道内边距）
DRAG_BIAS = 8
# 一次自动拖动最多尝试几张图
MAX_ATTEMPTS = 3

_JS_INFO = """
() => {
  const bg = document.querySelector('#cx_imgBg');
  const piece = document.querySelector('.cx_imgBtn img');
  const handle = document.querySelector('.cx_rightBtn');
  const eject = document.querySelector('#eject');
  if (!bg || !piece || !handle || !eject) return null;
  const visible = getComputedStyle(eject).display !== 'none'
                  && getComputedStyle(document.querySelector('#cxCaptcha')).display !== 'none';
  if (!visible) return null;
  const m = /url\\(["']?(.*?)["']?\\)/.exec(getComputedStyle(bg).backgroundImage);
  const br = bg.getBoundingClientRect();
  const hr = handle.getBoundingClientRect();
  return {
    bg: m ? m[1] : '',
    small: piece.src || '',
    w: br.width, h: br.height,
    hx: hr.x, hy: hr.y, hw: hr.width, hh: hr.height,
    visible: true,
  };
}
"""

_JS_TOKEN = "() => (window.__vm && window.__vm.captcha) || ''"
_JS_VISIBLE = """() => {
  const e = document.querySelector('#eject');
  const c = document.querySelector('#cxCaptcha');
  return !!e && !!c && getComputedStyle(e).display !== 'none'
         && getComputedStyle(c).display !== 'none';
}"""
_CHECK_URL = "captcha/check/verification/result"


@dataclass
class Gap:
    """缺口定位结果（图片像素坐标）。"""

    x: int              # 小图左边缘应在的位置
    y: int              # 小图顶边缘应在的位置（用于校验匹配是否合理）
    score: float        # 匹配置信度 0~1
    bg_w: int = 0
    bg_h: int = 0
    piece_w: int = 0
    piece_h: int = 0
    engine: str = "local"
    detail: str = ""

    def __str__(self) -> str:
        return f"x={self.x} y={self.y} score={self.score:.3f}"


# --------------------------------------------------------------------------- 图像
def _decode(data: bytes) -> Optional[Any]:
    import cv2
    import numpy as np
    if not data:
        return None
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)


def _alpha_mask(piece: Any) -> Optional[Any]:
    """返回拼图的前景掩码；带 alpha 的直接用 alpha，不带的按四角底色抠。"""
    import numpy as np

    if piece.ndim == 3 and piece.shape[2] == 4:
        alpha = piece[:, :, 3]
        if int(alpha.max()) > 8 and int((alpha > 24).sum()) > 100:
            return (alpha > 24).astype(np.uint8) * 255
        piece = piece[:, :, :3]

    # 无 alpha：取四角 4x4 的中位色当背景
    h, w = piece.shape[:2]
    k = max(1, min(4, h // 8, w // 8))
    corners = np.concatenate([
        piece[:k, :k].reshape(-1, 3), piece[:k, -k:].reshape(-1, 3),
        piece[-k:, :k].reshape(-1, 3), piece[-k:, -k:].reshape(-1, 3)])
    bg = np.median(corners, axis=0)
    diff = np.abs(piece[:, :, :3].astype(np.int16) - bg.astype(np.int16)).sum(axis=2)
    mask = (diff > 45).astype(np.uint8) * 255
    if mask.sum() < 255 * 50:          # 抠不出来就整块当拼图
        mask = np.full((h, w), 255, np.uint8)
    return mask


def _grad(im: Any) -> Any:
    import cv2
    gx = cv2.Sobel(im, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(im, cv2.CV_32F, 0, 1, ksize=3)
    return cv2.GaussianBlur(cv2.magnitude(gx, gy), (3, 3), 0)


def _clean(res: Any) -> Any:
    import numpy as np
    return np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)


def solve_gap(bg_bytes: bytes, piece_bytes: bytes) -> Gap:
    """从背景图 + 拼图（可为 56x160 竖条 PNG）算出缺口位置。"""
    import cv2
    import numpy as np

    bg = _decode(bg_bytes)
    piece = _decode(piece_bytes)
    if bg is None or piece is None:
        raise ValueError("验证码图片解码失败")
    if bg.ndim == 2:
        bg = cv2.cvtColor(bg, cv2.COLOR_GRAY2BGR)
    if piece.ndim == 2:
        piece = cv2.cvtColor(piece, cv2.COLOR_GRAY2BGRA)

    mask = _alpha_mask(piece)
    if mask is None or int(mask.max()) == 0:
        raise ValueError("拼图掩码为空")

    ys, xs = np.where(mask > 0)
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    tmpl = piece[y0:y1, x0:x1, :3]
    tmpl_mask = mask[y0:y1, x0:x1]
    if tmpl.shape[0] < 8 or tmpl.shape[1] < 8:
        raise ValueError("拼图尺寸异常")

    gray_b = cv2.cvtColor(bg, cv2.COLOR_BGR2GRAY)
    gray_t = cv2.cvtColor(tmpl, cv2.COLOR_BGR2GRAY)

    # 两路打分：梯度幅值（保留形状/纹理）+ CLAHE 灰度（抗亮度差）
    res_g = cv2.matchTemplate(_grad(gray_b), _grad(gray_t),
                              cv2.TM_CCORR_NORMED, mask=tmpl_mask)
    clahe = cv2.createCLAHE(2.0, (8, 8))
    res_c = cv2.matchTemplate(clahe.apply(gray_b), clahe.apply(gray_t),
                              cv2.TM_CCOEFF_NORMED, mask=tmpl_mask)
    res = np.maximum(_clean(res_g), _clean(res_c))

    # 竖条里的拼图 y 就是缺口 y（手柄只能横拖），只在正确的那几行里找峰值，
    # 否则容易匹配到「变暗/变亮的干扰块」上。
    h = res.shape[0]
    lo = max(0, min(y0 - 4, h - 1))
    hi = max(lo + 1, min(h, y0 + 4))
    band = res[lo:hi]
    idx = int(np.argmax(band))
    by, bx = divmod(idx, band.shape[1])
    score = float(band[by, bx])
    loc = (int(bx), int(lo + by))

    # 小图在 56x160 竖条里通常偏下，x0 是拼图在竖条内的左内边距
    return Gap(x=int(loc[0]) - x0, y=int(loc[1]) - y0, score=score,
               bg_w=int(bg.shape[1]), bg_h=int(bg.shape[0]),
               piece_w=int(tmpl.shape[1]), piece_h=int(tmpl.shape[0]))


# --------------------------------------------------------------------------- 浏览器
def _fetch(page: Any, url: str, log: Optional[Callable[[str], None]] = None) -> bytes:
    if not url:
        return b""
    try:
        resp = page.request.get(url, timeout=4000)
        if resp.ok:
            return resp.body()
    except Exception as e:                      # noqa: BLE001
        if log:
            log(f"　下载滑块图失败（浏览器）：{e}")
    try:
        import requests
        r = requests.get(url, timeout=6, headers={"User-Agent": "Mozilla/5.0"})
        if r.ok:
            return r.content
    except Exception as e:                      # noqa: BLE001
        if log:
            log(f"　下载滑块图失败（requests）：{e}")
    return b""


def _drag(page: Any, info: Dict[str, Any], distance: int) -> None:
    """从手柄中心向右拖 distance 像素，带缓动和轻微抖动。"""
    distance = int(max(0, distance))
    cx = info["hx"] + info["hw"] / 2.0
    cy = info["hy"] + info["hh"] / 2.0
    page.mouse.move(cx, cy)
    page.wait_for_timeout(25)
    page.mouse.down()
    page.wait_for_timeout(20)
    steps = max(12, min(30, distance // 7 + 10))
    for k in range(1, steps + 1):
        t = k / steps
        ease = 1 - (1 - t) ** 3
        page.mouse.move(cx + distance * ease, cy + (1 if k % 9 == 0 else 0))
        page.wait_for_timeout(6 if k < steps * 0.7 else 10)
    page.mouse.move(cx + distance, cy)
    page.wait_for_timeout(50)
    page.mouse.up()


def _refresh(page: Any) -> None:
    try:
        page.evaluate("""() => {
            const r = document.querySelector('.cx_refresh');
            if (r) r.click();
        }""")
    except Exception:
        pass


def _debug_dump(tag: str, bg: bytes, sm: bytes) -> None:
    """SEATKEEPER_CAPTCHA_DEBUG=<dir> 时把失败样本落盘，方便离线调参。"""
    out = os.environ.get("SEATKEEPER_CAPTCHA_DEBUG")
    if not out:
        return
    try:
        os.makedirs(out, exist_ok=True)
        ts = time.strftime("%H%M%S")
        with open(os.path.join(out, f"{ts}_{tag}_bg.jpg"), "wb") as f:
            f.write(bg)
        with open(os.path.join(out, f"{ts}_{tag}_small.png"), "wb") as f:
            f.write(sm)
    except Exception:
        pass


def _watch_checks(page: Any) -> Tuple[Dict[str, Any], Callable[[Any], None]]:
    """监听滑块校验响应，用来第一时间判断通过/失败，不用死等 5 秒。"""
    state: Dict[str, Any] = {"n": 0, "ok": None, "x": None}

    def on_response(resp: Any) -> None:
        if _CHECK_URL not in resp.url:
            return
        try:
            q = parse_qs(urlparse(resp.url).query)
            arr = q.get("textClickArr", [""])[0]
            m = re.search(r'"x"\s*:\s*(-?\d+)', arr)
            if m:
                state["x"] = int(m.group(1))
            body = resp.text()
        except Exception:
            return
        m = re.search(r'"result"\s*:\s*(true|false)', body)
        if m:
            state["n"] += 1
            state["ok"] = (m.group(1) == "true")

    page.on("response", on_response)
    return state, on_response


def auto_slide(page: Any, log: Optional[Callable[[str], None]] = None,
               attempts: int = MAX_ATTEMPTS, fast: bool = False) -> bool:
    """弹窗已出现时调用：自动识别并拖动滑块。成功拿到令牌返回 True。

    fast=True 时失败快速返回（不在同一张废图上等换图），交给外层关弹窗重开。
    """
    log = log or (lambda _m: None)
    try:
        import cv2  # noqa: F401
        import numpy as np  # noqa: F401
    except Exception as e:                      # noqa: BLE001
        log(f"⚠️ 缺少 OpenCV/numpy，无法自动过滑块：{e}")
        return False

    checks, handler = _watch_checks(page)
    try:
        for attempt in range(1, attempts + 1):
            # 等弹窗与图片就绪
            info = None
            for _ in range(20):
                try:
                    candidate = page.evaluate(_JS_INFO)
                except Exception:
                    candidate = None
                if candidate and candidate.get("bg") and candidate.get("small"):
                    info = candidate
                    break
                page.wait_for_timeout(100)
            if not info:
                if attempt == 1:
                    log("　未找到滑块图片节点，跳过自动拖动")
                return False
            page.wait_for_timeout(60)           # 等弹窗淡入结束，避免按压落空

            token0 = ""
            try:
                token0 = page.evaluate(_JS_TOKEN) or ""
            except Exception:
                pass

            bg = _fetch(page, info.get("bg", ""), log)
            sm = _fetch(page, info.get("small", ""), log)
            try:
                gap = solve_gap(bg, sm)
            except Exception as e:              # noqa: BLE001
                log(f"⚠️ 滑块识别失败：{e}")
                return False

            scale = (info["w"] / gap.bg_w) if gap.bg_w else 1.0
            target = int(round(gap.x * scale)) + DRAG_BIAS
            piece_w = int(round(gap.piece_w * scale))
            max_drag = int(info["w"] - piece_w) + DRAG_BIAS
            target = max(0, min(target, max_drag))
            log(f"🔍 缺口 x={gap.x}px（置信度 {gap.score:.2f}），自动拖动 {target}px"
                f"（第 {attempt}/{attempts} 次）")

            n_before = checks["n"]
            t_start = time.time()
            try:
                _drag(page, info, target)
            except Exception as e:              # noqa: BLE001
                log(f"⚠️ 自动拖动失败：{e}")
                return False

            # 等结果：令牌变化 / 校验响应 / 弹窗关闭 / 超时
            ok = False
            deadline = time.time() + 2.5
            while time.time() < deadline:
                try:
                    token = page.evaluate(_JS_TOKEN) or ""
                except Exception:
                    token = ""
                if token and token != token0:
                    ok = True
                    break
                if checks["n"] > n_before:
                    ok = bool(checks["ok"])
                    break
                try:
                    visible = bool(page.evaluate(_JS_VISIBLE))
                except Exception:
                    visible = False
                if not visible:
                    ok = bool(token and token != token0)
                    break
                page.wait_for_timeout(60)

            elapsed = time.time() - t_start
            if ok:
                log(f"✅ 滑块验证通过（{elapsed:.2f}s，第 {attempt} 次）")
                return True

            _debug_dump(f"fail{attempt}_{gap.x}", bg, sm)
            log(f"⚠️ 滑块未通过（上报 x={checks.get('x')}，{elapsed:.2f}s），换图重试…")

            if attempt >= attempts:
                return False
            if fast:
                return False
            # 失败后 SDK 会自动换图；等它换，没换就点刷新
            old_bg = info.get("bg", "")
            changed = False
            for _ in range(18):
                page.wait_for_timeout(100)
                try:
                    ni = page.evaluate(_JS_INFO)
                except Exception:
                    ni = None
                if ni and ni.get("bg") and ni["bg"] != old_bg:
                    changed = True
                    break
            if not changed:
                try:
                    if page.evaluate(_JS_VISIBLE):
                        _refresh(page)
                except Exception:
                    pass
                for _ in range(20):
                    page.wait_for_timeout(100)
                    try:
                        ni = page.evaluate(_JS_INFO)
                    except Exception:
                        ni = None
                    if ni and ni.get("bg") and ni["bg"] != old_bg:
                        break

        log("⚠️ 自动过滑块失败，请手动拖动")
        return False
    finally:
        try:
            page.remove_listener("response", handler)
        except Exception:
            pass
